# Pulse: offline reference kit

Forecast-driven ingest and COGS intelligence for a multi-tenant cloud SIEM on Google Cloud.
This folder is the runnable companion to the solution design
(`docs/solution-design.md`). It mirrors the data-plane
logic, detection rules, forecasting interface, exposure maths and evaluation protocol in plain Python
and numpy, so the whole method can be read, tested and scored on a laptop. The `sql/` and `spanner/`
folders hold the BigQuery, Bigtable and Spanner statements the managed version runs.

All data is synthetic. No Google Cloud API is called by the tests, the CLI or `make demo`.

## Quick start

```bash
cd pulse-ingest-forecasting-cogs-gcp
uv run pytest -q                 # or: pip install -e '.[dev]' && pytest -q
uv run ruff check .
uv run pulse scorecard           # seeded run: generate -> sweep/detect -> forecast -> backtest -> scorecard
make demo                        # generate, silence sweep + alerts, an agent answer, scorecard
```

Other commands (all take `--seed`, `--tenants`, `--days`, `--model {ets-offline,snaive-drift}`):

```bash
uv run pulse generate --out /tmp/pulse     # CSV extracts; ground truth goes to /tmp/pulse/pulse_eval/
uv run pulse detect --hours 24             # q_detect over the last 24 hours
uv run pulse sweep                         # live insights, silence sweep, dispatched alert cards
uv run pulse forecast --tenant T-0002      # pulse.forecasts rows for one tenant
uv run pulse backtest                      # rolling-origin WAPE, sMAPE, interval coverage, both models
uv run pulse breaches                      # as-of replay: breach lead time and false flags
uv run pulse ask "Which renewals are breach risks?"
```

A default run (20 tenants, about 80 sources, 420 days) takes a few seconds.

## Layout

```text
pulse-ingest-forecasting-cogs-gcp/
  pulse/
    model.py        record types (Tenant, LogSource, Contract), time helpers, severity rules
    datagen.py      synthetic universe, archetypes, injected events, contracts, ground truth
    pipeline.py     minute_usage dedup, dense hourly_usage, tenant-minute and daily p95 target
    runner.py       wires the data plane: minute_usage -> hourly_usage / daily_eps
    writer.py       counter writer, Bigtable row keys, eps_counters + CMVs (in memory)
    detect.py       AI.DETECT_ANOMALIES stand-in, q_detect mirror, 15-minute silence sweep
    forecast.py     AI.FORECAST-shaped output, Forecaster protocol, ETS and seasonal-naive stand-ins
    exposure.py     licence breach (expected / possible), gap, value at risk, cost outlook
    archetypes.py   tenant features, frozen K-means, drift flags, adjusted Rand index
    dispatcher.py   severity_rank selection, dedup keys, publisher interface, notifier card
    agent.py        FinOps agent tools, deterministic agent, optional google-genai agent
    evaluation.py   WAPE/sMAPE/coverage, bootstrap and Wilson CIs, backtest, breach and detection replay
    scorecard.py    end-to-end run and exit-criteria table (S1-S8)
    cli.py          `pulse` command
  sql/              BigQuery scheduled queries, table DDL, Bigtable CMV definitions
  spanner/ddl.sql   Tenants, Contracts, LogSources, finops_reader role with column-level grants
  tests/            pytest suite (runs offline in seconds)
```

## Module to design map

| Module | Design section | What is mirrored |
|--------|----------------|------------------|
| `datagen.py` | §8.1, §9.5 | Archetypes (flat/steady, growth, bursty, seasonal), sources per tenant, minute counters, spikes, parse-error bursts, silences, licence breaches set from noise-free trajectories, at-least-once delivery |
| `pipeline.py`, `sql/q_hourly_usage.sql`, `sql/daily_eps_view.sql` | §8.2, §9.3 | `QUALIFY ROW_NUMBER() ... ORDER BY publish_time DESC = 1`; inventory x hour zero-fill; daily p95 from tenant-minute EPS, same rule for backfill and live |
| `writer.py`, `sql/bigtable/*.sql` | §8.3, §8.4, §9.2 | `tenant_id#source_type#source_id#yyyyMMddHHmm`, idempotent SetCell, `tenant_hourly` and `source_daily.last_seen` |
| `detect.py`, `sql/q_detect.sql` | §10.2, ADR-7 | Two-table detection with the real output columns (`time_series_timestamp`, `time_series_data`, `is_anomaly`, `lower_bound`, `upper_bound`, `anomaly_probability`); spike/drop/parse kinds; 60-minute `last_seen` sweep for `feeds_detections` sources with `expected_interval_min <= 15` |
| `forecast.py`, `sql/q_forecast.sql` | §10.1 | Daily p95 target, 90-day horizon, 80% and 95% intervals, `context_window`, spike cleaning (as `clean_spikes_and_dips`) |
| `exposure.py`, insights part of `sql/q_forecast.sql` | §9.6, §10.4 | First forecast day before renewal above licence; gap EPS; value at risk = gap x price x months(breach to renewal) / 12; severity ranks |
| `evaluation.py`, `sql/q_backtest.sql`, `sql/backtest_summary.sql` | §10.5, §14.3 | Six origins at end-240 ... end-90, horizons 30/60/90, portfolio and median-tenant WAPE, coverage, paired bootstrap, as-of breach replay every 7 days, detection replay with 2-hour window |
| `archetypes.py`, `sql/q_kmeans.sql` | §10.3, ADR-8 | Features, KMEANS++ on standardised features, predict-only drift rule, ARI |
| `dispatcher.py` | §8.7 | `severity_rank <= 3`, dedup key `tenant_id|kind|breach_date` or `tenant_id|kind|source_id|day` |
| `agent.py` | §8.9, §11.4 | Typed read-only tools returning `{status, data}`, no `price_per_eps`, numbers only from tool outputs, exact-match check |
| `scorecard.py` | §14.2 | S1-S6, S8 and archetype ARI with pass/fail |
| `spanner/ddl.sql` | §8.5, §9.4 | Schema, interleaving, `finops_reader` column grants, 7-day version retention |

## Offline vs needs Google Cloud

| Runs offline here | Needs Google Cloud (not exercised by this kit) |
|-------------------|------------------------------------------------|
| Generator, dedup, densify, daily p95 target | Pub/Sub topics and the BigQuery subscription |
| Counter writer logic and CMV aggregation (in memory) | Bigtable `eps_counters` and the CMVs |
| Silence sweep, spike/drop/parse rules | `AI.DETECT_ANOMALIES` (TimesFM) |
| ETS and seasonal-naive forecasters | `AI.FORECAST` (TimesFM 2.5) and ARIMA_PLUS |
| Exposure, severity, dispatcher, notifier card | Cloud Run jobs, Cloud Scheduler, Secret Manager |
| K-means, ARI, drift | BigQuery ML K-means |
| Deterministic FinOps agent and tools | ADK agent on Agent Runtime, Gemini Enterprise |
| Backtest, bootstrap, breach and detection replay | Scheduled queries over `pulse` and `pulse_eval` |

The SQL files use `${PROJECT_ID}` placeholders and `@run_time` (supplied by BigQuery scheduled queries).
Dry-run them with `bq query --dry_run` once the dataset exists; nothing here creates resources.

### Optional Gemini phrasing

`agent.GenAIFinOpsAgent` phrases the same tool outputs with `google-genai`. It is only constructed when
`PULSE_GENAI_ENABLED=1` and `GOOGLE_CLOUD_PROJECT` (or `PROJECT_ID`) are set, needs
`pip install -e '.[genai]'`, and is never used by the tests. See `.env.example`.

## Notes on the stand-ins

- **Forecasters.** `ets-offline` (damped-trend Holt-Winters on log EPS, weekly season) takes the TimesFM
  slot and is the default dashboard model; `snaive-drift` takes the ARIMA_PLUS slot. The bake-off rule
  is the design's: the other model wins only if the paired bootstrap CI of the WAPE difference excludes
  zero. On this generator the damped trend is more accurate, while the undamped drift tends to flag
  breaches earlier; the scorecard prints both.
- **Anomaly threshold.** The SQL starts from `anomaly_prob_threshold => 0.95` for TimesFM. The offline
  detector's probabilities are calibrated differently, so it uses 0.9999, chosen on seed 1 only
  (`scorecard.OFFLINE_ANOMALY_THRESHOLD`). Its band has a 5% relative floor because day-level swings move
  every hour of a day together.
- **Parse bursts.** A parse-error anomaly in the same source-hour as an events spike is treated as volume,
  not a parser problem (also applied in the `q_detect.sql` insights merge).
- **Ground truth.** Labels, archetypes and true trajectories live on `Dataset.truth` and are read only by
  `evaluation.py`; `pulse generate --out` writes them to a separate `pulse_eval/` folder.
- **Scale.** Defaults are small (20 tenants, 420 days, 3 evaluation days). Memory grows with
  tenants x minutes, so the design's 300 tenants x 18 months is a job for the BigQuery version, not this kit.
- Scorecard results describe the synthetic generator and the stand-in models. They are not a measurement
  of TimesFM, ARIMA_PLUS or any real tenant.
