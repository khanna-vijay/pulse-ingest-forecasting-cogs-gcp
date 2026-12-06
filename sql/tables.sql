-- BigQuery tables for dataset `pulse` (US). All tables are partitioned by day and clustered by tenant_id (§9.3).
-- Ground truth lives in the separate dataset `pulse_eval`; pulse-batch has no access to it.

CREATE TABLE IF NOT EXISTS pulse.minute_usage (
  minute TIMESTAMP NOT NULL, tenant_id STRING NOT NULL, source_id STRING NOT NULL, source_type STRING,
  events INT64, bytes INT64, parse_errors INT64, dropped INT64,
  subscription_name STRING, message_id STRING, publish_time TIMESTAMP, attributes STRING  -- write_metadata
) PARTITION BY DATE(minute) CLUSTER BY tenant_id, source_id
  OPTIONS (partition_expiration_days = 35);

CREATE TABLE IF NOT EXISTS pulse.hourly_usage (
  hour TIMESTAMP NOT NULL, tenant_id STRING NOT NULL, source_id STRING NOT NULL,
  events INT64, bytes INT64, parse_errors INT64, dropped INT64, eps_avg FLOAT64, eps_p95 FLOAT64
) PARTITION BY DATE(hour) CLUSTER BY tenant_id, source_id;

CREATE TABLE IF NOT EXISTS pulse.tenant_minute_usage (
  minute TIMESTAMP NOT NULL, tenant_id STRING NOT NULL, events INT64
) PARTITION BY DATE(minute) CLUSTER BY tenant_id;

CREATE TABLE IF NOT EXISTS pulse.contract_snapshot (
  snapshot_ts TIMESTAMP, tenant_id STRING, contract_id STRING, licensed_eps INT64, tier STRING,
  price_per_eps NUMERIC, start_date DATE, renewal_date DATE
) PARTITION BY DATE(snapshot_ts) CLUSTER BY tenant_id;

CREATE TABLE IF NOT EXISTS pulse.source_inventory (
  snapshot_ts TIMESTAMP, tenant_id STRING, source_id STRING, source_type STRING, criticality INT64,
  feeds_detections BOOL, expected_interval_min INT64
) PARTITION BY DATE(snapshot_ts) CLUSTER BY tenant_id;

CREATE TABLE IF NOT EXISTS pulse.forecasts (
  run_date DATE, model STRING, tenant_id STRING, forecast_timestamp TIMESTAMP, forecast_value FLOAT64,
  prediction_interval_lower_bound FLOAT64, prediction_interval_upper_bound FLOAT64,
  confidence_level FLOAT64, status STRING
) PARTITION BY run_date CLUSTER BY tenant_id;

CREATE TABLE IF NOT EXISTS pulse.backtests (
  origin_date DATE, model STRING, horizon INT64, tenant_id STRING, day DATE,
  actual FLOAT64, forecast FLOAT64, abs_err FLOAT64, in_80 BOOL, in_95 BOOL
) PARTITION BY origin_date CLUSTER BY tenant_id;

CREATE TABLE IF NOT EXISTS pulse.anomalies (
  hour TIMESTAMP, tenant_id STRING, source_id STRING, kind STRING, is_anomaly BOOL,
  anomaly_probability FLOAT64, lower_bound FLOAT64, upper_bound FLOAT64, actual FLOAT64
) PARTITION BY DATE(hour) CLUSTER BY tenant_id;

CREATE TABLE IF NOT EXISTS pulse.tenant_clusters (
  run_date DATE, tenant_id STRING, centroid_id INT64, nearest_centroids_distance FLOAT64, archetype STRING
) PARTITION BY run_date CLUSTER BY tenant_id;

CREATE TABLE IF NOT EXISTS pulse.insights (
  run_date DATE, tenant_id STRING, kind STRING, source_id STRING, breach_date DATE,
  gap_eps FLOAT64, value_at_risk FLOAT64,
  severity STRING, severity_rank INT64,  -- critical=1, high=2, medium=3, low=4; alerts select on the rank
  status STRING, evidence JSON
) PARTITION BY run_date CLUSTER BY tenant_id
  OPTIONS (partition_expiration_days = 1096);
