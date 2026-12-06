"""End-to-end offline run: generate -> data plane -> detect/forecast -> insights -> evaluation (design §14.2)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from pulse.agent import DeterministicFinOpsAgent, ReadModel, numbers_grounded
from pulse.archetypes import adjusted_rand_index, tenant_features, train_kmeans
from pulse.datagen import Dataset, GenConfig, generate
from pulse.detect import q_detect, silence_sweep
from pulse.dispatcher import InMemoryPublisher, anomaly_insights, dispatch
from pulse.evaluation import (
    BacktestResult,
    bootstrap_wape_ci,
    breach_replay,
    detection_replay,
    rolling_backtest,
    score_detection,
    wilson,
)
from pulse.exposure import daily_insights
from pulse.forecast import DampedTrendETS, Forecaster, SeasonalNaiveDrift, forecast_portfolio
from pulse.model import minute_to_dt
from pulse.runner import Tables, build_tables
from pulse.writer import CounterTable, batches

# Tuned on seed 1 only (design §14.3); the SQL starts from 0.95 for TimesFM.
OFFLINE_ANOMALY_THRESHOLD = 0.9999
DEFAULT_MODEL = "ets-offline"  # stands in for 'timesfm-2.5'


def forecasters() -> dict[str, Forecaster]:
    return {f.model: f for f in (DampedTrendETS(), SeasonalNaiveDrift())}


def select_model(results: dict[str, BacktestResult], horizon: int = 30, n_bootstrap: int = 1000) -> tuple[str, tuple]:
    """Bake-off rule: the lower-WAPE model wins only if the paired bootstrap CI excludes 0."""
    a, b = results[DEFAULT_MODEL].horizons[horizon], results["snaive-drift"].horizons[horizon]
    ci = bootstrap_wape_ci(a.abs_err, a.actual, n_bootstrap, other_abs_err=b.abs_err)
    if ci[0] > 0:
        return "snaive-drift", ci
    return DEFAULT_MODEL, ci


@dataclass
class LiveState:
    insights: list[dict]
    alerts: list[dict]
    publisher: InMemoryPublisher
    read_model: ReadModel


def live_run(ds: Dataset, tables: Tables, forecaster: Forecaster, threshold: float = OFFLINE_ANOMALY_THRESHOLD,
             detect_hours: int = 24) -> LiveState:
    """What the scheduled jobs would have produced at the end of the data: insights, alerts, read model."""
    cfg = ds.config
    run_day = cfg.days
    fcs = forecast_portfolio(tables.daily, run_day, 90, forecaster)
    insights = daily_insights(fcs, ds.contracts, run_day)
    end_hour = cfg.end_minute // 60
    anomalies = [r for h in range(end_hour - detect_hours, end_hour)
                 for r in q_detect(tables.hourly, h, cfg.detect_history_days * 24, threshold)]
    insights += anomaly_insights(anomalies, ds.sources)
    table = CounterTable()
    for msg in batches(tables.minute_usage, ds.sources):
        table.write(msg)
    insights += silence_sweep(minute_to_dt(cfg.end_minute), table.source_daily(), ds.sources)
    pub = InMemoryPublisher()
    alerts = dispatch(insights, pub, set())
    feats = tenant_features(tables.daily, ds.contracts, run_day)
    km = train_kmeans(feats, k=4, seed=cfg.seed)
    lab, dist = km.predict(feats)
    clusters = {tid: {"archetype": km.labels[lab[i]], "distance": round(float(dist[i]), 3)}
                for i, tid in enumerate(ds.tenant_ids)}
    rm = ReadModel(run_day, tables.daily, fcs, ds.contracts, insights, clusters)
    return LiveState(insights, alerts, pub, rm)


@dataclass
class Criterion:
    id: str
    name: str
    value: str
    target: str
    passed: bool


@dataclass
class Scorecard:
    seed: int
    model: str
    model_ci: tuple[float, float]
    criteria: list[Criterion]
    backtests: dict[str, BacktestResult] = field(repr=False)
    live: LiveState = field(repr=False)
    notes: list[str] = field(default_factory=list)


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def run_scorecard(cfg: GenConfig | None = None, threshold: float = OFFLINE_ANOMALY_THRESHOLD,
                  n_bootstrap: int = 1000) -> Scorecard:
    cfg = cfg or GenConfig()
    ds = generate(cfg)
    tables = build_tables(ds)
    fmap = forecasters()
    bts = {name: rolling_backtest(tables.daily, f, n_bootstrap=n_bootstrap) for name, f in fmap.items()}
    model, mci = select_model(bts, n_bootstrap=n_bootstrap)
    h30 = bts[model].horizons[30]
    breach = breach_replay(ds, tables.daily, fmap[model])
    det = score_detection(ds, detection_replay(ds, tables, threshold))
    live = live_run(ds, tables, fmap[model])

    crit = [
        Criterion("S1", "Portfolio WAPE, 30-day horizon", f"{_pct(h30.portfolio_wape)} "
                  f"(CI {_pct(h30.wape_ci[0])}-{_pct(h30.wape_ci[1])})", "<= 8% (CI upper <= 10%)",
                  h30.portfolio_wape <= 0.08 and h30.wape_ci[1] <= 0.10),
        Criterion("S2", "Median tenant WAPE, 30-day horizon", _pct(h30.median_tenant_wape), "<= 15%",
                  h30.median_tenant_wape <= 0.15),
        Criterion("S3", "Interval coverage 95% / 80%", f"{_pct(h30.coverage_95)} / {_pct(h30.coverage_80)}",
                  "90-98% / 72-88%", 0.90 <= h30.coverage_95 <= 0.98 and 0.72 <= h30.coverage_80 <= 0.88),
        Criterion("S4", "Breaches flagged >= 30 days ahead / false flags",
                  f"{breach.caught} of {breach.total} / {len(breach.false_flags)}", ">= 85% / <= 3",
                  breach.total > 0 and breach.caught / breach.total >= 0.85 and len(breach.false_flags) <= 3),
    ]
    sk, sn = det.recall["spike"]
    lk, ln = det.recall["silence"]
    ttd = {k: (int(np.median(v)), int(np.percentile(v, 90))) if v else (0, 0) for k, v in det.time_to_detect.items()}
    crit.append(Criterion(
        "S5", "Spike / silence recall within 2 h",
        f"{sk}/{sn} (CI {wilson(sk, sn)[1]:.2f}-{wilson(sk, sn)[2]:.2f}) / {lk}/{ln} "
        f"(CI {wilson(lk, ln)[1]:.2f}-{wilson(lk, ln)[2]:.2f}); TTD p50/p90 min: spike {ttd['spike']}, "
        f"silence {ttd['silence']}", ">= 0.90 / >= 0.85",
        sn > 0 and ln > 0 and sk / sn >= 0.90 and lk / ln >= 0.85))
    crit.append(Criterion("S6", "Alert precision", f"{det.true_alerts}/{det.alerts} = {det.precision:.2f}",
                          ">= 0.80", det.precision >= 0.80))
    labels = [live.read_model.clusters[t]["archetype"] for t in ds.tenant_ids]
    ari = adjusted_rand_index([ds.truth.archetype[t] for t in ds.tenant_ids], labels)
    crit.append(Criterion("A1", "Archetype agreement (ARI)", f"{ari:.2f}", ">= 0.6", ari >= 0.6))
    agent = DeterministicFinOpsAgent(live.read_model)
    golden = [(q, t) for t in ds.tenant_ids[:5] for q in ("Why is this tenant breaching?", "Which sources are silent?",
                                                          "What is the cost forecast?")]
    grounded = sum(numbers_grounded(agent.answer(q, t)) for q, t in golden)
    crit.append(Criterion("S8", "Agent numeric exact match", f"{grounded}/{len(golden)}", "100%",
                          grounded == len(golden)))
    other = next(m for m in bts if m != model)
    notes = [f"{other}: 30-day WAPE {_pct(bts[other].horizons[30].portfolio_wape)}, "
             f"95% coverage {_pct(bts[other].horizons[30].coverage_95)}",
             f"breach lead days ({model}): {breach.lead_days}",
             "Synthetic data, offline stand-in models; not a measurement of TimesFM or ARIMA_PLUS."]
    return Scorecard(cfg.seed, model, mci, crit, bts, live, notes)


def render(sc: Scorecard) -> str:
    w = max(len(c.name) for c in sc.criteria)
    lines = [f"Pulse offline scorecard - seed {sc.seed}, dashboard model {sc.model} "
             f"(paired WAPE diff CI {sc.model_ci[0]:+.3f}..{sc.model_ci[1]:+.3f})", ""]
    for c in sc.criteria:
        lines.append(f"{c.id:<3} {c.name:<{w}}  {'PASS' if c.passed else 'FAIL'}  {c.value}  [target {c.target}]")
    lines += ["", *[f"- {n}" for n in sc.notes]]
    return "\n".join(lines)
