-- q_forecast: daily 02:00 UTC, one multi-statement job run by pulse-batch (§10.1, §10.4).
-- 1) re-read contract terms (latest, not the last hourly snapshot); 2) TimesFM 2.5 at 95% and 80%;
-- 3) ARIMA_PLUS; 4) licence_breach and cost_outlook insights from the dashboard model.
-- Offline mirror: pulse/forecast.py (ai_forecast), pulse/exposure.py (licence_exposure).
DECLARE dashboard_model STRING DEFAULT 'timesfm-2.5';  -- set from the weekly bake-off (q_backtest)
DECLARE unit_cost_per_eps_day FLOAT64 DEFAULT 0.0021;  -- illustrative

CREATE TEMP TABLE contracts AS
SELECT * FROM EXTERNAL_QUERY('${PROJECT_ID}.us.pulse-spanner', '''
  SELECT tenant_id, licensed_eps, tier, price_per_eps, renewal_date
  FROM Contracts
  WHERE start_date <= CURRENT_DATE() AND renewal_date >= CURRENT_DATE()
''');

-- TimesFM 2.5, the default model
INSERT INTO pulse.forecasts
SELECT CURRENT_DATE() AS run_date, 'timesfm-2.5' AS model, tenant_id,
       forecast_timestamp, forecast_value,
       prediction_interval_lower_bound, prediction_interval_upper_bound,
       confidence_level, ai_forecast_status
FROM AI.FORECAST(
  (SELECT tenant_id, TIMESTAMP(day) AS ts, eps_p95
     FROM pulse.daily_eps WHERE day < CURRENT_DATE()),
  data_col => 'eps_p95', timestamp_col => 'ts', id_cols => ['tenant_id'],
  model => 'TimesFM 2.5', horizon => 90, confidence_level => 0.95,
  context_window => 512);

-- The 80% interval is a second call.
INSERT INTO pulse.forecasts
SELECT CURRENT_DATE(), 'timesfm-2.5', tenant_id, forecast_timestamp, forecast_value,
       prediction_interval_lower_bound, prediction_interval_upper_bound,
       confidence_level, ai_forecast_status
FROM AI.FORECAST(
  (SELECT tenant_id, TIMESTAMP(day) AS ts, eps_p95
     FROM pulse.daily_eps WHERE day < CURRENT_DATE()),
  data_col => 'eps_p95', timestamp_col => 'ts', id_cols => ['tenant_id'],
  model => 'TimesFM 2.5', horizon => 90, confidence_level => 0.80,
  context_window => 512);

-- ARIMA_PLUS baseline (explainable: trend, seasonality, holiday and step changes)
CREATE OR REPLACE MODEL pulse.arima_daily_eps
OPTIONS (model_type = 'ARIMA_PLUS', time_series_timestamp_col = 'day',
         time_series_data_col = 'eps_p95', time_series_id_col = 'tenant_id',
         horizon = 90, auto_arima = TRUE, data_frequency = 'DAILY',
         holiday_region = 'US', clean_spikes_and_dips = TRUE)
AS SELECT tenant_id, day, eps_p95 FROM pulse.daily_eps WHERE day < CURRENT_DATE();

INSERT INTO pulse.forecasts
SELECT CURRENT_DATE(), 'arima_plus', tenant_id, forecast_timestamp, forecast_value,
       prediction_interval_lower_bound, prediction_interval_upper_bound, confidence_level, NULL
FROM ML.FORECAST(MODEL pulse.arima_daily_eps, STRUCT(90 AS horizon, 0.95 AS confidence_level));

-- licence_breach (§9.6): first forecast day before renewal above licensed EPS (expected), or where only
-- the 95% upper bound is above it (possible). value_at_risk uses months from breach date to renewal.
INSERT INTO pulse.insights
  (run_date, tenant_id, kind, source_id, breach_date, gap_eps, value_at_risk, severity, severity_rank,
   status, evidence)
WITH f AS (
  SELECT f.tenant_id, DATE(f.forecast_timestamp) AS day, f.forecast_value,
         f.prediction_interval_upper_bound AS upper_95,
         c.licensed_eps, c.price_per_eps, c.renewal_date
  FROM pulse.forecasts AS f
  JOIN contracts AS c USING (tenant_id)
  WHERE f.run_date = CURRENT_DATE() AND f.model = dashboard_model AND f.confidence_level = 0.95
    AND DATE(f.forecast_timestamp) < c.renewal_date
),
b AS (
  SELECT tenant_id, ANY_VALUE(licensed_eps) AS licensed_eps, ANY_VALUE(price_per_eps) AS price_per_eps,
         ANY_VALUE(renewal_date) AS renewal_date,
         MIN(IF(forecast_value > licensed_eps, day, NULL)) AS expected_breach,
         MIN(IF(upper_95 > licensed_eps, day, NULL)) AS possible_breach
  FROM f GROUP BY tenant_id
),
g AS (
  SELECT b.*, COALESCE(expected_breach, possible_breach) AS breach_date,
         (SELECT MAX(IF(b.expected_breach IS NOT NULL, f.forecast_value, f.upper_95))
            FROM f WHERE f.tenant_id = b.tenant_id
             AND f.day >= COALESCE(b.expected_breach, b.possible_breach)) - b.licensed_eps AS gap_eps
  FROM b
  WHERE COALESCE(expected_breach, possible_breach) IS NOT NULL
),
s AS (
  SELECT g.*,
         CASE WHEN expected_breach IS NULL THEN 'medium'
              WHEN DATE_DIFF(breach_date, CURRENT_DATE(), DAY) <= 30 THEN 'critical'
              WHEN DATE_DIFF(breach_date, CURRENT_DATE(), DAY) <= 60 THEN 'high'
              ELSE 'medium' END AS severity
  FROM g
)
SELECT CURRENT_DATE(), tenant_id, 'licence_breach', NULL, breach_date, gap_eps,
       gap_eps * CAST(price_per_eps AS FLOAT64)
         * (DATE_DIFF(renewal_date, breach_date, DAY) / (365.25 / 12)) / 12 AS value_at_risk,
       severity, CASE severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 ELSE 3 END, 'new',
       TO_JSON(STRUCT(dashboard_model AS model, expected_breach IS NOT NULL AS expected,
                      licensed_eps, renewal_date))
FROM s;

-- cost_outlook: next 30 days, with interval (low severity; dashboard and agent only)
INSERT INTO pulse.insights (run_date, tenant_id, kind, severity, severity_rank, status, evidence)
SELECT CURRENT_DATE(), tenant_id, 'cost_outlook', 'low', 4, 'new',
       TO_JSON(STRUCT(dashboard_model AS model,
                      SUM(forecast_value) * unit_cost_per_eps_day AS cost,
                      SUM(prediction_interval_lower_bound) * unit_cost_per_eps_day AS cost_lower,
                      SUM(prediction_interval_upper_bound) * unit_cost_per_eps_day AS cost_upper))
FROM pulse.forecasts
WHERE run_date = CURRENT_DATE() AND model = dashboard_model AND confidence_level = 0.95
  AND DATE(forecast_timestamp) < DATE_ADD(CURRENT_DATE(), INTERVAL 30 DAY)
GROUP BY tenant_id;
