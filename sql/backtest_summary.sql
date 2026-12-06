-- WAPE = sum|y - y_hat| / sum|y| (portfolio and per tenant), interval coverage, for the latest backtest run.
-- Bootstrap CIs over tenants are computed in eval/ (offline: pulse/evaluation.py bootstrap_wape_ci).
WITH latest AS (
  SELECT * FROM pulse.backtests
  WHERE origin_date >= DATE_SUB((SELECT MAX(origin_date) FROM pulse.backtests), INTERVAL 150 DAY)
),
per_tenant AS (
  SELECT model, horizon, tenant_id, SUM(abs_err) / SUM(ABS(actual)) AS wape
  FROM latest GROUP BY model, horizon, tenant_id
)
SELECT l.model, l.horizon,
       SUM(l.abs_err) / SUM(ABS(l.actual)) AS portfolio_wape,
       (SELECT APPROX_QUANTILES(p.wape, 2)[OFFSET(1)] FROM per_tenant AS p
         WHERE p.model = l.model AND p.horizon = l.horizon) AS median_tenant_wape,
       AVG(IF(l.in_80, 1, 0)) AS coverage_80,
       AVG(IF(l.in_95, 1, 0)) AS coverage_95
FROM latest AS l
GROUP BY l.model, l.horizon
ORDER BY l.horizon, portfolio_wape;
