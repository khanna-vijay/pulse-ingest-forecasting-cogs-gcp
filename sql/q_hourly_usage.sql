-- q_hourly_usage: hourly at :05. minute_usage (at-least-once, may hold duplicates) -> hourly_usage (dense)
-- and tenant_minute_usage. The last 3 hours are rebuilt so late deliveries are picked up.
-- Offline mirror: pulse/pipeline.py (dedup_minute_usage, densify_hourly, tenant_minute_from_stream).
DECLARE run_hour TIMESTAMP DEFAULT TIMESTAMP_TRUNC(@run_time, HOUR);
DECLARE w0 TIMESTAMP DEFAULT TIMESTAMP_SUB(run_hour, INTERVAL 3 HOUR);

CREATE TEMP TABLE dedup AS
SELECT tenant_id, source_id, minute, events, bytes, parse_errors, dropped
FROM pulse.minute_usage
WHERE minute >= w0 AND minute < run_hour
QUALIFY ROW_NUMBER() OVER (PARTITION BY tenant_id, source_id, minute ORDER BY publish_time DESC) = 1;

CREATE TEMP TABLE minutes AS
SELECT m AS minute FROM UNNEST(GENERATE_TIMESTAMP_ARRAY(w0, TIMESTAMP_SUB(run_hour, INTERVAL 1 MINUTE),
                                                       INTERVAL 1 MINUTE)) AS m;

CREATE TEMP TABLE inventory AS
SELECT tenant_id, source_id FROM pulse.source_inventory
WHERE snapshot_ts = (SELECT MAX(snapshot_ts) FROM pulse.source_inventory);

DELETE FROM pulse.hourly_usage WHERE hour >= w0 AND hour < run_hour;

-- Dense: every inventory source x every minute, zero when nothing arrived. Without this a silent
-- source has no rows and neither AI.DETECT_ANOMALIES nor any SQL rule can see it.
INSERT INTO pulse.hourly_usage (hour, tenant_id, source_id, events, bytes, parse_errors, dropped, eps_avg, eps_p95)
SELECT TIMESTAMP_TRUNC(m.minute, HOUR) AS hour, i.tenant_id, i.source_id,
       SUM(IFNULL(d.events, 0)), SUM(IFNULL(d.bytes, 0)), SUM(IFNULL(d.parse_errors, 0)),
       SUM(IFNULL(d.dropped, 0)),
       SUM(IFNULL(d.events, 0)) / 3600 AS eps_avg,
       APPROX_QUANTILES(IFNULL(d.events, 0) / 60, 100)[OFFSET(95)] AS eps_p95
FROM inventory AS i
CROSS JOIN minutes AS m
LEFT JOIN dedup AS d
  ON d.tenant_id = i.tenant_id AND d.source_id = i.source_id AND d.minute = m.minute
GROUP BY hour, i.tenant_id, i.source_id;

DELETE FROM pulse.tenant_minute_usage WHERE minute >= w0 AND minute < run_hour;

-- Same grain and rule as the generator's tenant-minute backfill, so daily p95 has no seam.
INSERT INTO pulse.tenant_minute_usage (minute, tenant_id, events)
SELECT m.minute, t.tenant_id, IFNULL(SUM(d.events), 0)
FROM (SELECT DISTINCT tenant_id FROM inventory) AS t
CROSS JOIN minutes AS m
LEFT JOIN dedup AS d ON d.tenant_id = t.tenant_id AND d.minute = m.minute
GROUP BY m.minute, t.tenant_id;
