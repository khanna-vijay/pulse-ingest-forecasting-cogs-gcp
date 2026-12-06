-- q_backtest: weekly Sun 03:00. Rolling origin: 6 origins, 30 days apart, at end-240 ... end-90 days, so
-- every horizon (30, 60, 90) has actuals for every origin; context = data before the origin (§10.5).
-- Offline mirror: pulse/evaluation.py (backtest_origins, rolling_backtest).
DECLARE data_end DATE DEFAULT (SELECT DATE_ADD(MAX(day), INTERVAL 1 DAY) FROM pulse.daily_eps);

FOR o IN (SELECT DATE_SUB(data_end, INTERVAL d DAY) AS origin FROM UNNEST([240, 210, 180, 150, 120, 90]) AS d)
DO
  INSERT INTO pulse.backtests (origin_date, model, horizon, tenant_id, day, actual, forecast, abs_err, in_80, in_95)
  WITH f95 AS (
    SELECT tenant_id, DATE(forecast_timestamp) AS day, forecast_value,
           prediction_interval_lower_bound AS lo95, prediction_interval_upper_bound AS hi95
    FROM AI.FORECAST(
      (SELECT tenant_id, TIMESTAMP(day) AS ts, eps_p95 FROM pulse.daily_eps WHERE day < o.origin),
      data_col => 'eps_p95', timestamp_col => 'ts', id_cols => ['tenant_id'],
      model => 'TimesFM 2.5', horizon => 90, confidence_level => 0.95, context_window => 512)
  ),
  f80 AS (
    SELECT tenant_id, DATE(forecast_timestamp) AS day,
           prediction_interval_lower_bound AS lo80, prediction_interval_upper_bound AS hi80
    FROM AI.FORECAST(
      (SELECT tenant_id, TIMESTAMP(day) AS ts, eps_p95 FROM pulse.daily_eps WHERE day < o.origin),
      data_col => 'eps_p95', timestamp_col => 'ts', id_cols => ['tenant_id'],
      model => 'TimesFM 2.5', horizon => 90, confidence_level => 0.80, context_window => 512)
  )
  SELECT o.origin, 'timesfm-2.5', horizon, f95.tenant_id, f95.day, a.eps_p95, f95.forecast_value,
         ABS(a.eps_p95 - f95.forecast_value),
         a.eps_p95 BETWEEN f80.lo80 AND f80.hi80, a.eps_p95 BETWEEN f95.lo95 AND f95.hi95
  FROM f95
  JOIN f80 USING (tenant_id, day)
  JOIN pulse.daily_eps AS a ON a.tenant_id = f95.tenant_id AND a.day = f95.day
  CROSS JOIN UNNEST([30, 60, 90]) AS horizon
  WHERE DATE_DIFF(f95.day, o.origin, DAY) < horizon;

  -- One ARIMA_PLUS model per origin.
  EXECUTE IMMEDIATE FORMAT("""
    CREATE OR REPLACE MODEL pulse.arima_backtest
    OPTIONS (model_type = 'ARIMA_PLUS', time_series_timestamp_col = 'day',
             time_series_data_col = 'eps_p95', time_series_id_col = 'tenant_id',
             horizon = 90, auto_arima = TRUE, data_frequency = 'DAILY',
             holiday_region = 'US', clean_spikes_and_dips = TRUE)
    AS SELECT tenant_id, day, eps_p95 FROM pulse.daily_eps WHERE day < DATE '%t'""", o.origin);

  INSERT INTO pulse.backtests (origin_date, model, horizon, tenant_id, day, actual, forecast, abs_err, in_80, in_95)
  WITH f95 AS (
    SELECT tenant_id, DATE(forecast_timestamp) AS day, forecast_value,
           prediction_interval_lower_bound AS lo95, prediction_interval_upper_bound AS hi95
    FROM ML.FORECAST(MODEL pulse.arima_backtest, STRUCT(90 AS horizon, 0.95 AS confidence_level))
  ),
  f80 AS (
    SELECT tenant_id, DATE(forecast_timestamp) AS day,
           prediction_interval_lower_bound AS lo80, prediction_interval_upper_bound AS hi80
    FROM ML.FORECAST(MODEL pulse.arima_backtest, STRUCT(90 AS horizon, 0.80 AS confidence_level))
  )
  SELECT o.origin, 'arima_plus', horizon, f95.tenant_id, f95.day, a.eps_p95, f95.forecast_value,
         ABS(a.eps_p95 - f95.forecast_value),
         a.eps_p95 BETWEEN f80.lo80 AND f80.hi80, a.eps_p95 BETWEEN f95.lo95 AND f95.hi95
  FROM f95
  JOIN f80 USING (tenant_id, day)
  JOIN pulse.daily_eps AS a ON a.tenant_id = f95.tenant_id AND a.day = f95.day
  CROSS JOIN UNNEST([30, 60, 90]) AS horizon
  WHERE DATE_DIFF(f95.day, o.origin, DAY) < horizon;
END FOR;
