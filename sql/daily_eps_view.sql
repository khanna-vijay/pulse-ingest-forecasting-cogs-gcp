-- pulse.daily_eps: tenant-day target. eps_p95 = p95 of the 1,440 per-minute tenant EPS values in the UTC day.
-- Percentiles cannot be summed, so this reads tenant_minute_usage, not per-source hourly p95 values.
CREATE OR REPLACE VIEW pulse.daily_eps AS
WITH t AS (
  SELECT DATE(minute) AS day, tenant_id,
         APPROX_QUANTILES(events / 60, 100)[OFFSET(95)] AS eps_p95,
         AVG(events / 60) AS eps_avg,
         MAX(events / 60) AS eps_max
  FROM pulse.tenant_minute_usage
  GROUP BY day, tenant_id
),
b AS (
  SELECT DATE(hour) AS day, tenant_id, SUM(bytes) AS bytes
  FROM pulse.hourly_usage
  GROUP BY day, tenant_id
)
SELECT t.day, t.tenant_id, t.eps_p95, t.eps_avg, t.eps_max, b.bytes
FROM t LEFT JOIN b USING (day, tenant_id);
