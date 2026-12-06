-- CMV tenant_hourly on table eps_counters: live tenant tiles (rows keyed by the GROUP BY columns).
-- Immutable once created; a change means a new CMV and switching readers.
SELECT
  CAST(k['tenant_id'] AS STRING)                         AS tenant_id,
  TIMESTAMP_TRUNC(_timestamp, HOUR)                      AS _timestamp,
  SUM(CAST(CAST(c['events'] AS STRING) AS INT64))        AS events,
  SUM(CAST(CAST(c['bytes'] AS STRING) AS INT64))         AS bytes,
  SUM(CAST(CAST(c['parse_errors'] AS STRING) AS INT64))  AS parse_errors,
  SUM(CAST(CAST(c['dropped'] AS STRING) AS INT64))       AS dropped,
  HLL_COUNT.INIT(CAST(k['source_id'] AS STRING))         AS sources_hll
FROM UNPACK((SELECT k, c, _timestamp FROM eps_counters(with_history => TRUE)))
GROUP BY tenant_id, _timestamp
