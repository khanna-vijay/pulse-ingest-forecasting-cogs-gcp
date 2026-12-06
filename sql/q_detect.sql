-- q_detect: hourly at :15. Score the last complete hour for every source (§10.2).
-- @run_time is supplied by the scheduled query; hourly_usage is dense (zero-filled).
-- AI.DETECT_ANOMALIES returns the id columns plus time_series_timestamp, time_series_data, is_anomaly,
-- lower_bound, upper_bound, anomaly_probability and ai_detect_anomalies_status; the input column
-- names (hour, events) are not passed through, hence the aliases.
-- Offline mirror: pulse/detect.py (q_detect, detect_anomalies).
DECLARE cutoff TIMESTAMP DEFAULT TIMESTAMP_SUB(TIMESTAMP_TRUNC(@run_time, HOUR), INTERVAL 1 HOUR);

-- Events: above the upper bound is a spike, below the lower bound a drop.
INSERT INTO pulse.anomalies
  (hour, tenant_id, source_id, kind, is_anomaly, anomaly_probability,
   lower_bound, upper_bound, actual)
SELECT time_series_timestamp AS hour, tenant_id, source_id,
       IF(time_series_data > upper_bound, 'spike', 'drop') AS kind,
       is_anomaly, anomaly_probability, lower_bound, upper_bound,
       time_series_data AS actual
FROM AI.DETECT_ANOMALIES(
  (SELECT hour, tenant_id, source_id, events FROM pulse.hourly_usage
    WHERE hour >= TIMESTAMP_SUB(cutoff, INTERVAL 90 DAY) AND hour < cutoff),
  (SELECT hour, tenant_id, source_id, events FROM pulse.hourly_usage
    WHERE hour = cutoff),
  data_col => 'events', timestamp_col => 'hour',
  id_cols => ['tenant_id', 'source_id'], anomaly_prob_threshold => 0.95)
WHERE is_anomaly;

-- Parse errors: bursts only (kind 'parse').
INSERT INTO pulse.anomalies
  (hour, tenant_id, source_id, kind, is_anomaly, anomaly_probability,
   lower_bound, upper_bound, actual)
SELECT time_series_timestamp AS hour, tenant_id, source_id, 'parse' AS kind,
       is_anomaly, anomaly_probability, lower_bound, upper_bound,
       time_series_data AS actual
FROM AI.DETECT_ANOMALIES(
  (SELECT hour, tenant_id, source_id, parse_errors FROM pulse.hourly_usage
    WHERE hour >= TIMESTAMP_SUB(cutoff, INTERVAL 90 DAY) AND hour < cutoff),
  (SELECT hour, tenant_id, source_id, parse_errors FROM pulse.hourly_usage
    WHERE hour = cutoff),
  data_col => 'parse_errors', timestamp_col => 'hour',
  id_cols => ['tenant_id', 'source_id'], anomaly_prob_threshold => 0.95)
WHERE is_anomaly AND time_series_data > upper_bound;

-- Insights for the hourly dispatcher: drops only on sources that feed detections; a parse burst that
-- coincides with an events spike on the same source-hour is volume, not a parser problem.
MERGE pulse.insights AS t
USING (
  SELECT a.hour, a.tenant_id, a.source_id, a.kind, s.criticality,
         CASE WHEN a.kind = 'drop' AND s.criticality = 4 THEN 'critical'
              WHEN a.kind = 'drop' AND s.criticality = 3 THEN 'high'
              ELSE 'medium' END AS severity,
         TO_JSON(STRUCT(a.actual, a.lower_bound, a.upper_bound, a.anomaly_probability, s.criticality)) AS evidence
  FROM pulse.anomalies AS a
  JOIN (SELECT * FROM pulse.source_inventory
        WHERE snapshot_ts = (SELECT MAX(snapshot_ts) FROM pulse.source_inventory)) AS s
    USING (tenant_id, source_id)
  WHERE a.hour = cutoff
    AND (a.kind != 'drop' OR s.feeds_detections)
    AND NOT (a.kind = 'parse' AND EXISTS (
      SELECT 1 FROM pulse.anomalies AS b
      WHERE b.hour = a.hour AND b.tenant_id = a.tenant_id AND b.source_id = a.source_id AND b.kind = 'spike'))
) AS s
ON t.run_date = DATE(s.hour) AND t.tenant_id = s.tenant_id AND t.kind = s.kind AND t.source_id = s.source_id
WHEN NOT MATCHED THEN
  INSERT (run_date, tenant_id, kind, source_id, severity, severity_rank, status, evidence)
  VALUES (DATE(s.hour), s.tenant_id, s.kind, s.source_id, s.severity,
          CASE s.severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 ELSE 3 END, 'new', s.evidence);
