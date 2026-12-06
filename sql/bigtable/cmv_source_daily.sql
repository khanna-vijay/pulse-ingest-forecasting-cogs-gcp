-- CMV source_daily on table eps_counters (not on tenant_hourly: a CMV cannot read another CMV).
-- last_seen feeds the 15-minute silence sweep and the dashboard coverage tile.
-- Offline mirror: pulse/writer.py CounterTable.source_daily, pulse/detect.py silence_sweep.
SELECT
  CAST(k['tenant_id'] AS STRING)                                    AS tenant_id,
  CAST(k['source_id'] AS STRING)                                    AS source_id,
  TIMESTAMP_TRUNC(_timestamp, DAY)                                  AS _timestamp,
  SUM(CAST(CAST(c['events'] AS STRING) AS INT64))                   AS events,
  MAX(_timestamp)                                                   AS last_seen,
  SUM(IF(CAST(CAST(c['events'] AS STRING) AS INT64) > 0, 1, 0))     AS active_minutes
FROM UNPACK((SELECT k, c, _timestamp FROM eps_counters(with_history => TRUE)))
GROUP BY tenant_id, source_id, _timestamp
