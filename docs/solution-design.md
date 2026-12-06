# Pulse: Forecast-Driven Ingest & COGS Intelligence on Google Cloud

*Solution Design & POC Documentation · version 1.1 · 2026-12-05 · Author: Vijay Khanna, Customer Engineer, Google Cloud*

> All data, scenarios and metrics are synthetic or stated assumptions. KPIs are projections until measured. Preview features are labelled; items in the *verify before build* appendix must be validated before implementation.

# 1. Document control

| Field | Value |
|-------|-------|
| Document | Idea 4 · Pulse: Solution Design & POC Documentation |
| Status | Idea 4 of 7 · ranked #4 (4.15) · folded into Waypoint as a module; standalone design for completeness |
| Version | 1.1 (draft for review) |
| Date | 2026-12-05 |
| Author | Vijay Khanna, Customer Engineer & Lead GCP Architect, Google Cloud |
| Business sponsor (customer) | CFO |
| Technical sponsor (customer) | CTO |
| Technical owner (customer) | Technical Owner |
| Source documents | Idea I4 (proposal), stack ranking, shared platform architecture, verification log |
| Data classification | Synthetic data only. No customer, tenant, contract or billing data is used. |

**Revision history**

| Version | Date | Author | Change |
|---------|------|--------|--------|
| 0.1 | 2026-12-05 | V. Khanna | Idea proposal (I4) |
| 1.0 | 2026-12-05 | V. Khanna | Consolidated solution design, A4 figure set (Figures 4.1–4.8), DOCX/PDF. Corrections against I4: forecasting moved to daily granularity (TimesFM horizon limits); CMV SQL corrected; MAPE replaced by WAPE/sMAPE with interval coverage; analytics landing moved to a Pub/Sub BigQuery subscription; cost model labelled illustrative |
| 1.1 | 2026-12-05 | V. Khanna | Independent architecture review applied: `AI.DETECT_ANOMALIES` output columns and scheduled-query parameter corrected; silence detection redesigned (densified hourly series + 15-minute `last_seen` sweep) so the 2-hour target is reachable; BigQuery-subscription duplicates handled; SMT flattening claim removed (SMTs are one-to-one); consistent daily p95 target (tenant-minute backfill); backtest origins fixed so every horizon has actuals; breach lead-time replay protocol added; K-means frozen for drift; FGAC (`databaseRoleUser`, column-level grants), BigQuery connection and Pub/Sub dead-letter IAM completed; severity ordering, value-at-risk and cost figures corrected; figures updated |

**Review and approval**

| Role | Responsibility | Status |
|------|----------------|--------|
| CFO | Value model, COGS and licence-exposure definitions | Pending |
| CTO | Architecture sign-off, capacity-planning use | Pending |
| Chief Customer Success Officer | Silent-source and renewal workflows | Pending |
| Technical Owner | Data shapes, counter source, environment | Pending |
| Google CE Manager | Scope and resourcing | Pending |

**Conventions.** Syntax was checked against official documentation on 2026-12-05 (see [`verification-log.md`](verification-log.md)). Bigtable continuous materialized views (CMVs) are GA. `AI.FORECAST` defaults to TimesFM 2.5 (GA); TimesFM 3.0 is Preview. TimesFM 2.5 is the default model with no launch-stage label on the `AI.FORECAST` / `AI.DETECT_ANOMALIES` reference pages; confirm the stage before any external claim. Items still marked *verify* are listed in §19.4. Product names follow the April 2026 renaming: **Gemini Enterprise Agent Platform** ("Agent Platform", formerly Vertex AI) and **Agent Runtime** (formerly Agent Engine). Every KPI in this document is *projected, not measured in POC* unless it is explicitly a POC exit criterion, and every projection states its assumptions. Prices are approximate list prices used for planning; they are not quotes.

# 2. Executive summary

**The opportunity.** For a cloud SIEM, ingest volume is both the revenue meter and the largest cost driver. Licences are sold in events per second (EPS). The infrastructure bill grows with the same EPS. Yet the three groups who care about it each look at a different, backward-looking view:

- Finance waits days for billing exports and rebuilds per-tenant cost of goods sold (COGS) by hand at month end.
- Engineering plans capacity from spreadsheet growth curves without prediction intervals.
- Customer success learns about licence overages at renewal, and about a log source that went silent only when a detection fails to fire.

**The solution.** Pulse is a reference architecture and runnable POC. It counts, forecasts, detects and explains ingest per tenant with managed Google Cloud primitives:

| Problem | Google Cloud primitive | What changes |
|---------|------------------------|--------------|
| Cost and usage views lag by days | **Bigtable counters + continuous materialized views (CMVs, GA)** and a **Pub/Sub BigQuery subscription** | Per-minute counts per tenant and source are live in seconds. Hourly and daily roll-ups need no pipeline code. |
| Capacity and COGS plans have no error bars | **BigQuery `AI.FORECAST` (TimesFM 2.5)** with an **ARIMA_PLUS** bake-off | A 90-day forecast of daily p95 EPS per tenant with 80% and 95% intervals, backtested on held-out windows. |
| Licence overages surprise both sides | **Spanner** contracts + forecast | "First day the forecast crosses the entitlement before renewal", with the gap in EPS and value at risk. |
| Silent sources hide detection gaps | **BigQuery `AI.DETECT_ANOMALIES`** + a `last_seen` sweep on the Bigtable CMV | Spikes and parse-error bursts are flagged hourly; complete silences are flagged about an hour after the last event (target ≤ 2 h). |
| Tenants are managed one by one | **BigQuery ML K-means** | A small set of behavioural archetypes (k = 4–6, chosen by sweep) guides pricing, capacity and success playbooks. |
| Answers need an analyst | **ADK agent on Agent Runtime, published to Gemini Enterprise** + **App Engine** dashboard | Executives get a dashboard behind IAP. Account teams ask "why" and "what next" in chat. Every number comes from one table. |

**What the POC will test (exit criteria; hypotheses measured on synthetic data and reported with confidence intervals):**

- Portfolio WAPE ≤ 8% and median tenant WAPE ≤ 15% at a 30-day horizon, on rolling-origin held-out windows.
- 95% intervals cover 90–98% of actuals.
- Spike recall ≥ 0.90 and silence recall ≥ 0.85 within 2 hours of onset, with alert precision ≥ 0.80.
- At least 13 of the 15 injected licence breaches per seed flagged ≥ 30 days before they happen, with ≤ 3 false breach flags.
- Dashboard p95 < 2 s, live-tile freshness < 5 minutes, FinOps-agent judge score ≥ 4/5.

**Why it matters.** One forecast is designed to replace three spreadsheets. Finance gets a COGS outlook with error bars. Engineering gets capacity headroom. Customer success gets a ranked list of renewals and blind spots. Pulse stores counters, not log payloads, so its own cost scales with the number of tenant-source series, not with EPS (§12.2).

**Status and ask.** Pulse ranked #4 (score 4.15) of seven ideas. It is planned as a module inside Waypoint (POC 1). This standalone design keeps the full specification so the module can be built on its own if priorities change. Ask: confirm the licence-exposure and COGS definitions in §9.6 with CFO, and confirm the counter source for production (§18) with Technical Owner.

![Figure 4.1 — Context & value map](diagrams/F1_context_value_map.png)

# 3. Business context & problem

## 3.1 Context

A multi-tenant cloud SIEM ingests logs from thousands of sources per customer: firewalls, identity providers, endpoint agents, cloud audit logs and SaaS applications. Three facts make ingest the economic centre of the business:

1. **Revenue** is contracted in licensed EPS (or GB/day) per tenant, with tiers and renewal dates.
2. **COGS** is dominated by the compute, storage and network that scale with the same ingest.
3. **Detection quality** depends on sources actually arriving. A silent source is not "less data"; it is a blind spot.

Most platforms already count events per source somewhere in the ingest path. The counts are rarely joined with contracts and costs, and they are almost never forecast.


## 3.2 Problem statements

| # | Problem | Who feels it | Consequence today |
|---|---------|--------------|-------------------|
| P1 | Per-tenant cost is visible only after billing exports land, days later | CFO, FinOps | Margin surprises at month end; pricing decisions on stale data |
| P2 | Licence usage is checked at renewal, not continuously | CEO, sales, Chief Customer Success Officer | Overages become escalations; upsell moments are missed |
| P3 | Capacity plans are extrapolations without intervals or backtests | CTO, platform engineering | Over-provisioning "just in case", or late scale-ups |
| P4 | A source that stops sending looks like a quiet day | Chief Customer Success Officer, SOC | Detection gaps discovered only after a missed alert |
| P5 | Every tenant is analysed individually | All | No shared playbooks for growth, seasonal or bursty tenants |

## 3.3 Why now

- **SQL-native forecasting and anomaly detection.** `AI.FORECAST` and `AI.DETECT_ANOMALIES` run the TimesFM foundation model inside BigQuery. No training pipeline and no endpoint are needed, so a finance analyst can read and audit the whole method in SQL.
- **Continuous materialized views in Bigtable (GA, April 2026).** Roll-ups that used to need a streaming job are declared once in SQL and maintained incrementally.
- **Agents in the productivity suite.** An ADK agent on Agent Runtime, published to Gemini Enterprise, puts the forecast where account teams already work.
- **Pressure on margins.** As SIEM pricing shifts to consumption and platform consolidation, finance needs forward-looking COGS per tenant, not a month-end reconstruction.

# 4. Objectives, scope, non-goals, assumptions, constraints

## 4.1 Objectives

| ID | Objective | Measure (POC exit criterion, §14.2) |
|----|-----------|-------------------------------------|
| O1 | Forecast ingest per tenant with honest uncertainty | Portfolio WAPE ≤ 8%, median tenant WAPE ≤ 15% (30-day horizon); 95% interval coverage 90–98% |
| O2 | Flag licence breaches before they happen | ≥ 13 of 15 injected breaches per seed flagged ≥ 30 days ahead; ≤ 3 false breach flags per seed |
| O3 | Detect spikes and silent sources quickly | Spike recall ≥ 0.90, silence recall ≥ 0.85 within 2 h; alert precision ≥ 0.80 |
| O4 | Make the answers usable by executives and account teams | Dashboard p95 < 2 s; agent judge ≥ 4/5; numeric answers match the source tables (`insights`, `forecasts`) exactly |
| O5 | Keep it cheap and reproducible | `make up seed demo` on a clean project; `make destroy` leaves nothing billable; POC run cost within §12.4 |

## 4.2 In scope

- Synthetic generator: 300 tenants, ~40 sources each, 4 archetypes, 18 months of hourly per-source history (plus a tenant-minute series for the daily p95 target) and a live per-minute stream, with ground-truth labels.
- Hot counters in Bigtable with two CMVs; analytics landing in BigQuery through a Pub/Sub BigQuery subscription.
- Contracts, entitlements and the log-source inventory in Spanner, read from BigQuery through a federated query on Data Boost.
- `AI.FORECAST` (TimesFM 2.5) and ARIMA_PLUS forecasts, a rolling-origin backtest, `AI.DETECT_ANOMALIES`, K-means archetypes.
- `pulse.insights`, the App Engine executive dashboard (IAP), the alert dispatcher and notifier, and the FinOps agent in Gemini Enterprise.
- Evaluation report, demo, decision memo.

## 4.3 Non-goals

- Processing or storing log payloads. Pulse sees counters only.
- Real billing data, real contracts or real tenants.
- Invoicing, pricing changes or any automated customer-facing action. Pulse recommends; people decide.
- A production multi-region deployment (see §18 for the path).
- Custom forecasting models beyond TimesFM and ARIMA_PLUS.

## 4.4 Assumptions

| ID | Assumption | If wrong |
|----|------------|----------|
| A1 | The production ingest path can emit per-source-minute counters (events, bytes, parse errors, drops) to Pub/Sub | Add a counter sidecar in the ingest tier (§18) |
| A2 | Contracts expose licensed EPS (or GB/day convertible to EPS), tier and renewal date | Map other units in the `contract_snapshot` view |
| A3 | Daily p95 EPS is the right forecasting target for licences and capacity | Add a daily-average target; the pipeline is unchanged |
| A4 | The synthetic archetypes are realistic enough to stress the models | Technical Owner reviews the generator parameters in week 1 |
| A5 | Gemini Enterprise licences exist for the demo audience | Use the Agent Platform playground for the agent scene |

## 4.5 Constraints

- **Documentation first.** No cloud resources are created until the build is approved.
- **TimesFM limits.** TimesFM 2.5: horizon 1–10,000 points; `context_window` ∈ {64, 128, …, 8192, 15360}, at most 15,360 points used. TimesFM 3.0 (Preview): horizon ≤ 1,024, context ≤ 2,048 (multiples of 32), and token pricing from 2026-12-01. Points beyond the context window are ignored (the newest are kept). A 90-day *hourly* horizon (2,160 points) would exceed the 3.0 limit, so forecasting is **daily** (§10.1).
- **CMV limits.** 5 CMVs per table, 50 per instance; the query is immutable after creation; no view on a view.
- **Region.** Runtimes in `us-central1`, BigQuery in the `US` multi-region. Gemini uses the `global` endpoint, which gives no data-residency guarantee.
- **Synthetic only.** Every screen carries a "synthetic data" banner.

# 5. Stakeholders & RACI

## 5.1 Stakeholders

| Stakeholder | Interest | What Pulse gives them |
|-------------|----------|-----------------------|
| CFO | COGS and gross margin outlook; pricing | Cost forecast per tenant with intervals; value at risk from licence gaps |
| CTO | Capacity, reliability, architecture | Portfolio p95 EPS forecast with headroom; SQL-native, auditable models |
| Chief Customer Success Officer | Renewals, customer health, coverage | Licence radar; silent critical sources within 2 h |
| CEO | Growth and margin | One page: who will grow, who is at risk, what it costs |
| Technical Owner | Feasibility, data contract, operations | IaC, least-privilege IAM, cost controls, runbook |
| Google CE (author) | Delivery | Design, build, evaluation, readout |

## 5.2 RACI

| Activity | Google CE | Technical Owner | CFO | CTO | Chief Customer Success Officer |
|----------|-----------|----------------|---------|---------|----------|
| Scope and success criteria | R | C | A | C | C |
| Generator realism review | R | A | I | C | C |
| COGS and exposure definitions | R | C | A | I | C |
| Architecture and IAM | R | C | I | A | I |
| Model gate (G2) | R | C | I | A | I |
| Demo and readout | R | C | A | C | C |
| Decision to fold into Waypoint | C | C | C | A | C |

R = responsible, A = accountable, C = consulted, I = informed.

# 6. Solution overview & approach

## 6.1 What Pulse does

Pulse does four things with one stream of counters:

1. **Count.** Per-minute counters per tenant and source are written to Bigtable. CMVs keep tenant-hour and source-day roll-ups live for the dashboard. The same Pub/Sub topic lands every message in BigQuery through a BigQuery subscription.
2. **Forecast.** Every night, `AI.FORECAST` (TimesFM 2.5) predicts daily p95 EPS per tenant for 90 days with 80% and 95% intervals. ARIMA_PLUS runs alongside. A rolling-origin backtest decides which model the dashboard shows.
3. **Detect.** Every hour, `AI.DETECT_ANOMALIES` scores the latest hour per source against 90 days of history. Above the upper bound is a spike; below the lower bound is a drop. Every 15 minutes a sweep of the CMV `source_daily.last_seen` flags complete silences (no events for ≥ 60 minutes on a source that normally reports at least every 15 minutes).
4. **Explain.** K-means groups tenants into archetypes. Licence exposure, cost outlook and silent sources are written to one table, `pulse.insights`. The dashboard, the alerts and the FinOps agent all read it.

## 6.2 Approach: Discover → Count → Forecast → Explain

The plan in Figure 4.7 follows four phases, each closed by a gate with a measurable exit criterion: data ready (G1), model gate (G2), demo-ready (G3) and readout (G4). The generator writes ground-truth labels from day one, so every claim can be measured.

## 6.3 Design principles

- **Counters, not payloads.** Pulse never sees log content. That keeps it cheap, private and independent of the SIEM's internals.
- **SQL-native AI first.** If a finance analyst cannot read the method, it will not be trusted. TimesFM and ARIMA_PLUS run in SQL; custom models are out of scope.
- **One number, one table.** Every figure on every surface traces to a row in `pulse.insights` with its run date and model.
- **Honest uncertainty.** Every forecast shows its interval. Every KPI says "projected" until it is measured.
- **Reproducible and disposable.** Terraform for everything; `make destroy` leaves nothing billable.

![Figure S.1 — Shared platform reference architecture](diagrams/S1_platform_architecture.png)

Pulse reuses the shared platform (Figure S.1): the shared Spanner and Bigtable instances, Artifact Registry, Cloud Build and the `bi_shared` model wrapper. In Waypoint it becomes a module that reads the migration waves' counters.

# 7. Architecture

## 7.1 Logical architecture

![Figure 4.2 — Solution architecture](diagrams/F2_solution_architecture.png)

Figure 4.2 has six layers:

| Layer | Components | Responsibility |
|-------|------------|----------------|
| 1 Sources | Generator (Cloud Run Job) | Synthetic tenants, sources, contracts, live counters, backfill, cost export, ground truth |
| 2 Ingest & hot counters | Pub/Sub `ingest-metrics`, counter writer (Cloud Run), Bigtable `eps_counters` + 2 CMVs, Cloud Storage | Seconds-fresh counters; live tiles; landing for backfill and cost files |
| 3 Record & analytics | Spanner `pulse` database, BigQuery dataset `pulse` | Contracts as the system of record; all analytics tables |
| 4 AI in BigQuery | K-means, `AI.FORECAST`, ARIMA_PLUS, `AI.DETECT_ANOMALIES`, `pulse.insights` | Forecasts, detections, archetypes, exposure |
| 5 Experience | App Engine dashboard, FinOps agent (Agent Runtime), Gemini Enterprise, alert dispatcher | Executive view, chat answers, alerts |
| 6 Platform | IAP, IAM (6 service accounts), Cloud Scheduler and scheduled queries, Monitoring, Cloud Build, Cloud KMS | Access, schedules, observability, delivery |

## 7.2 End-to-end flow

![Figure 4.3 — End-to-end flow](diagrams/F3_end_to_end_flow.png)

| Step | What happens | Product | Cadence |
|------|--------------|---------|---------|
| 1 | Generator emits per-minute counts for 300 tenants × ~40 sources; writes the 18-month backfill and the synthetic cost export to Cloud Storage | Cloud Run Job | Continuous; backfill once |
| 2 | Batched messages (up to 500 source-minutes each) are published to `ingest-metrics` with an idempotency key | Pub/Sub | Seconds |
| 3 | The counter writer receives push deliveries and writes one cell per source-minute (SetCell keyed by minute, so redelivery is harmless) | Cloud Run → Bigtable | Seconds |
| 4 | CMVs `tenant_hourly` and `source_daily` aggregate incrementally; the dashboard's live tiles read them | Bigtable | Seconds |
| 5 | A BigQuery subscription on `ingest-metrics-flat` writes `minute_usage`; an hourly query de-duplicates and densifies it into `hourly_usage`; backfill and cost files load from Cloud Storage | Pub/Sub → BigQuery | Hourly |
| 6 | `EXTERNAL_QUERY` on a Data Boost connection snapshots Tenants, Contracts and LogSources into `contract_snapshot` | Spanner → BigQuery | Hourly |
| 7 | `AI.DETECT_ANOMALIES` scores the last hour per source (spikes, parse-error bursts, drops → `anomalies` and `insights`); a 15-minute `last_seen` sweep flags complete silences | BigQuery; Bigtable CMV | Hourly; 15 min |
| 8 | `AI.FORECAST` (TimesFM 2.5) and ARIMA_PLUS forecast daily p95 EPS per tenant, horizon 90 days | BigQuery | Daily 02:00 UTC |
| 9 | SQL computes licence exposure and cost outlook; weekly K-means assigns archetypes; all written to `insights` | BigQuery | Daily; K-means weekly |
| 10 | Dashboard (IAP), dispatcher → `pulse-alerts` → notifier, FinOps agent in Gemini Enterprise | App Engine, Cloud Run, Agent Runtime | On demand |

**Latency budget (targets, projected).**

- Hot path (steps 1–4): event minute to CMV row < 60 s. Live tiles < 5 minutes end to end.
- Complete silences: 60 minutes without events, plus up to 15 minutes to the next sweep and about 5 minutes to dispatch, so ≈ 65–80 minutes from the last event (target ≤ 2 h).
- Spikes and drops: scored at :15 after the first hour whose count crosses the bound, and dispatched at :30. Detection is ≈ 15–75 minutes after onset if the partial first hour already crosses the bound, and ≈ 75–135 minutes if only the next full hour does. A modest spike that starts early in an hour can therefore miss the 2-hour window; the evaluation reports time-to-detect p50/p90 so this is visible.
- Daily batch: forecasts start at 02:00 UTC and insights are ready by 02:30 UTC (target); the daily dispatch runs at 03:00 UTC to leave margin.

## 7.3 Key sequence: forecast → breach → alert → agent answer

![Figure 4.4 — Key sequence: forecast → breach → alert → agent answer](diagrams/F4_sequence_forecast_breach.png)

The sequence has 16 messages in three phases:

- **Forecast (1–5).** A scheduled query (BigQuery Data Transfer Service, running as `pulse-batch`) re-reads the contract terms through `EXTERNAL_QUERY` (so exposure uses the latest terms, not the last hourly snapshot). It then runs `AI.FORECAST` and computes exposure in the same multi-statement job.
- **Alert (6–10).** At 03:00 UTC Cloud Scheduler runs the dispatcher job. The dispatcher selects new breach and silence rows and publishes them to `pulse-alerts` with a deduplication key. The notifier posts a chat card.
- **Answer (11–16).** The customer-success lead asks Gemini Enterprise why tenant T-0142 is breaching. The FinOps agent calls `get_forecast` and `archetype_summary` (BigQuery) and `licence_exposure` (Spanner terms through the `finops_reader` database role), then answers with numbers labelled *projected*.

The agent never recomputes a forecast. It quotes `pulse.insights`, so chat, dashboard and alert agree.

## 7.4 Deployment architecture

![Figure 4.6 — Deployment & security](diagrams/F6_deployment_security.png)

Pulse runs in one project:

- **Regional runtimes.** Spanner, Bigtable, Cloud Run and Agent Runtime run in `us-central1`. App Engine uses its region `us-central`.
- **Analytics.** BigQuery uses the `US` multi-region. Federated queries from a `US` dataset to a `us-central1` Spanner instance are supported.
- **Identity.** Each runtime has its own service account (§11.2).
- **Access.** Executives reach the dashboard only through IAP. Account teams reach the agent only through Gemini Enterprise.

# 8. Component design

## 8.1 C1 · Synthetic generator (Cloud Run Job)

- **Universe.** 300 tenants, each with 25–60 sources (mean ≈ 40, so ≈ 12,000 sources). Source types: firewall, IdP, EDR, cloud audit, email, proxy, DNS, SaaS. Criticality 1–4; `feeds_detections` is true for about 60% of sources.
- **Archetypes (ground truth, hidden from models):**

| Archetype | Share | Shape |
|-----------|-------|-------|
| Steady enterprise | 40% | 1–2% monthly growth, strong weekday/business-hours seasonality |
| High growth | 20% | 4–8% monthly growth, step changes at onboarding waves |
| Bursty | 25% | Low base with frequent 3–10× bursts (incident-driven, MSSP-like) |
| Seasonal / declining | 15% | Annual cycle and −1% to +1% trend; quarter-end peaks |

- **History.** 18 months (548 days, 13,140 hours) of hourly counts per source. That is ≈ 158 M source-hour rows, written as Parquet to `gs://…/backfill/`. The generator also writes a **tenant-minute** series for the same period (300 × 789,120 minutes ≈ 237 M rows, ≈ 5–7 GB), so the daily p95 target is computed the same way for history and live data (§9.3).
- **Live stream.** Per-minute counts per source, published in batches to `ingest-metrics`.
- **Injected events with labels (`pulse_eval.ground_truth`):**
  - 25 spikes (3–12×, 1–6 h; one third are parse-error bursts).
  - 40 silences (2–72 h; half on critical sources).
  - 15 tenants whose growth crosses licensed EPS 30–120 days before renewal.
  - For evaluation, the generator runs with 5 seeds, giving 125 spikes, 200 silences and 75 breaches (§14.3).
- **Contracts.** One active contract per tenant. The generator sets licensed EPS from each tenant's noise-free trajectory so that exactly 15 tenants per seed cross it before renewal and every other tenant stays at least 10% below it until renewal. Breach ground truth is computed from the trajectory, not from the injection list, so a fast-growing non-injected tenant cannot be miscounted as a false positive.
- **Cost export.** Daily cost per tenant and SKU group: ingest compute ∝ events, storage ∝ bytes × retention, plus fixed platform overhead. The unit costs are illustrative constants.

## 8.2 C2 · Ingest bus (Pub/Sub)

| Item | Design |
|------|--------|
| Topic `ingest-metrics` | JSON messages, schema-validated (Pub/Sub schema, Avro); attributes `batch_id`, `schema_version` |
| Message | `{batch_id, minute, items:[{tenant_id, source_id, source_type, events, bytes, parse_errors, dropped}]}`, up to 500 items |
| Subscription `writer-push` | Push to the counter writer, OIDC as `pulse-writer`, ack deadline 60 s, dead-letter topic `ingest-metrics-dlq` after 10 attempts |
| Subscription `bq-minute-usage` | On topic `ingest-metrics-flat`: BigQuery subscription → `pulse.minute_usage`, using the table schema, with `write_metadata` on (adds `message_id`, `publish_time`); the writer is unaffected by BigQuery issues |
| Topic `pulse-alerts` | Breach and silence alerts from the dispatcher; push subscription to the notifier |

A BigQuery subscription writes one row per message, so the item array must be flattened first. The generator therefore also publishes a flat variant (one message per source-minute) to the topic `ingest-metrics-flat`, which the BigQuery subscription reads. Single-message transforms (SMTs) cannot do this: they are one message in, one message out, and cannot split an array. Production options are (a) the counter sidecar publishes flat messages directly, or (b) the nested batch lands in a `REPEATED RECORD` column and `q_hourly_usage` un-nests it (*verify* the Avro array → repeated-field mapping; §19.4).

BigQuery subscriptions are at-least-once, so `minute_usage` can contain duplicate rows after redelivery. `q_hourly_usage` keeps one row per (`tenant_id`, `source_id`, `minute`) with `QUALIFY ROW_NUMBER() OVER (PARTITION BY tenant_id, source_id, minute ORDER BY publish_time DESC) = 1` before it sums.

## 8.3 C3 · Counter writer (Cloud Run)

- Python 3.14 on Cloud Run, concurrency 80, min 0 / max 10 instances.
- For each item it writes a SetCell into `eps_counters`. Row key `tenant_id#source_type#source_id#yyyyMMddHHmm`; family `c` holds the four counters as decimal strings, and family `k` holds the pre-split key parts.
- Each item is written once per minute with an explicit timestamp. A redelivered message overwrites the same cell with the same value, so writes are **idempotent**. This is why SetCell is used rather than ReadModifyWrite increments.
- Mutations are batched with `MutateRows` (up to 500 per call). Failures return a non-2xx response so Pub/Sub retries.
- At POC scale: 12,000 source-minutes per minute is about 200 rows/s, a small fraction of one Bigtable node.

## 8.4 C4 · Hot counters (Bigtable)

Instance `bi-bigtable` (shared, 1 SSD node, `us-central1-b`) holds table `eps_counters` (garbage collection: max age 35 days) and two CMVs:

```sql
-- CMV tenant_hourly: live tenant tiles (rows keyed by GROUP BY columns)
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
```

`source_daily` has the same shape. It is keyed by `tenant_id, source_id` with `TIMESTAMP_TRUNC(_timestamp, DAY)`, and adds `MAX(_timestamp)` as `last_seen` and a count of active minutes. The dashboard's coverage tile and the 15-minute silence sweep (§10.2) read `last_seen`. `source_daily` is defined directly on `eps_counters`, not on `tenant_hourly` (a CMV cannot read another CMV).

Design notes:

- No `_key` alias is needed; the GROUP BY columns become the CMV row key.
- `COUNT(DISTINCT)` is not supported, so distinct sources use `HLL_COUNT.INIT`.
- Key parts are written into family `k` at write time instead of parsing `_key` with `SPLIT`.
- The CMV query is immutable. A change means creating a new CMV and switching readers to it.

## 8.5 C5 · System of record (Spanner)

Database `pulse` on the shared `bi-spanner` instance (Enterprise edition, 100 PU, `us-central1`):

```sql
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
CREATE ROLE finops_reader;
GRANT SELECT(tenant_id, name, region, segment) ON TABLE Tenants TO ROLE finops_reader;
GRANT SELECT(tenant_id, contract_id, licensed_eps, tier, start_date, renewal_date,
             overage_policy) ON TABLE Contracts TO ROLE finops_reader;   -- no price_per_eps
GRANT SELECT ON TABLE LogSources TO ROLE finops_reader;
ALTER DATABASE pulse SET OPTIONS (version_retention_period = '7d');
```

The generator's archetype labels are ground truth and live only in `pulse_eval`, never in Spanner, so neither the models nor the agent can read them. `finops_reader` uses column-level grants: the agent can read terms but not `price_per_eps`; value at risk reaches it only as a pre-computed number in `insights`. Because the grants are column-level, the agent's queries name columns explicitly (no `SELECT *`).

## 8.6 C6 · Analytics and AI (BigQuery)

The `pulse` dataset (US) holds the tables in §9.3. All transformations are SQL files under `pocs/pulse/sql/`. They run as BigQuery scheduled queries owned by `pulse-batch`:

| Query | Schedule (UTC) | Reads → writes |
|-------|----------------|----------------|
| `q_hourly_usage` | every hour at :05 | `minute_usage` → `hourly_usage` |
| `q_contract_snapshot` | every hour at :10 | Spanner (`EXTERNAL_QUERY`) → `contract_snapshot` |
| `q_detect` | every hour at :15 | `hourly_usage` → `anomalies` → `insights` (spike, parse, drop rows) |
| `q_forecast` | daily 02:00 | `daily_eps` → `forecasts` (TimesFM 2.5 + ARIMA_PLUS) → `insights` (breach, cost outlook) |
| `q_backtest` | weekly Sun 03:00 | `daily_eps` → `backtests` |
| `q_kmeans` | weekly Sun 04:00 | `tenant_features` → `tenant_clusters` (predict only with the frozen model; §10.3) |

## 8.7 C7 · Alert dispatcher and notifier (Cloud Run)

- **Dispatcher.** A Cloud Run Job with three Cloud Scheduler triggers: 03:00 UTC daily for breaches, :30 every hour for spikes and drops, and every 15 minutes for the silence sweep.
  - **Silence sweep.** It reads today's and yesterday's `source_daily` rows from the Bigtable CMV (≈ 24,000 rows), joins them with the source inventory in `contract_snapshot`, and writes a `silent_source` row to `insights` for every source with `feeds_detections = true`, `expected_interval_min ≤ 15` and no event for ≥ 60 minutes (or no row at all).
  - It selects `insights` rows with `status = 'new'` and `severity_rank <= 3` (critical = 1, high = 2, medium = 3, low = 4). Severity is stored as an integer rank because string comparison (`severity >= 'medium'`) would order the labels alphabetically.
  - It publishes each one to `pulse-alerts` with a deduplication key of `tenant_id|kind|breach_date or source_id|day`, then sets `status = 'sent'`.
- **Notifier.** A Cloud Run service behind a push subscription.
  - It formats a chat card or email showing the tenant, the issue, the projected date and interval, and a dashboard link.
  - Webhook secrets come from Secret Manager (`pulse-webhook`).
- **Triggering.** Cloud Scheduler calls the Cloud Run Jobs API (`jobs.run`) as `pulse-batch`, which holds `roles/run.invoker` on the job; Eventarc cannot target jobs directly.

## 8.8 C8 · Executive dashboard (App Engine Standard)

- **Runtime.** App Engine Standard, `python314`, F2 instances, min 0 (min 1 on demo day). Service `pulse-console` with a user-managed service account `pulse-console`.
- **Access.** IAP is on the App Engine app. Access is granted through `roles/iap.httpsResourceAccessor` to the group `pulse-execs`. Terraform uses `google_iap_settings` and `google_iap_web_type_app_engine_iam_member`; the removed `google_iap_brand` and `google_iap_client` resources are not used.
- **Views:**
  - **Portfolio pulse:** live EPS tiles from the Bigtable CMV and a 90-day portfolio fan chart.
  - **Licence radar:** breach date, gap, value at risk and renewal date.
  - **Coverage:** silent sources by criticality, with live `last_seen`.
  - **Cost outlook:** per-tenant cost forecast and margin band.
  - **Archetypes & model quality:** cluster map, plus a backtest tile showing WAPE with its CI and interval coverage.
- **Performance.** Pages read pre-computed tables only. Query results are cached for 5 minutes (insights change hourly at most). Target p95 < 2 s.
- **Why App Engine.** It is chosen on merit: zero-ops versions and traffic splitting for demo-safe releases, IAP integration, and it is one of the sponsor's priority services. Cloud Run with native IAP is an equally valid alternative (ADR-4).

## 8.9 C9 · FinOps agent (ADK 2.x on Agent Runtime)

- **Model and runtime.** `gemini-3.8-flash` (GA, global endpoint) through `bi_shared.llm`. The agent runs on Agent Runtime as `pulse-agent`.
- **Tools.** All tools are read-only, take typed parameters, and return `{status, data}`. There is no free-form SQL.

| Tool | Reads | Returns |
|------|-------|---------|
| `get_forecast(tenant_id, horizon_days≤90)` | `forecasts`, `daily_eps` | Last 90 days actuals, forecast, 80/95% intervals, model and run date |
| `licence_exposure(tenant_id \| top_n)` | `insights` + Spanner `Contracts` (database role `finops_reader`, set as `database_role` on the Spanner client) | Licensed EPS, tier, renewal, breach date, gap, value at risk (pre-computed) |
| `silent_sources(tenant_id?, hours≤72)` | `anomalies`, `contract_snapshot` | Silent sources with criticality and `feeds_detections` |
| `archetype_summary(tenant_id)` | `tenant_clusters`, `tenant_features` | Archetype, distance to centroid, drift since last run (frozen model) |
| `render_chart(spec)` | Tool outputs only | PNG chart (Vega-Lite rendered server-side) |

- **Instructions.** Quote numbers only from tool outputs. Always show the interval and the word "projected" for future values. Never recommend a price; suggest the next tier and say who decides.
- **Publishing.** `agents-cli publish gemini --gemini-app-id <app>`.

## 8.10 C10 · Conversational access (Gemini Enterprise)

The agent is published to the Gemini Enterprise app used by account teams. Users authenticate with SSO; the agent runs as its own service account, so users cannot widen its data access. The converse also holds: every user who can see the agent sees the same portfolio-wide data, so the agent is shared only with the account-team group. Per-user, per-tenant authorisation is out of scope for the POC (synthetic data) and is a production requirement (§18). Sample prompts are pinned in the agent card:

- "Which renewals in Q1 are breach risks?"
- "Why did T-0087's cost jump last week?"
- "Which critical sources are silent right now?"

# 9. Data design

![Figure 4.5 — Data model](diagrams/F5_data_model.png)

## 9.1 Counter message schema

| Field | Type | Notes |
|-------|------|-------|
| `minute` | TIMESTAMP | Start of the minute, UTC |
| `tenant_id` | STRING | UUID-like, shared across stores |
| `source_id` | STRING | UUID-like, shared across stores |
| `source_type` | STRING | firewall, idp, edr, cloud_audit, email, proxy, dns, saas |
| `events`, `bytes`, `parse_errors`, `dropped` | INT64 | Counts for the minute; `events / 60` = average EPS for the minute |

## 9.2 Bigtable design

| Item | Value |
|------|-------|
| Row key | `tenant_id#source_type#source_id#yyyyMMddHHmm` (tenant first for locality; one tenant-source is contiguous for range scans) |
| Families | `c` (events, bytes, parse_errors, dropped as decimal strings), `k` (tenant_id, source_type, source_id) |
| GC | max age 35 days (serving only; BigQuery keeps history) |
| CMVs | `tenant_hourly`, `source_daily` (2 of the 5 allowed per table) |
| Volume (POC) | 12,000 × 1,440 = 17.3 M rows/day; ≈ 150 bytes/row ≈ 2.6 GB/day uncompressed; ≈ 90 GB at the 35-day cap |
| Hot-spotting | Tenant-first keys spread writes across tablets; no monotonically increasing prefix |

## 9.3 BigQuery datasets

All tables are partitioned by day and clustered by `tenant_id`.

| Table | Grain | Key columns | Retention |
|-------|-------|-------------|-----------|
| `minute_usage` | source-minute | minute, tenant_id, source_id, message_id, publish_time (may contain redelivery duplicates) | 35 days |
| `hourly_usage` | source-hour (dense: zero rows for inventory sources that sent nothing) | hour, tenant_id, source_id; events, bytes, parse_errors, dropped, eps_avg, eps_p95 | 25 months |
| `tenant_minute_usage` | tenant-minute | minute, tenant_id, events (backfill from the generator; live from de-duplicated `minute_usage`) | 25 months |
| `daily_eps` (view) | tenant-day | day, tenant_id, eps_p95, eps_avg (from `tenant_minute_usage`); bytes (from `hourly_usage`) | n/a |
| `cost_daily` | tenant-day-SKU | day, tenant_id, service, sku_group, cost | 25 months |
| `contract_snapshot` | tenant-hour | snapshot_ts, tenant_id, licensed_eps, tier, renewal_date, price_per_eps | 25 months |
| `forecasts` | run-model-tenant-day | run_date, model, tenant_id, forecast_timestamp, forecast_value, interval bounds, confidence_level, status | 25 months |
| `backtests` | origin-model-horizon-tenant-day | origin_date, model, horizon, actual, forecast, abs_err, in_80, in_95 | 25 months |
| `anomalies` | source-hour | hour, tenant_id, source_id, kind, is_anomaly, anomaly_probability, lower/upper bound, actual | 25 months |
| `tenant_clusters` | run-tenant | run_date, tenant_id, centroid_id, nearest_centroids_distance, archetype | 25 months |
| `insights` | run-tenant-kind | run_date, tenant_id, kind, breach_date, gap_eps, value_at_risk, severity, status, evidence (JSON) | 3 years |

`eps_p95` in `hourly_usage` is the 95th percentile of the 60 per-minute EPS values in the hour. `daily_eps.eps_p95` is the 95th percentile of the 1,440 per-minute tenant EPS values in the day (`APPROX_QUANTILES(events / 60, 100)[OFFSET(95)]` over `tenant_minute_usage`). It is computed the same way for the whole history, so there is no break in the series where the backfill meets live data. (Percentiles cannot be summed, so a tenant p95 cannot be rebuilt from per-source hourly p95 values.)

`hourly_usage` is **dense**: `q_hourly_usage` cross-joins the source inventory with the hour and fills missing source-hours with 0. Without this, a source that stops sending simply has no rows, and neither `AI.DETECT_ANOMALIES` nor any SQL rule would see it.

Ground truth (injected events, breach trajectories and archetype labels) lives in a separate dataset, `pulse_eval`. The detection and forecasting service account has no access to it.

## 9.4 Spanner design

See §8.5. Analytics never queries Spanner nodes directly: `EXTERNAL_QUERY` uses a connection with Data Boost enabled (Data Boost must be set when the connection is created). The caller needs `roles/bigquery.connectionUser` on the connection plus `roles/spanner.databaseReaderWithDataBoost` on the database. The agent reads through fine-grained access control: `roles/spanner.fineGrainedAccessUser` plus `roles/spanner.databaseRoleUser` with an IAM condition limiting it to `finops_reader` (`resource.type == "spanner.googleapis.com/DatabaseRole" && resource.name.endsWith("/finops_reader")`); without the condition the principal could assume every database role.

## 9.5 Mock data specification

| Item | Value |
|------|-------|
| Tenants / sources | 300 / ≈ 12,000 |
| History | 18 months hourly (548 days; 13,140 hours) ≈ 158 M source-hour rows ≈ 16 GB; plus ≈ 237 M tenant-minute rows ≈ 5–7 GB |
| Live stream | 17.3 M source-minutes/day |
| Portfolio scale | Synthetic portfolio p95 ≈ 1.8 M EPS (counters only; no events are generated) |
| Injected events | 25 spikes, 40 silences, 15 breaches per seed; 5 seeds for evaluation |
| Seeds | Fixed and recorded in `pulse_eval.runs` for reproducibility |

## 9.6 Business definitions (to be confirmed by CFO)

| Term | Definition in the POC |
|------|------------------------|
| Licensed EPS | `Contracts.licensed_eps` for the active contract |
| Usage EPS (daily) | p95 of per-minute tenant EPS in the UTC day |
| Expected breach date | First forecast day, before `renewal_date`, where `forecast_value > licensed_eps` |
| Possible breach date | First forecast day, before renewal, where the 95% upper bound is above `licensed_eps` |
| Gap EPS | `max(forecast_value) − licensed_eps` over the window from breach date to renewal |
| Value at risk | `gap_eps × price_per_eps × (months from breach date to renewal) / 12`, with `price_per_eps` an annual price (illustrative; the real overage policy may differ) |
| COGS (tenant-day) | Sum of `cost_daily.cost` for the tenant, with platform overhead allocated by events share |
| Silent source | A source with `feeds_detections = true` and `expected_interval_min ≤ 15` with no events for ≥ 60 minutes (sweep), or any `feeds_detections` source whose hourly count is below the anomaly lower bound (drop) |

# 10. AI/ML design

## 10.1 Forecasting: TimesFM 2.5 and ARIMA_PLUS

**Target and granularity.** The target is daily p95 EPS per tenant (300 series × 548 days), with a 90-day horizon. Daily granularity is chosen deliberately:

1. Licences and capacity are managed in days, not hours.
2. A 90-day horizon is 90 points. That is inside the limits of TimesFM 2.5 and TimesFM 3.0 (≤ 1,024).
3. Daily p95 removes intra-day noise that does not matter for a licence decision.

Hourly seasonality is handled where it matters, in anomaly detection (§10.2).

```sql
-- q_forecast (TimesFM 2.5, the default model)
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
```

The 80% interval comes from a second call with `confidence_level => 0.80`. Both calls are cheap at 300 series. `context_window => 512` is one of the allowed TimesFM 2.5 values and uses the most recent 512 days (≈ 17 months); older points are ignored. In the backtest the earliest origin has only ≈ 308 days of history, so the model simply uses what exists. TimesFM 3.0 (Preview) can be swapped in by changing `model => 'TimesFM 3.0'`. Its multivariate mode (`target_cols`, `past_covariate_cols`, `future_covariate_cols`) could add known future covariates such as planned onboarding waves; this is an optional experiment, not a dependency.

```sql
-- ARIMA_PLUS baseline (explainable: trend, seasonality, holiday and step changes)
CREATE OR REPLACE MODEL pulse.arima_daily_eps
OPTIONS (model_type = 'ARIMA_PLUS', time_series_timestamp_col = 'day',
         time_series_data_col = 'eps_p95', time_series_id_col = 'tenant_id',
         horizon = 90, auto_arima = TRUE, data_frequency = 'DAILY',
         holiday_region = 'US', clean_spikes_and_dips = TRUE)
AS SELECT tenant_id, day, eps_p95 FROM pulse.daily_eps WHERE day < CURRENT_DATE();

SELECT * FROM ML.EXPLAIN_FORECAST(MODEL pulse.arima_daily_eps,
                                  STRUCT(90 AS horizon, 0.95 AS confidence_level));
```

`ML.EXPLAIN_FORECAST` breaks the forecast into trend, weekly seasonality and step changes; the agent uses this for "why" questions. If known future drivers become available, `ARIMA_PLUS_XREG` is the covariate fallback for ARIMA.

**Model selection.** The weekly backtest (§10.5) computes WAPE per model on held-out windows. The dashboard shows the model with the lower portfolio WAPE when its 95% bootstrap CI for the WAPE difference excludes zero. Otherwise it shows TimesFM 2.5 (no training, GA), and the other model stays available as a toggle.

## 10.2 Anomaly detection: spikes, parse-error bursts and silent sources

```sql
-- q_detect: score the last complete hour for every source.
-- @run_time is supplied by the scheduled query; hourly_usage is dense (zero-filled).
DECLARE cutoff TIMESTAMP DEFAULT TIMESTAMP_SUB(TIMESTAMP_TRUNC(@run_time, HOUR), INTERVAL 1 HOUR);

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
```

`AI.DETECT_ANOMALIES` returns the ID columns plus `time_series_timestamp`, `time_series_data`, `is_anomaly`, `lower_bound`, `upper_bound`, `anomaly_probability` and `ai_detect_anomalies_status`; the input column names (`hour`, `events`) are not passed through, hence the aliases. The same statement then merges new anomaly rows into `insights` so the hourly dispatcher sees them.

- **Spikes.** Events above `upper_bound`. A parallel call on `parse_errors` flags parse-error bursts (kind `parse`).
- **Silences: two rules.**
  - *Complete silence (sweep).* Every 15 minutes the dispatcher reads `last_seen` from the Bigtable CMV `source_daily` and flags any source with `feeds_detections = true` and `expected_interval_min ≤ 15` that has sent nothing for ≥ 60 minutes. This catches full outages within ≈ 65–80 minutes, including on low-volume sources where the model's lower bound is already near zero. It needs no BigQuery scan.
  - *Drop (model).* An hourly count below `lower_bound` on a `feeds_detections` source. This catches partial loss (for example one collector of several failing). Because `hourly_usage` is dense, a source that sends nothing appears as a 0 and is scored too.
  - Severity scales with criticality (§10.4). Sources with `expected_interval_min` > 15 (batch-style sources) are covered by the drop rule only, with a longer threshold of `2 × expected_interval_min`, to avoid false positives on naturally intermittent feeds.
- **Threshold.** `anomaly_prob_threshold` is tuned on seed 1 only and evaluated on seeds 2–5 (§14.3). The starting value is 0.95.
- **History.** 90 days × 24 hours = 2,160 points per series, inside the TimesFM 2.5 limit (15,360; the function picks the smallest allowed `context_window` that covers the input, here 4,096).

## 10.3 Tenant archetypes (BigQuery ML K-means)

Features per tenant (`tenant_features`, last 90 days):

- log monthly growth slope
- weekday/weekend ratio and business-hours share
- coefficient of variation of daily EPS
- spike rate per 30 days
- source-mix entropy
- parse-error rate
- utilisation (p95 / licensed EPS)

```sql
CREATE OR REPLACE MODEL pulse.tenant_kmeans
OPTIONS (model_type = 'KMEANS', num_clusters = 4,
         kmeans_init_method = 'KMEANS++', standardize_features = TRUE)
AS SELECT * EXCEPT (tenant_id) FROM pulse.tenant_features;

-- weekly: predict only (the model above is trained once at G2 and then frozen)
INSERT INTO pulse.tenant_clusters
SELECT CURRENT_DATE(), tenant_id, centroid_id,
       (SELECT MIN(d.distance) FROM UNNEST(nearest_centroids_distance) d), NULL
FROM ML.PREDICT(MODEL pulse.tenant_kmeans, TABLE pulse.tenant_features);
```

- **Choosing k.** k is swept over 4, 5 and 6 with `ML.EVALUATE` (Davies-Bouldin index, lower is better) and a silhouette check in a notebook. The chosen k is fixed for the POC.
- **Naming clusters.** Clusters are named from their centroids (`ML.CENTROIDS`), for example "high growth". On synthetic data, agreement with the hidden archetypes is measured with the adjusted Rand index (target ≥ 0.6).
- **Drift.** The model is trained once (at G2) and then frozen; the weekly job only predicts. Retraining weekly with `CREATE OR REPLACE` would move the centroids and could renumber them, which would make week-over-week distances meaningless. A tenant whose distance to its assigned centroid grows by more than 2 standard deviations (of that cluster's distances) week over week, or whose `centroid_id` changes, is flagged as drifting. A retrain is a deliberate monthly step, with clusters matched to the previous run by centroid similarity.

## 10.4 Exposure scoring and insights

`insights` is written by one SQL statement per kind, all with the same `run_date`. Kinds:

- `licence_breach`: expected or possible breach before renewal, using §9.6.
- `cost_outlook`: forecast EPS × unit cost, with interval.
- `silent_source`, `spike` and `parse`: from the silence sweep and `anomalies`, written as they occur and rolled up per source per day for the dashboard.
- `archetype_drift`.

Severity rules:

- **Critical (rank 1):** expected breach within 30 days, or a silent source with criticality 4.
- **High (rank 2):** expected breach within 60 days, or a silent source with criticality 3.
- **Medium (rank 3):** any other expected breach, a possible breach only, a silent source with criticality 1–2, a spike or a parse-error burst.
- **Low (rank 4):** cost outlook changes and archetype drift (dashboard and agent only; not alerted).

Severity is stored as both a label and an integer `severity_rank`, and alert selection uses the rank.

The `evidence` JSON stores the input rows (forecast run, contract snapshot, anomaly rows), so any number can be traced.

## 10.5 Evaluation

| Question | Method | Metric and CI |
|----------|--------|---------------|
| Is the forecast accurate? | Rolling-origin backtest: 6 origins, 30 days apart, the last one 90 days before the end of the data (origins at end − 240 … end − 90 days), so all three horizons have actuals for every origin; context = data before the origin; horizons 30, 60 and 90 days | **WAPE** = Σ\|y − ŷ\| / Σ\|y\| (portfolio and per tenant); **sMAPE** (median over tenants); 95% CI by bootstrap over tenants (1,000 resamples) |
| Is the uncertainty honest? | Same backtest | Empirical coverage of the 80% and 95% intervals (targets 72–88% and 90–98%); mean interval width relative to actual |
| Which model is better? | Paired comparison on identical windows | Bootstrap CI of the WAPE difference (TimesFM − ARIMA_PLUS); a winner only if the CI excludes 0 |
| Are breaches caught early? | 15 breaches per seed; as-of replay of the daily forecast (§14.3 step 5) | Share flagged ≥ 30 days ahead (Wilson 95% CI); false breach flags per seed |
| Are spikes and silences caught? | Injected labels, seeds 2–5 held out | Recall within 2 h, precision, time to detect (median, p90); Wilson 95% CI |
| Are archetypes meaningful? | Hidden archetype labels | Adjusted Rand index; Davies-Bouldin per k |
| Is the agent useful and correct? | 30 golden questions (10 forecast, 10 exposure, 10 coverage) | Numeric exact match against the source tables (`insights`, `forecasts`; must be 100%); LLM judge (`gemini-3.1-pro-preview`, Preview; rubric 1–5 on groundedness, clarity, actionability), plus a human spot check of 10 |

MAPE is not used because it explodes on near-zero series (silent or small sources) and penalises over- and under-forecasts asymmetrically. WAPE weights tenants by volume, which matches how COGS and capacity behave. sMAPE is reported per tenant so small tenants are not hidden.

**Sample size note.** With 25 spikes per seed, a recall of 0.90 has a Wilson 95% CI of about 0.72–0.97, which is too wide to support a claim. Pooling seeds 2–5 gives 100 spikes and 160 silences; at recall 0.90 the spike CI narrows to about 0.83–0.94. The exit criterion is judged on the pooled hold-out.

# 11. Security, privacy & governance

## 11.1 Threat model (POC scope)

| Threat | Vector | Mitigation |
|--------|--------|------------|
| Unauthorised dashboard access | Public App Engine URL | IAP on the whole app; group-based access; no unauthenticated routes |
| Forged counter messages | Direct calls to the writer | Push endpoint requires an OIDC token from `pulse-writer`; ingress restricted to internal and Pub/Sub push |
| Agent data exfiltration or prompt injection | Crafted chat prompts | Read-only typed tools; no free-form SQL; the Spanner database role limits tables and columns; answers must cite tool outputs; agent shared only with the account-team group |
| Commercial data leakage | Contract prices in answers | `price_per_eps` is used only inside `value_at_risk`; the `finops_reader` role has column-level grants that exclude `price_per_eps`, so the agent cannot read it at all |
| Over-privileged automation | Broad project roles | One SA per runtime; dataset, table, topic and secret-level grants (§11.2) |
| Cost runaway | Forgotten Bigtable node, unbounded queries | Budgets with alerts at 50% and 90%; `make bt-min` and `make destroy`; maximum bytes billed on scheduled queries |

## 11.2 Identity and access

All roles carry the `roles/` prefix. This table matches Figure 4.6 one to one.

| Service account | Runtime | Granted roles (resource scope) |
|-----------------|---------|--------------------------------|
| `pulse-gen` | Generator (Cloud Run Job) | `pubsub.publisher` (topics `ingest-metrics`, `ingest-metrics-flat`); `storage.objectCreator` (bucket); `spanner.databaseUser` (database `pulse`, seed only) |
| `pulse-writer` | Counter writer (Cloud Run service) | `bigtable.user` (table `eps_counters`); `run.invoker` (own service; push OIDC identity) |
| `pulse-batch` | Scheduled queries + dispatcher job | `bigquery.jobUser` (project); `bigquery.dataEditor` (dataset `pulse`); `bigquery.connectionUser` (Spanner connection); `spanner.databaseReaderWithDataBoost` (database `pulse`); `bigtable.reader` (CMV `source_daily`, silence sweep); `storage.objectViewer` (bucket); `pubsub.publisher` (topic `pulse-alerts`); `run.invoker` (dispatcher job, used by Cloud Scheduler) |
| `pulse-notify` | Notifier (Cloud Run service) | `secretmanager.secretAccessor` (secret `pulse-webhook`); `run.invoker` (own service; push OIDC identity) |
| `pulse-console` | Executive dashboard (App Engine) | `bigquery.jobUser` (project); `bigquery.dataViewer` (dataset `pulse`); `bigtable.reader` (CMVs, live tiles) |
| `pulse-agent` | FinOps agent (Agent Runtime) | `bigquery.jobUser` (project); `bigquery.dataViewer` (dataset `pulse`); `spanner.fineGrainedAccessUser` + `spanner.databaseRoleUser` (conditioned to `finops_reader`); `aiplatform.user` (Gemini) |

Other grants:

- **Humans.** `roles/iap.httpsResourceAccessor` on the App Engine app for the group `pulse-execs`. `roles/iam.serviceAccountUser` on `pulse-batch` for the engineer who creates scheduled queries.
- **Service agents.** The Pub/Sub service agent gets `bigquery.dataEditor` on table `minute_usage` (BigQuery subscription), and, for dead-lettering, `pubsub.publisher` on `ingest-metrics-dlq` and `pubsub.subscriber` on `writer-push` (without these, failed messages are retried forever instead of dead-lettered). The Cloud Scheduler jobs run the dispatcher as `pulse-batch`; `roles/run.invoker` on the job is the documented role for executing Cloud Run jobs.
- **What nobody gets.** No SA has Owner or Editor, and no SA key files exist. `pulse_eval` (ground truth) is readable only by the evaluation notebook's user identity.

## 11.3 Data protection & privacy

- **Data minimisation.** Only counters and contract metadata; no log payloads, no personal data. Tenant names are generated.
- **Encryption.** Google-managed keys by default. CMEK for Spanner, Bigtable, BigQuery and Cloud Storage is a single Terraform variable (`cmek_key`).
- **Before any real data.** A Sensitive Data Protection inspection of the cost export and the contract fields runs first, and real tenant names are pseudonymised in `contract_snapshot`.
- **Residency.** Runtimes and data stay in the US. Gemini calls use the `global` endpoint, which gives **no residency guarantee**; switch to a regional endpoint where residency is required. Agent prompts contain tenant IDs and aggregates only.

## 11.4 AI governance

- **Transparency.** Every forecast shows its model, run date and interval. The dashboard's model-quality tile shows the latest backtest.
- **Human decision.** Pulse never changes a price, contract or capacity setting. Alerts and agent answers recommend; named owners decide.
- **Model choice is evidence-based.** The bake-off rule (§10.1) is written down before the backtest runs.
- **Agent guardrails.** System instructions ban unquoted numbers and price recommendations. The golden-question suite runs in CI on every agent change, and the exact-match check must stay at 100%.

## 11.5 Audit & compliance hygiene

- Admin Activity audit logs are always on. Data Access logs are enabled for BigQuery, Spanner and Bigtable.
- Logs are routed to a dedicated log bucket with 400-day retention. The bucket is **not locked** in the POC: a locked bucket cannot be deleted until every entry ages out, which would contradict `make destroy`. Locking is a production step (§18).
- `insights` keeps 3 years of evidence JSON.
- Spanner PITR is 7 days (`version_retention_period`). BigQuery time travel is 7 days.

# 12. Non-functional requirements

## 12.1 Performance

| Metric | Target (POC) | How measured |
|--------|--------------|--------------|
| Counter freshness (event minute → CMV row) | < 60 s p95 | Generator timestamps versus CMV read |
| Live tile freshness (minute → dashboard) | < 5 min | Synthetic probe tenant |
| Silence time to detect | ≤ 2 h for ≥ 85% (design ≈ 65–80 min) | Injected labels |
| Nightly forecast + insights | < 30 min | Job timestamps |
| Dashboard page | p95 < 2 s | Load test, 20 concurrent users |
| Agent answer | p50 < 8 s, p95 < 15 s | Golden questions |

## 12.2 Scalability and sizing

**Pulse cost scales with series count, not EPS.** Pulse ingests one counter row per source per minute, whatever the EPS of that source. The sizing driver is the number of tenant-source series.

| Quantity | POC (synthetic) | Production illustration |
|----------|-----------------|--------------------------|
| Tenants × sources | 300 × 40 = 12,000 series | 3,000 × 100 = 300,000 series |
| Portfolio ingest represented | ≈ 1.8 M EPS (p95) | ≈ 2 M EPS average, higher at peak |
| Counter rows | 12,000/min = 200/s | 300,000/min = 5,000/s |
| Bigtable | 1 SSD node, < 5% CPU | 3 SSD nodes for headroom and CMV maintenance; ×2 with a replica cluster for HA |
| `minute_usage` in BigQuery | 17.3 M rows/day, ≈ 2 GB/day | 432 M rows/day, ≈ 50 GB/day; 35-day retention ≈ 1.7 TB |
| `hourly_usage` | 288 k rows/day | 7.2 M rows/day |
| Forecast | 300 series × 548 points, daily | 3,000 series, daily (trivial for `AI.FORECAST`) |
| Anomaly detection | 12,000 series hourly × 2,160-point history (≈ 26 M points, ≈ 2.3 GB scanned per call) | Hourly on critical sources only (≈ 20%, 60,000 series, ≈ 130 M points per run); all sources daily; `last_seen` silence sweep every 15 min for all |
| Pub/Sub | ≈ 3.5 GB/day per topic (nested and flat) | ≈ 85 GB/day; a flat-only or repeated-record landing (§8.2) avoids publishing twice |

The arithmetic behind the table:

- **Bigtable.** At ≈ 10,000 simple writes/s per SSD node as a planning figure, 5,000 rows/s fits on one node. Three nodes leave room for CMV maintenance, reads by the dashboard and the usage API, and node loss. *Verify* with a load test before committing (§19.4).
- **Anomaly detection.** Detection is the only component whose cost grows faster than linearly with ambition: hourly scoring of every source multiplies points scored by 24. Hourly scoring is therefore limited to critical sources, which are the ones where silence is a detection gap.

## 12.3 Availability & resilience (POC)

- **Scope.** Single region, best effort. Subscriptions retain messages for 7 days (acknowledged messages too, with `retain_acked_messages`), and `seek` allows replay.
- **Writer.** Idempotent, with a dead-letter topic.
- **Recovery.** Bigtable's 35-day minute window is rebuildable from `minute_usage` in BigQuery (35 days); `seek` replay covers the last 7 days only if the subscription retains acknowledged messages (`retain_acked_messages`, set in Terraform). Spanner has 7-day PITR. BigQuery has time travel plus re-runnable SQL.
- **Demo day.** `min_instances: 1` on the dashboard and the writer.
- **Production.** Production targets (99.9% for live tiles, RPO 0 for contracts) are discussed in §18.

## 12.4 Cost (4-week POC, approximate list prices, illustrative; verify in the pricing calculator)

| Resource | Sizing | ≈ Monthly |
|----------|--------|----------:|
| Bigtable | 1 SSD node (≈ $0.65/node-hour × 730 h) + ≈ 90 GB SSD storage | $480–520 |
| Spanner Enterprise | 100 PU; < 5 GB; Data Boost for federated reads | $90–130 |
| BigQuery | ≈ 90 GB storage; ≈ 6 TB on-demand scans (hourly detect ≈ 3.1 TB: two calls × ≈ 2.3 GB × 24 × 28; forecasts, backtests and replays ≈ 0.5 TB; build and ad-hoc ≈ 2 TB); `AI.FORECAST` / `AI.DETECT_ANOMALIES` charges | $50–100 |
| Pub/Sub | ≈ 105 GB/month on each of two topics (nested and flat); push and BigQuery-subscription deliveries; retained acknowledged messages | $10–25 |
| Cloud Run | Writer, notifier, generator and dispatcher jobs (silence sweep every 15 min); scale to zero | $10–30 |
| App Engine Standard | F2, min 0 (min 1 on demo day) | $0–25 |
| Agent Runtime | ≈ 1 vCPU-hour/day during build and demos | $20–60 |
| Gemini | ≈ 5 M tokens (`gemini-3.8-flash`; judge `gemini-3.1-pro-preview`, Preview) | $5–25 |
| Cloud Storage | ≈ 25 GB backfill (source-hour + tenant-minute) and cost files | < $2 |
| Logging and Monitoring | Within free allotments, plus Data Access logs | $0–15 |
| **Base total** | | **≈ $665–930** |
| *With Bigtable deleted between sessions* | Node up ≈ 8 days a month (`make bt-delete`, re-seed in ≈ 15 min) | *≈ $310–555* |

Not included: Gemini Enterprise seats (existing licences). Bigtable is the biggest lever; it cannot be paused, so outside demos the instance is deleted and re-seeded from the backfill. The shared instance is used when Pulse runs inside Waypoint, so its marginal Bigtable cost there is close to zero. If the TimesFM 3.0 experiment is run, budget its token pricing separately (in force from 2026-12-01).

## 12.5 Observability

A Cloud Monitoring dashboard shows:

- Pub/Sub backlog and oldest unacked age, and dead-letter depth.
- Writer latency and errors.
- Bigtable CPU and CMV staleness.
- Scheduled query success and duration.
- Insights row counts per run, dispatcher sends, agent latency and tokens.
- Cost to date.

Alerts fire on:

- a backlog older than 5 minutes
- any message in the dead-letter topic
- a failed scheduled query or dispatcher run (a missed silence sweep is a silent blind spot)
- an insights run with 0 rows
- budget at 50% and 90%

## 12.6 Maintainability & portability

- **Code and infrastructure.** Python 3.14 with `uv`; Terraform for all infrastructure (`google_bigtable_materialized_view` for CMVs; IAP via `google_iap_settings`); SQL in versioned files with dbt-style tests (row counts, uniqueness, not-null); ADK tool contracts in pydantic.
- **Portability.** Forecasts and anomalies are plain BigQuery tables, so a later move to another model (for example a fine-tuned TimesFM) changes one SQL file.

# 13. Implementation plan

## 13.1 Work breakdown structure

| WBS | Work package | Owner | Effort (person-days) |
|-----|--------------|-------|---------------------:|
| 1 | Platform & IaC (project, SAs, Spanner database, Bigtable table + CMVs, BigQuery, Pub/Sub, budgets) | Data engineer | 3 |
| 2 | Synthetic generator (universe, archetypes, labels, backfill, live stream, cost export) | Data engineer | 4 |
| 3 | Counter writer + load test | Data engineer | 2 |
| 4 | BigQuery pipelines (hourly usage, federated contracts, daily view, insights) | CE | 3 |
| 5 | Forecasting + backtest + bake-off | CE | 4 |
| 6 | Anomaly detection + K-means + tuning | CE | 3 |
| 7 | Executive dashboard (5 views) | Front-end engineer | 7 (0.5 FTE × 3 weeks) |
| 8 | FinOps agent (5 tools), Agent Runtime, Gemini Enterprise publish, golden questions | CE | 4 |
| 9 | Dispatcher + notifier | Data engineer | 2 |
| 10 | Security review, audit check, runbook | CE + data engineer | 2 |
| 11 | Evaluation report, demo rehearsal, readout, decision memo | CE | 3 |
| | **Total** | | **≈ 37 person-days** |

The team is a Customer Engineer / lead architect (1.0 FTE), a data engineer (1.0) and a front-end engineer (0.5) for 4 weeks. That is ≈ 50 person-days of capacity against ≈ 37 planned, leaving ≈ 25% contingency.

## 13.2 Timeline

![Figure 4.7 — Approach & delivery plan](diagrams/F7_approach_delivery_plan.png)

| Week | Focus | Gate at end of week |
|------|-------|---------------------|
| 0 (day 1) | Kick-off, data contract, IAM plan | G0: scope, definitions and IAM plan signed |
| 1 | IaC, generator, backfill landed, writer live | G1: 18 months landed; live counters < 60 s |
| 2 | Pipelines, forecasts, backtest, first anomaly runs | G2: backtest WAPE and coverage meet §14.2 |
| 3 | Dashboard, agent, alerts, tuning | G3: 5 views live; agent judge ≥ 4/5 |
| 4 | Evaluation on hold-out seeds, security review, rehearsal, readout | G4: decision to fold into Waypoint |

A failed gate moves scope, not the date:

- **G1.** Replace the live stream with replay of the backfill.
- **G2.** Ship ARIMA_PLUS only, with TimesFM as an appendix.
- **G3.** The agent drops to three tools.

## 13.3 Environments

| Environment | Purpose | Notes |
|-------------|---------|-------|
| `local` | Unit tests, generator, SQL lint | BigQuery and Bigtable emulators where possible; Spanner emulator for DDL |
| `poc` | Single project for build and demo | Everything in §11.2; budget alerts |
| `demo-offline` | Fallback | `DEMO_OFFLINE=1` serves snapshot tables and recorded agent answers |

## 13.4 CI/CD

- **Validation.** Cloud Build runs `ruff`, `pytest`, `terraform validate`, and SQL dry-runs (`bq query --dry_run`) for every SQL file.
- **Agent checks.** The golden-question suite runs against a staging agent on every agent change.
- **Deployment.** The dashboard deploys as a new App Engine version with no traffic, is smoke-tested, then promoted.
- **Images.** Images are stored in Artifact Registry (`bi-containers`).

## 13.5 Repository layout (planned implementation)

*Planned layout of the reference implementation; this repository currently contains the design only.*

```text
pulse-ingest-forecasting-cogs-gcp/
  infra/            # Terraform: SAs, Spanner db, Bigtable table + CMVs, BQ, Pub/Sub, Scheduler, IAP
  datagen/          # generator (Cloud Run Job), archetypes, ground truth
  services/writer/  # counter writer (Cloud Run)
  services/notify/  # notifier (Cloud Run)
  jobs/dispatcher/  # alert dispatcher (Cloud Run Job)
  sql/              # q_hourly_usage.sql, q_contract_snapshot.sql, q_detect.sql, q_forecast.sql, ...
  agent/            # ADK FinOps agent, tools, golden questions
  console/          # App Engine dashboard (python314)
  eval/             # backtest analysis, bootstrap CIs, detection scoring, report
  tests/
```

# 14. Test & evaluation strategy

## 14.1 Test levels

| Level | What | Tooling |
|-------|------|---------|
| Unit | Generator distributions, row-key builder, tool contracts, severity rules | pytest |
| SQL | Dry-run, schema, row counts, uniqueness, not-null, exposure rule on fixtures | `bq query --dry_run`, SQL assertions |
| Integration | Generator → Pub/Sub → writer → Bigtable → CMV; Pub/Sub → BigQuery subscription | Probe tenant with known counts |
| Load | 5× POC rate (1,000 rows/s) for 30 min on the writer | Locust; Bigtable CPU and latency |
| Model | Backtest, coverage, detection recall/precision, ARI | `eval/` notebooks writing `pulse_eval.results` |
| Agent | 30 golden questions; exact match plus judge | ADK eval + judge script |
| Security | IAM review against §11.2; IAP; no SA keys; dead-letter and budget alerts fire | Policy Analyzer, manual checklist |
| UAT | Timed walkthrough by CFO's and Chief Customer Success Officer's delegates | Script in §15 |

## 14.2 Success criteria (exit gate)

| # | Criterion | Target | Evidence |
|---|-----------|--------|----------|
| S1 | Portfolio WAPE, 30-day horizon, best model | ≤ 8% (95% CI upper bound ≤ 10%) | `backtests` |
| S2 | Median tenant WAPE, 30-day horizon | ≤ 15% | `backtests` |
| S3 | 95% / 80% interval coverage | 90–98% / 72–88% | `backtests` |
| S4 | Breaches flagged ≥ 30 days ahead / false breach flags | ≥ 13 of 15 per seed (pooled ≥ 85%) / ≤ 3 per seed | As-of replay vs `pulse_eval` |
| S5 | Spike recall within 2 h / silence recall within 2 h of onset | ≥ 0.90 / ≥ 0.85 (pooled hold-out); time-to-detect p50/p90 reported | Detection replay vs `pulse_eval` |
| S6 | Alert precision | ≥ 0.80 | Same |
| S7 | Dashboard p95 / live-tile freshness | < 2 s / < 5 min | Load test, probe |
| S8 | Agent: numeric exact match / judge | 100% / ≥ 4.0 of 5 | Golden questions |
| S9 | Reproducibility | `make up seed demo` and `make destroy` on a clean project | CI log |

## 14.3 Evaluation protocol

1. **Freeze.** Definitions (§9.6), thresholds and the bake-off rule are committed before the evaluation runs.
2. **Seeds.** Seed 1 is used for development and tuning (`anomaly_prob_threshold`, k, severity cut-offs). Seeds 2–5 are generated once, never inspected, and used only for the final evaluation.
3. **Backtest.** For each seed, run 6 rolling origins (30 days apart, at end − 240 … end − 90 days), with horizons of 30, 60 and 90 days, for TimesFM 2.5 and ARIMA_PLUS (one ARIMA_PLUS model per origin). Compute WAPE (portfolio and per tenant), sMAPE and interval coverage.
4. **Uncertainty.** Run 1,000 bootstrap resamples over tenants for the WAPE CIs and the paired WAPE difference, and use Wilson intervals for recall and precision.
5. **Breach lead time (as-of replay).** The generator's history is static, so "30 days ahead" is measured by replaying the daily forecast and exposure SQL as of every 7th day in the 120 days before each breach, using only data before that date. Lead time is the gap between the first as-of date with an expected-breach flag and the true crossing date (7-day resolution, so conservative). False breach flags are expected-breach flags on tenants whose true trajectory never crosses before renewal.
6. **Detection replay.** `q_detect` and the silence rule are replayed hour by hour (sweep: every 15 minutes) over each seed's labelled period, restricted to the labelled series plus a random sample of 1,000 unlabelled series to estimate precision; this keeps the replay to a few hundred GB scanned. A detection matches a label if it hits the same source within [start, start + 2 h]. Unmatched detections count as false positives, except on the 15 breach tenants, where growth is expected.
7. **Report.** One table per criterion with point estimate, CI and pass/fail. Failures are reported, not tuned away on the hold-out.

# 15. Demo script

![Figure 4.8 — Demo storyline](diagrams/F8_demo_storyline.png)

| Time | Scene | Presenter says | Behind the scenes |
|------|-------|----------------|-------------------|
| 0:00 | Portfolio pulse | "These tiles are live: 300 synthetic tenants, updated within a minute. The blue fan is the next 90 days with a 95% interval." | CMV `tenant_hourly`; `forecasts` |
| 0:50 | Licence radar | "Fifteen tenants will cross their licensed EPS before renewal. T-0142 first, in 41 days." | `insights` + Spanner contracts via Data Boost |
| 1:40 | Silent source | "A critical firewall feed went quiet two hours ago. That is a detection gap, not a quiet day." | CMV `last_seen` sweep; `AI.DETECT_ANOMALIES` lower bound for partial drops |
| 2:20 | Spike & parse errors | "Parse errors jumped 12× after a source upgrade; here is the cost for the day." | Upper bound on `parse_errors`; `cost_daily` |
| 3:00 | Archetypes | "Four behaviour types in this run. This steady tenant is drifting toward high growth." | Frozen K-means model; centroid distance drift |
| 3:45 | Ask the FinOps agent | In Gemini Enterprise: "Why is T-0142 breaching and what should we offer at renewal?" | ADK agent on Agent Runtime; 3 tool calls |
| 4:40 | Close | "On held-out windows, here is WAPE with its confidence interval, interval coverage and detection recall." | `pulse_eval.results` tile |

**Backup.** There is a recorded clip per scene. `DEMO_OFFLINE=1` serves snapshot tables and recorded agent answers. The demo tenant IDs and dates are fixed by seed, so the story is the same every time.

# 16. Business benefits & KPI/value model

## 16.1 KPIs

All values below are **projected, not measured in POC**. The POC measures model accuracy and detection on synthetic data (§14.2); business impact needs production data.

| KPI | Baseline (assumption) | Projected with Pulse | Assumption behind the projection |
|-----|-----------------------|----------------------|-----------------------------------|
| Time to see per-tenant usage | Days (billing export) | < 5 min | Counters published from the ingest path (A1) |
| Licence breaches known ≥ 30 days ahead | Few; found at renewal | ≥ 85% | Synthetic S4 result carries over to real growth patterns |
| Silent critical source to alert | Hours to days | ≤ 2 h | Expected cadence is known per source |
| Capacity headroom held "just in case" | 40% | 25% | Forecast intervals replace a fixed buffer |
| Analyst hours on monthly COGS reconciliation | 40 h/month | 10 h/month | Cost outlook and insights replace manual joins |

## 16.2 Illustrative value model

These are planning numbers for a hypothetical platform, not a customer estimate. The value model and the sizing illustration in §12.2 are independent examples (1,000 vs 3,000 tenants); neither is a forecast for any real platform.

| Lever | Inputs (illustrative) | Annual value |
|-------|------------------------|-------------:|
| Earlier licence true-ups | 1,000 tenants × 6% breaching per year × $150k average contract × 15% average gap × 50% captured earlier | ≈ $675k |
| Lower capacity headroom | $10M annual ingest infrastructure; headroom 40% → 25%: 10M × (1.40 − 1.25) / 1.40 | ≈ $1.07M |
| Analyst time | 30 h/month saved × 12 × $100/h | ≈ $36k |
| **Total (illustrative)** | | **≈ $1.8M per year** |

Sensitivity: the headroom lever dominates. If headroom only falls from 40% to 35%, it is worth ≈ $357k (10M × 0.05 / 1.40) and the total is ≈ $1.07M. The run cost of Pulse in production (§12.2, dominated by 6 Bigtable nodes and ≈ 50 GB/day into BigQuery) is in the low thousands of dollars per month (for example ≈ $3–5k), roughly 20–50× below these values. That ratio is only as good as the value assumptions.

## 16.3 Strategic benefits

- **Finance:** a forward COGS view with error bars, per tenant.
- **Engineering:** capacity decisions backed by backtested forecasts.
- **Customer success:** renewal and coverage conversations that start before the customer notices.
- **Product:** the same insights can become a customer-facing "Usage & Forecast" page (§18).


# 17. RAID log

## 17.1 Risks

| ID | Risk | Likelihood | Impact | Mitigation |
|----|------|------------|--------|------------|
| R1 | Synthetic archetypes are easier than real tenants, so accuracy is overstated | Medium | High | Technical Owner reviews generator parameters; report results per archetype; production pilot on real counters before claims |
| R2 | TimesFM underperforms on step changes from onboarding waves | Medium | Medium | ARIMA_PLUS with step-change detection is the fallback; TimesFM 3.0 future covariates as an experiment |
| R3 | Silence false positives on naturally intermittent sources | Medium | Medium | Sweep only for sources with expected interval ≤ 15 min; longer threshold for batch-style sources; tune on seed 1 |
| R4 | Bigtable cost when idle | High | Low | `make bt-delete` between sessions; shared instance inside Waypoint |
| R5 | `EXTERNAL_QUERY` with Data Boost misconfigured or blocked | Low | Medium | Fallback: hourly Spanner → BigQuery export by the dispatcher job |
| R6 | Agent quotes a wrong number | Low | High | Exact-match suite at 100% in CI; tools return numbers, the model does not compute them |
| R7 | Value model read as a commitment | Medium | Medium | "Projected / illustrative" labels everywhere; assumptions listed |

## 17.2 Assumptions

See §4.4 (A1–A5). The most important is A1: production ingest can emit per-source-minute counters.

## 17.3 Issues (open at v1.1)

| ID | Issue | Next step |
|----|-------|-----------|
| I1 | Production history before counters start has no tenant-minute series, so the daily p95 target cannot be rebuilt for it (the POC avoids this with a generated tenant-minute backfill) | In stage 2, start the backtest only after enough minute-level history exists, or use daily-average EPS as the target (A3) |
| I2 | BigQuery subscription needs flat messages; the generator publishes a flat variant (double publishing) | Production: flat messages from the sidecar, or a repeated-record landing with `UNNEST` (SMTs cannot split messages) |
| I3 | COGS allocation rule (platform overhead by events share) is a placeholder | Confirm with CFO at G0 |

## 17.4 Dependencies

| Dependency | Needed by | Owner |
|------------|-----------|-------|
| Shared Spanner and Bigtable instances (or Pulse-owned ones) | Week 1 | Google CE |
| Gemini Enterprise app ID for publishing | Week 3 | Customer IT / Google CE |
| Business definitions sign-off (§9.6) | G0 | CFO |
| Generator realism review | End of week 1 | Technical Owner |
| Demo audience access (IAP group, Gemini Enterprise seats) | Week 4 | Customer IT |

# 18. Production path & roadmap

| Stage | What changes | Exit |
|-------|--------------|------|
| 1 · Module in Waypoint | Pulse runs on the shared instances; counters from migration waves | Forecasts used in one wave plan |
| 2 · Shadow on real counters | A counter sidecar in the ingest tier publishes per-source-minute counts; real contracts read from the system of record; pseudonymised tenant names | Backtest on 6 months of real counters meets S1–S3 |
| 3 · Internal production | Bigtable replica cluster; dashboard SLO 99.9%; Data Access logs and CMEK on; owners per insight kind | CFO uses the cost outlook in a monthly close |
| 4 · Customer-facing usage page | Per-tenant "Usage & Forecast" page in the product, filtered by tenant; licence alerts to customer admins | Customer pilot with opt-in |
| 5 · Commit planning | Portfolio forecast feeds Google Cloud committed-use and reservation planning | Annual plan uses the forecast with intervals |

Production deltas from the POC:

- **Counter source.** A sidecar or an existing metrics pipeline, not the generator.
- **Scale.** 3 Bigtable nodes plus a replica; hourly detection only on critical sources (§12.2).
- **Security.** A VPC Service Controls perimeter around BigQuery, Spanner, Bigtable and Storage. A regional Gemini endpoint where residency matters. Per-user, per-tenant authorisation for the agent (for example tools filtered by the caller's account list). A locked audit-log bucket. A formal model-risk review of the forecasting method.
- **Operations.** On-call for the writer and the dispatcher.

# 19. Appendices

## 19.1 Glossary

| Term | Meaning |
|------|---------|
| ARIMA_PLUS | BigQuery ML time-series model with automatic ARIMA, seasonality, holiday and step-change handling |
| CMV | Bigtable continuous materialized view: an incrementally maintained SQL aggregation |
| COGS | Cost of goods sold: the infrastructure and operations cost of serving a tenant |
| Data Boost | Spanner's serverless compute for analytical reads that does not use instance nodes |
| EPS | Events per second |
| sMAPE | Symmetric mean absolute percentage error |
| TimesFM | Google's time-series foundation model, used by `AI.FORECAST` and `AI.DETECT_ANOMALIES` |
| WAPE | Weighted absolute percentage error: Σ\|error\| / Σ\|actual\| |
| Wilson interval | A confidence interval for a proportion that behaves well with small samples |

## 19.2 Upstream Google samples extended

| Sample / doc | Used for |
|--------------|----------|
| BigQuery `AI.FORECAST` and `AI.DETECT_ANOMALIES` tutorials | Query shapes in §10.1–10.2 |
| BigQuery ML ARIMA_PLUS multiple time-series tutorial | Baseline model and `ML.EXPLAIN_FORECAST` |
| BigQuery ML K-means tutorial | Archetypes, `ML.EVALUATE`, `ML.CENTROIDS` |
| Bigtable continuous materialized views docs and Terraform `google_bigtable_materialized_view` | CMV definitions |
| Spanner federated queries (`EXTERNAL_QUERY`) with Data Boost | `contract_snapshot` |
| Pub/Sub BigQuery subscriptions | `minute_usage` |
| ADK samples (BigQuery and Spanner toolsets) and Agent Runtime deployment guide | FinOps agent |
| App Engine + IAP Terraform examples | Dashboard access |

## 19.3 Architecture decision records

| ADR | Decision | Alternatives considered | Rationale |
|-----|----------|-------------------------|-----------|
| ADR-1 | Forecast **daily** p95 EPS, 90-day horizon | Hourly forecast, 2,160-point horizon | Respects TimesFM 3.0's 1,024-point horizon cap; matches how licences and capacity are managed; hourly signal is kept for detection |
| ADR-8 | **Freeze the K-means model** after G2; predict weekly | Weekly `CREATE OR REPLACE` | Centroids stay comparable, so drift is meaningful; retraining is a deliberate monthly step |
| ADR-2 | Land analytics through a **Pub/Sub BigQuery subscription** | BigQuery external table over Bigtable; scheduled export | No code; no scan of a 35-day hot table every hour; Bigtable stays a serving store |
| ADR-3 | **TimesFM 2.5** default, ARIMA_PLUS baseline, TimesFM 3.0 optional | ARIMA only; custom models | GA, no training; ARIMA explains; the bake-off decides with CIs |
| ADR-4 | **App Engine** for the dashboard | Cloud Run with native IAP | Both valid; App Engine chosen for zero-ops versions and traffic splitting and as a sponsor priority service |
| ADR-5 | **Federated read with Data Boost** for contracts | Datastream / change streams to BigQuery | Contracts are small and change rarely; Data Boost isolates OLTP; no pipeline to run |
| ADR-6 | **SetCell per source-minute** (idempotent) | ReadModifyWrite increments | Redelivery-safe; CMVs do the summing |
| ADR-7 | **Silence = 15-minute `last_seen` sweep on the Bigtable CMV, plus model lower bound for drops** | Model only; hourly zero-run rule in SQL; 15-minute SQL scan of `minute_usage` | Hourly rules cannot meet 2 h (a 2-hour zero run plus an hourly cycle takes up to ≈ 3 h); low-volume sources have a lower bound near zero; the CMV already holds `last_seen`, so the sweep needs no BigQuery scan |

## 19.4 Verify-before-build list

| # | Item | Why it matters | How to verify |
|---|------|----------------|---------------|
| V1 | CMV query form: `UNPACK((SELECT … FROM eps_counters(with_history => TRUE)))` with `TIMESTAMP_TRUNC(_timestamp, HOUR) AS _timestamp`, double cast, `HLL_COUNT.INIT` | CMV queries are immutable | Create both CMVs in a scratch instance with `gcloud bigtable materialized-views create` |
| V2 | CMV readability with `bigtable.reader` granted on the CMV resource (dashboard and silence sweep) | Least privilege for `pulse-console`, `pulse-batch` | Read test as each SA |
| V3 | `AI.FORECAST` / `AI.DETECT_ANOMALIES` query-argument form (subquery in parentheses), output column names, launch stage of TimesFM 2.5; 80% and 95% in separate calls | Query correctness | Dry-run and a 3-tenant run |
| V4 | `AI.DETECT_ANOMALIES` two-table form with `id_cols` over 12,000 series and runtime per hourly run | Hourly SLA | Timed run on seed 1 |
| V5 | `EXTERNAL_QUERY` connection with Data Boost (`useDataBoost` with parallelism) from a `US` dataset to `us-central1` Spanner | Contracts join | Create the connection; run `q_contract_snapshot` |
| V6 | BigQuery subscription with flat messages and `write_metadata`; Avro array → `REPEATED RECORD` mapping for the nested production option | Landing design | Publish a test batch |
| V7 | Silence sweep runtime and CMV `last_seen` freshness at 15-minute cadence | Silence SLA | Timed sweep on seed 1 with injected outages |
| V8 | App Engine user-managed service account per version; `python314` runtime | IAM table accuracy | Deploy a hello-world version |
| V9 | `agents-cli publish gemini --gemini-app-id` flags and Agent Runtime custom service account | Publishing | Publish a stub agent |
| V10 | Bigtable write throughput planning figure (≈ 10k rows/s per SSD node) with CMV maintenance load | Production sizing | Load test at 5× POC rate, then extrapolate |
| V11 | TimesFM 3.0 token pricing (from 2026-12-01) and quotas before any 3.0 experiment | Cost | Pricing page |
| V12 | Current list prices for every row in §12.4 | Cost table | Pricing calculator |

## 19.5 Figure index

| Figure | Title | Source |
|--------|-------|--------|
| 4.1 | Context & value map | `diagrams/F1_context_value_map.drawio` |
| 4.2 | Solution architecture | `diagrams/F2_solution_architecture.drawio` |
| 4.3 | End-to-end flow | `diagrams/F3_end_to_end_flow.drawio` |
| 4.4 | Key sequence: forecast → breach → alert → agent answer | `diagrams/F4_sequence_forecast_breach.drawio` |
| 4.5 | Data model | `diagrams/F5_data_model.drawio` |
| 4.6 | Deployment & security | `diagrams/F6_deployment_security.drawio` |
| 4.7 | Approach & delivery plan | `diagrams/F7_approach_delivery_plan.drawio` |
| 4.8 | Demo storyline | `diagrams/F8_demo_storyline.drawio` |
| S.1 | Shared platform reference architecture | `diagrams/S1_platform_architecture.drawio` |

Every figure is an editable A4-portrait draw.io source (`.drawio`) with `.svg` and `.png` exports in `diagrams/`.
