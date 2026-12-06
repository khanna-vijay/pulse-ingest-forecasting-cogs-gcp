-- Tenant archetypes (§10.3). Train once at G2 (k chosen by sweep over 4..6), then predict weekly only,
-- so centroids stay comparable and drift is meaningful (ADR-8).
-- Offline mirror: pulse/archetypes.py.

-- tenant_features: last 90 days per tenant
CREATE OR REPLACE TABLE pulse.tenant_features AS
WITH d AS (
  SELECT tenant_id, day, eps_p95, eps_max,
         EXTRACT(DAYOFWEEK FROM day) IN (1, 7) AS weekend
  FROM pulse.daily_eps
  WHERE day >= DATE_SUB(CURRENT_DATE(), INTERVAL 90 DAY) AND day < CURRENT_DATE()
),
c AS (SELECT tenant_id, licensed_eps FROM pulse.contract_snapshot
      WHERE snapshot_ts = (SELECT MAX(snapshot_ts) FROM pulse.contract_snapshot))
SELECT d.tenant_id,
       30.4375 * (CORR(UNIX_DATE(day), LN(eps_p95)) * STDDEV(LN(eps_p95)) / STDDEV(UNIX_DATE(day)))
         AS growth_per_month,  -- OLS slope of log EPS per day, x 30.4 days
       AVG(IF(weekend, eps_p95, NULL)) / AVG(IF(NOT weekend, eps_p95, NULL)) AS weekend_ratio,
       STDDEV(eps_p95) / AVG(eps_p95) AS cv_daily,
       APPROX_QUANTILES(eps_max / eps_p95, 2)[OFFSET(1)] AS burstiness,
       AVG(IF(day >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY), eps_p95, NULL)) / ANY_VALUE(c.licensed_eps)
         AS utilisation
FROM d JOIN c USING (tenant_id)
GROUP BY d.tenant_id;

-- G2 only (then frozen):
-- CREATE OR REPLACE MODEL pulse.tenant_kmeans
-- OPTIONS (model_type = 'KMEANS', num_clusters = 4,
--          kmeans_init_method = 'KMEANS++', standardize_features = TRUE)
-- AS SELECT * EXCEPT (tenant_id) FROM pulse.tenant_features;
-- SELECT * FROM ML.EVALUATE(MODEL pulse.tenant_kmeans);   -- Davies-Bouldin index per k
-- SELECT * FROM ML.CENTROIDS(MODEL pulse.tenant_kmeans);  -- name clusters from centroids

-- weekly: predict only with the frozen model
INSERT INTO pulse.tenant_clusters
SELECT CURRENT_DATE(), tenant_id, centroid_id,
       (SELECT MIN(d.distance) FROM UNNEST(nearest_centroids_distance) d), NULL
FROM ML.PREDICT(MODEL pulse.tenant_kmeans, TABLE pulse.tenant_features);
