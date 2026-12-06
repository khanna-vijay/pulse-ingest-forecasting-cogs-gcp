# Pulse: Forecast-Driven Ingest & COGS Intelligence on Google Cloud

![License](https://img.shields.io/badge/license-Apache%202.0-blue) ![Status](https://img.shields.io/badge/status-design%20v1.1%20%2B%20reference%20code-6f42c1) ![Cloud](https://img.shields.io/badge/Google%20Cloud-reference%20architecture-4285F4) ![Data](https://img.shields.io/badge/data-100%25%20synthetic-2ea44f)

> One forecast instead of three spreadsheets: finance gets COGS with error bars, engineering gets capacity headroom, customer success gets renewals at risk and silent log sources.

<p align="center"><img src="docs/diagrams/F2_solution_architecture.png" width="640" alt="Pulse solution architecture"></p>

## Why this exists

For a cloud SIEM, ingest volume (events per second, EPS) is both the revenue meter and the largest cost driver. Yet finance waits days for billing exports and rebuilds per-tenant cost of goods sold (COGS) by hand. Engineering plans capacity from spreadsheet growth curves without prediction intervals. Customer success learns about licence overages at renewal, and about a log source that went silent only when a detection fails to fire. Pulse counts, forecasts, detects and explains ingest per tenant with managed Google Cloud primitives.

## What the design does

- **Live counters without pipeline code**: Bigtable counters and **continuous materialized views (GA)** keep per-minute, hourly and daily roll-ups per tenant and source. A **Pub/Sub BigQuery subscription** feeds the analytics lake.
- **Forecasts with error bars**: **BigQuery `AI.FORECAST` (TimesFM)** produces a 90-day forecast of daily p95 EPS per tenant with 80% and 95% intervals, compared with an ARIMA_PLUS baseline and backtested on rolling-origin held-out windows.
- **Licence exposure before renewal**: contracts in **Spanner** combined with the forecast give the first day the forecast crosses the entitlement, the gap in EPS and the value at risk.
- **Silent and spiking sources**: **`AI.DETECT_ANOMALIES`** flags spikes and parse-error bursts hourly. A 15-minute `last_seen` sweep flags complete silences about an hour after the last event.
- **Tenant archetypes**: **BigQuery ML K-means** (k chosen by sweep, frozen after the design gate) groups tenants into behavioural archetypes for pricing, capacity and success playbooks.
- **Answers for people**: an App Engine dashboard behind IAP, plus an ADK FinOps agent on Agent Runtime published to **Gemini Enterprise**, where every number comes from one table.

## Targets the POC is designed to prove

- Portfolio WAPE ≤ 8% and median tenant WAPE ≤ 15% at a 30-day horizon; 95% intervals cover 90–98% of actuals
- Spike recall ≥ 0.90 and silence recall ≥ 0.85 within 2 hours of onset, alert precision ≥ 0.80
- ≥ 13 of 15 injected licence breaches flagged ≥ 30 days ahead, with ≤ 3 false breach flags
- Dashboard p95 < 2 s, live-tile freshness < 5 minutes, FinOps-agent judge score ≥ 4/5
- All measured on synthetic data with confidence intervals (hypotheses, not claims)

## Google Cloud services

| Service | Role in Pulse |
|---------|-------------|
| Pub/Sub (+ BigQuery subscription) | Usage-event bus; direct delivery into BigQuery |
| Bigtable + continuous materialized views | Live per-minute counters, hourly/daily roll-ups, `last_seen` per source |
| BigQuery (`AI.FORECAST` TimesFM, ARIMA_PLUS, `AI.DETECT_ANOMALIES`, K-means) | Forecasts, backtests, anomaly detection, tenant archetypes |
| Spanner | Contracts, entitlements, licence-breach records |
| Cloud Run jobs + Cloud Scheduler | Silence sweep, synthetic usage generator, alert dispatch |
| Agent Runtime + ADK, Gemini | FinOps agent with tool-grounded answers |
| App Engine Standard + IAP | Executive dashboard |
| Gemini Enterprise | Conversational access for account teams |

## Key design decisions

1. **Store counters, not payloads**: Pulse's own cost scales with the number of tenant-source series, not with EPS.
2. **Daily forecasts at a 90-day horizon**, within the context limits of every TimesFM version.
3. **Silence is detected from `last_seen`, not from missing rows**, because a silent source produces no data to analyse.
4. **Freeze the archetype model after the design gate**, so drift comparisons stay meaningful.
5. **Numbers come from SQL; the agent only explains them.**

## Quick start (offline, no Google Cloud project needed)

```bash
uv sync                     # or: pip install -e '.[dev]'
make test                   # unit tests, no cloud access
make demo                   # synthetic end-to-end run with deterministic fakes
```

See [`docs/code.md`](docs/code.md) for the module layout and how each module maps to the design.

## Documents

| Document | Format |
|----------|--------|
| **Solution design** (19 sections: context, architecture, components, data model, security, cost, evaluation, risks, plan, demo) | [Markdown](docs/solution-design.md) · [Word (DOCX)](docs/Pulse_Solution_Design.docx) · [PDF](docs/Pulse_Solution_Design.pdf) |
| Verification log: every API fact and syntax check, with official sources | [Markdown](docs/verification-log.md) |
| Shared platform figure (all sibling designs share one platform) | [PNG](docs/diagrams/S1_platform_architecture.png) · [draw.io](docs/diagrams/S1_platform_architecture.drawio) |

## Figures (A4 portrait, editable)

<table><tr><td width="50%" align="center"><img src="docs/diagrams/F3_end_to_end_flow.png" width="100%" alt="End-to-end flow"><br><sub>Figure 4.3 · End-to-end flow</sub></td> <td width="50%" align="center"><img src="docs/diagrams/F4_sequence_forecast_breach.png" width="100%" alt="Sequence: forecast → breach → alert → agent answer"><br><sub>Figure 4.4 · Sequence: forecast → breach → alert → agent answer</sub></td></tr></table>

| # | Figure | Source |
|---|--------|--------|
| Figure 4.1 | [Context & value map](docs/diagrams/F1_context_value_map.png) | [`.drawio`](docs/diagrams/F1_context_value_map.drawio) · [`.svg`](docs/diagrams/F1_context_value_map.svg) |
| Figure 4.2 | [Solution architecture](docs/diagrams/F2_solution_architecture.png) | [`.drawio`](docs/diagrams/F2_solution_architecture.drawio) · [`.svg`](docs/diagrams/F2_solution_architecture.svg) |
| Figure 4.3 | [End-to-end flow](docs/diagrams/F3_end_to_end_flow.png) | [`.drawio`](docs/diagrams/F3_end_to_end_flow.drawio) · [`.svg`](docs/diagrams/F3_end_to_end_flow.svg) |
| Figure 4.4 | [Sequence: forecast → breach → alert → agent answer](docs/diagrams/F4_sequence_forecast_breach.png) | [`.drawio`](docs/diagrams/F4_sequence_forecast_breach.drawio) · [`.svg`](docs/diagrams/F4_sequence_forecast_breach.svg) |
| Figure 4.5 | [Data model](docs/diagrams/F5_data_model.png) | [`.drawio`](docs/diagrams/F5_data_model.drawio) · [`.svg`](docs/diagrams/F5_data_model.svg) |
| Figure 4.6 | [Deployment & security](docs/diagrams/F6_deployment_security.png) | [`.drawio`](docs/diagrams/F6_deployment_security.drawio) · [`.svg`](docs/diagrams/F6_deployment_security.svg) |
| Figure 4.7 | [Approach & delivery plan](docs/diagrams/F7_approach_delivery_plan.png) | [`.drawio`](docs/diagrams/F7_approach_delivery_plan.drawio) · [`.svg`](docs/diagrams/F7_approach_delivery_plan.svg) |
| Figure 4.8 | [Demo storyline](docs/diagrams/F8_demo_storyline.png) | [`.drawio`](docs/diagrams/F8_demo_storyline.drawio) · [`.svg`](docs/diagrams/F8_demo_storyline.svg) |

## Repository layout

```
pulse-ingest-forecasting-cogs-gcp/
├── README.md
├── docs/
│   ├── solution-design.md          # master design (Markdown)
│   ├── Pulse_Solution_Design.docx
│   ├── Pulse_Solution_Design.pdf
│   ├── verification-log.md
│   ├── code.md                     # code guide: modules ↔ design sections
│   └── diagrams/                   # F1–F8 + S1 as .drawio / .svg / .png
├── pulse/
├── spanner/
├── sql/
├── tests/
├── Makefile  pyproject.toml  .env.example
├── CHANGELOG.md  CITATION.cff  CONTRIBUTING.md  SECURITY.md  CODE_OF_CONDUCT.md
└── LICENSE
```

## Status

**Design complete (v1.1), independently reviewed, plus an offline-tested reference implementation.** The code covers the deterministic core of the design: synthetic data generation, the scoring and gating logic, evaluation metrics, and the schema and query files for Google Cloud. Model calls sit behind interfaces with deterministic fakes, so the test suite runs without a Google Cloud project. The cloud adapters and deployment are **not yet exercised against a live project**; treat them as a starting point and validate them before relying on them.

## Sibling designs

- **[Waypoint](https://github.com/khanna-vijay/waypoint-siem-migration-copilot-gcp)**: proof-carrying SIEM migration copilot
- **[Constellation](https://github.com/khanna-vijay/constellation-ueba-behavior-graph-gcp)**: real-time behavior graph for UEBA
- **[Overwatch](https://github.com/khanna-vijay/overwatch-agent-behavior-analytics-gcp)**: behavior analytics and containment for AI agents
- **[Polyglot SOC](https://github.com/khanna-vijay/polyglot-soc-multilingual-security-gcp)**: multilingual security operations with a glossary-safe translation router
- **[Foundry](https://github.com/khanna-vijay/foundry-agentic-detection-factory-gcp)**: agentic parser and detection factory with verifiable lineage
- **[Compass](https://github.com/khanna-vijay/compass-customer-success-intelligence-gcp)**: customer-success intelligence with explainable renewal risk

All seven designs share one platform (Figure S.1): Spanner Enterprise, Bigtable, BigQuery, Cloud Storage, Agent Runtime and Gemini Enterprise.

## Verify before you build

This is a **design**, written against Google Cloud documentation as of 2026-12-05. Several capabilities it relies on are new or in **Preview** (they are labelled in the design). Before implementing, re-check each item in the design's *verify before build* appendix and in [`docs/verification-log.md`](docs/verification-log.md), which records every API fact and syntax check with its official source.

## Editing the figures

Every figure is an **A4-portrait draw.io file** (`docs/diagrams/*.drawio`). Open it in [app.diagrams.net](https://app.diagrams.net) or draw.io Desktop, edit it, then re-export SVG and PNG:

```bash
drawio -x -f svg -o docs/diagrams/F2_solution_architecture.svg docs/diagrams/F2_solution_architecture.drawio
drawio -x -f png -s 2 -o docs/diagrams/F2_solution_architecture.png docs/diagrams/F2_solution_architecture.drawio
```

Colour encodes layer: blue = ingest, green = data, yellow = AI/ML, purple = agents, red = experience, grey = security.

## Disclaimer

- This is a personal reference architecture by a Google Cloud Customer Engineer. It is **not an official Google product**, and it is not supported by Google.
- It describes no specific customer and implies no endorsement by, or affiliation with, any third party. All organisations, people, logs and metrics are **synthetic**. KPIs are design targets until they are measured.
- Prices and quotas change; cost figures are planning estimates only.

## Author

**Vijay Khanna**, Customer Engineer & lead architect, Google Cloud.
Questions and corrections are welcome via [issues](../../issues).

## License

[Apache License 2.0](LICENSE). Diagrams and documents are under the same license.
