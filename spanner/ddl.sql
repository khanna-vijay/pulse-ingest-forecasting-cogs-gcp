-- Spanner database `pulse` on the shared instance (Enterprise edition, us-central1) (§8.5).
-- Archetype labels and other ground truth never live here.

CREATE TABLE Tenants (
  tenant_id STRING(36) NOT NULL, name STRING(200), region STRING(20),
  segment STRING(40), created_at TIMESTAMP
) PRIMARY KEY (tenant_id);

CREATE TABLE Contracts (
  tenant_id STRING(36) NOT NULL, contract_id STRING(36) NOT NULL,
  licensed_eps INT64 NOT NULL, tier STRING(20), price_per_eps NUMERIC,
  start_date DATE, renewal_date DATE, overage_policy STRING(40)
) PRIMARY KEY (tenant_id, contract_id), INTERLEAVE IN PARENT Tenants ON DELETE CASCADE;

CREATE TABLE LogSources (
  tenant_id STRING(36) NOT NULL, source_id STRING(36) NOT NULL,
  source_type STRING(40), criticality INT64, feeds_detections BOOL,
  expected_interval_min INT64
) PRIMARY KEY (tenant_id, source_id), INTERLEAVE IN PARENT Tenants ON DELETE CASCADE;

CREATE INDEX ContractsByRenewal ON Contracts(renewal_date);

-- Fine-grained access for the FinOps agent: terms yes, price_per_eps no (column-level grants,
-- so agent queries name columns explicitly).
CREATE ROLE finops_reader;
GRANT SELECT(tenant_id, name, region, segment) ON TABLE Tenants TO ROLE finops_reader;
GRANT SELECT(tenant_id, contract_id, licensed_eps, tier, start_date, renewal_date,
             overage_policy) ON TABLE Contracts TO ROLE finops_reader;
GRANT SELECT ON TABLE LogSources TO ROLE finops_reader;

ALTER DATABASE pulse SET OPTIONS (version_retention_period = '7d');
