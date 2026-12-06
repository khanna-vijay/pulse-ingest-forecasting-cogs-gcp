-- Trend, weekly seasonality and step changes for "why" questions (used by the FinOps agent).
SELECT * FROM ML.EXPLAIN_FORECAST(MODEL pulse.arima_daily_eps,
                                  STRUCT(90 AS horizon, 0.95 AS confidence_level));
