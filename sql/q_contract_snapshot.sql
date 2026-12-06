-- q_contract_snapshot: hourly at :10. Spanner -> BigQuery through a Data Boost connection (§9.4).
-- Connection `${PROJECT_ID}.us.pulse-spanner` is created with useDataBoost = true.
DECLARE snap TIMESTAMP DEFAULT TIMESTAMP_TRUNC(@run_time, HOUR);

INSERT INTO pulse.contract_snapshot
  (snapshot_ts, tenant_id, contract_id, licensed_eps, tier, price_per_eps, start_date, renewal_date)
SELECT snap, tenant_id, contract_id, licensed_eps, tier, price_per_eps, start_date, renewal_date
FROM EXTERNAL_QUERY('${PROJECT_ID}.us.pulse-spanner', '''
  SELECT tenant_id, contract_id, licensed_eps, tier, price_per_eps, start_date, renewal_date
  FROM Contracts
  WHERE start_date <= CURRENT_DATE() AND renewal_date >= CURRENT_DATE()
''');

INSERT INTO pulse.source_inventory
  (snapshot_ts, tenant_id, source_id, source_type, criticality, feeds_detections, expected_interval_min)
SELECT snap, tenant_id, source_id, source_type, criticality, feeds_detections, expected_interval_min
FROM EXTERNAL_QUERY('${PROJECT_ID}.us.pulse-spanner', '''
  SELECT tenant_id, source_id, source_type, criticality, feeds_detections, expected_interval_min
  FROM LogSources
''');
