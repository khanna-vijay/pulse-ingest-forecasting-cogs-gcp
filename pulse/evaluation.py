"""Backtest, breach lead-time replay and detection replay against ground truth (design §10.5, §14.3).

This is the only module that reads ``Dataset.truth``.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from pulse.datagen import Dataset
from pulse.detect import q_detect, silence_sweep
from pulse.exposure import licence_exposure
from pulse.forecast import MIN_HISTORY, Forecaster, forecast_tenant
from pulse.model import MINUTES_PER_DAY, minute_to_dt
from pulse.pipeline import DailyEps
from pulse.runner import Tables

# ---------------------------------------------------------------- metrics


def wape(actual: np.ndarray, forecast: np.ndarray) -> float:
    """Sum |y - y_hat| / sum |y|."""
    den = float(np.abs(actual).sum())
    return float(np.abs(actual - forecast).sum()) / den if den else float("nan")


def smape(actual: np.ndarray, forecast: np.ndarray) -> float:
    den = np.abs(actual) + np.abs(forecast)
    return float(np.mean(np.where(den > 0, 2 * np.abs(actual - forecast) / np.where(den > 0, den, 1), 0.0)))


def coverage(actual: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> float:
    return float(np.mean((actual >= lower) & (actual <= upper)))


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float, float]:
    """Point estimate and Wilson score interval for k successes out of n."""
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return p, max(0.0, mid - half), min(1.0, mid + half)


def bootstrap_wape_ci(abs_err: np.ndarray, actual: np.ndarray, n: int = 1000, seed: int = 0,
                      other_abs_err: np.ndarray | None = None) -> tuple[float, float]:
    """95% CI of portfolio WAPE by resampling tenants (or of the paired difference with ``other_abs_err``)."""
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, actual.size, size=(n, actual.size))
    stat = abs_err[idx].sum(axis=1) / actual[idx].sum(axis=1)
    if other_abs_err is not None:
        stat = stat - other_abs_err[idx].sum(axis=1) / actual[idx].sum(axis=1)
    lo, hi = np.percentile(stat, [2.5, 97.5])
    return float(lo), float(hi)


# ---------------------------------------------------------------- backtest


def backtest_origins(n_days: int, n_origins: int = 6, spacing: int = 30, last_gap: int = 90) -> list[int]:
    """Origins at end-240 ... end-90 (defaults), so every horizon up to ``last_gap`` has actuals."""
    first = n_days - last_gap - spacing * (n_origins - 1)
    if first < MIN_HISTORY:
        raise ValueError("not enough history for the requested origins")
    return [first + spacing * i for i in range(n_origins)]


@dataclass
class HorizonScore:
    horizon: int
    portfolio_wape: float
    wape_ci: tuple[float, float]
    median_tenant_wape: float
    median_smape: float
    coverage_80: float
    coverage_95: float
    abs_err: np.ndarray = field(repr=False)  # per tenant, summed over origins
    actual: np.ndarray = field(repr=False)


@dataclass
class BacktestResult:
    model: str
    origins: list[int]
    horizons: dict[int, HorizonScore]
    rows: list[dict] = field(default_factory=list, repr=False)  # pulse.backtests grain (aggregated per origin)


def rolling_backtest(daily: DailyEps, forecaster: Forecaster, horizons: Sequence[int] = (30, 60, 90),
                     origins: Sequence[int] | None = None, n_bootstrap: int = 1000) -> BacktestResult:
    """Rolling-origin backtest; the h-day score uses forecast days 1..h after each origin."""
    n_t, n_d = daily.eps_p95.shape
    origins = list(origins or backtest_origins(n_d))
    hmax = max(horizons)
    acc = {h: {k: np.zeros(n_t) for k in ("err", "act", "in80", "in95", "n")} for h in horizons}
    smapes: dict[int, list[list[float]]] = {h: [[] for _ in range(n_t)] for h in horizons}
    rows = []
    for o in origins:
        for i, tid in enumerate(daily.tenant_ids):
            fc = forecast_tenant(daily.eps_p95[i, :o], tid, o, hmax, forecaster)
            for h in horizons:
                y, f = daily.eps_p95[i, o:o + h], fc.value[:h]
                a = acc[h]
                a["err"][i] += np.abs(y - f).sum()
                a["act"][i] += np.abs(y).sum()
                a["in80"][i] += ((y >= fc.lower[0.8][:h]) & (y <= fc.upper[0.8][:h])).sum()
                a["in95"][i] += ((y >= fc.lower[0.95][:h]) & (y <= fc.upper[0.95][:h])).sum()
                a["n"][i] += h
                smapes[h][i].append(smape(y, f))
                rows.append({"origin_day": o, "model": forecaster.model, "horizon": h, "tenant_id": tid,
                             "actual": float(y.sum()), "abs_err": float(np.abs(y - f).sum())})
    scores = {}
    for h in horizons:
        a = acc[h]
        scores[h] = HorizonScore(
            horizon=h, portfolio_wape=float(a["err"].sum() / a["act"].sum()),
            wape_ci=bootstrap_wape_ci(a["err"], a["act"], n_bootstrap),
            median_tenant_wape=float(np.median(a["err"] / a["act"])),
            median_smape=float(np.median([np.mean(s) for s in smapes[h]])),
            coverage_80=float(a["in80"].sum() / a["n"].sum()), coverage_95=float(a["in95"].sum() / a["n"].sum()),
            abs_err=a["err"], actual=a["act"])
    return BacktestResult(forecaster.model, origins, scores, rows)


# ---------------------------------------------------------------- breach lead time (as-of replay)


@dataclass
class BreachResult:
    lead_days: dict[str, int | None]  # breach tenant -> true crossing day minus first flagged as-of day
    false_flags: list[str]
    min_lead: int

    @property
    def caught(self) -> int:
        return sum(1 for v in self.lead_days.values() if v is not None and v >= self.min_lead)

    @property
    def total(self) -> int:
        return len(self.lead_days)


def breach_replay(ds: Dataset, daily: DailyEps, forecaster: Forecaster, *, step: int = 7, lookback: int = 120,
                  horizon: int = 90, min_lead: int = 30) -> BreachResult:
    """Replay the daily forecast + exposure as of every ``step``-th day using only data before that day."""
    end = daily.eps_p95.shape[1]

    def flagged(i: int, tid: str, as_of: int) -> bool:
        fc = forecast_tenant(daily.eps_p95[i, :as_of], tid, as_of, horizon, forecaster)
        exp = licence_exposure(fc, ds.contracts[tid])
        return exp is not None and exp.expected

    lead: dict[str, int | None] = {}
    false_flags = []
    for i, tid in enumerate(daily.tenant_ids):
        c = ds.truth.breach_day[tid]
        if c is not None and c < end:
            grid = [a for a in range(c - lookback, c + 1, step) if a >= MIN_HISTORY]
            lead[tid] = next((c - a for a in grid if flagged(i, tid, a)), None)
        elif c is None:
            grid = range(end - lookback, end + 1, step)
            if any(flagged(i, tid, a) for a in grid):
                false_flags.append(tid)
    return BreachResult(lead, false_flags, min_lead)


# ---------------------------------------------------------------- detection replay


@dataclass(frozen=True)
class Detection:
    kind: str  # spike | parse | drop | silent_source
    tenant_id: str
    source_id: str
    event_minute: int  # anomaly hour start, or sweep time
    alert_minute: int  # when the dispatcher would send it


FAMILY = {"spike": "spike", "parse": "parse", "drop": "silence", "silent_source": "silence", "silence": "silence",
          "burst": "spike"}


def detection_replay(ds: Dataset, tables: Tables, anomaly_prob_threshold: float,
                     sweep_every: int = 15) -> list[Detection]:
    """Hourly q_detect (scored at :15, dispatched at :30 of the next hour) plus the 15-minute sweep."""
    cfg = ds.config
    es, end = cfg.eval_start_minute, cfg.end_minute
    feeds = {(s.tenant_id, s.source_id): s.feeds_detections for s in ds.sources}
    out: list[Detection] = []
    for hour in range(es // 60, end // 60):
        for r in q_detect(tables.hourly, hour, cfg.detect_history_days * 24, anomaly_prob_threshold):
            if r["kind"] == "drop" and not feeds[(r["tenant_id"], r["source_id"])]:
                continue
            out.append(Detection(r["kind"], r["tenant_id"], r["source_id"], hour * 60, hour * 60 + 90))
    ev = tables.live_events
    pos = np.where(ev > 0, np.arange(ev.shape[1])[None, :], -1)
    last_off = np.maximum.accumulate(pos, axis=1)
    cat = tables.minute_usage.catalog
    for t in range(es + sweep_every, end + 1, sweep_every):
        now = minute_to_dt(t)
        rows = []
        for k, (tid, sid) in enumerate(cat):
            seen = es - 1 if last_off[k, t - es - 1] < 0 else es + int(last_off[k, t - es - 1])
            ts = minute_to_dt(seen)
            rows.append({"tenant_id": tid, "source_id": sid, "last_seen": ts,
                         "_timestamp": minute_to_dt(seen - seen % MINUTES_PER_DAY)})
        for r in silence_sweep(now, rows, ds.sources):
            out.append(Detection("silent_source", r["tenant_id"], r["source_id"], t, t))
    return out


@dataclass
class DetectionScore:
    recall: dict[str, tuple[int, int]]  # kind -> (caught within window, labelled)
    time_to_detect: dict[str, list[int]]  # kind -> minutes, matched labels only
    alerts: int
    true_alerts: int

    @property
    def precision(self) -> float:
        return self.true_alerts / self.alerts if self.alerts else float("nan")


def _incidents(dets: list[Detection], gap: int = 120) -> list[list[Detection]]:
    """Collapse consecutive detections on one source and family into one alert."""
    groups: dict[tuple[str, str], list[list[Detection]]] = {}
    for d in sorted(dets, key=lambda d: d.event_minute):
        key = (d.source_id, FAMILY[d.kind])
        runs = groups.setdefault(key, [])
        if runs and d.event_minute - runs[-1][-1].event_minute <= gap:
            runs[-1].append(d)
        else:
            runs.append([d])
    return [run for runs in groups.values() for run in runs]


def score_detection(ds: Dataset, detections: list[Detection], window: int = 120) -> DetectionScore:
    """Recall within ``window`` minutes of onset per kind; alert precision on collapsed incidents.

    Incidents on breach tenants are exempt (growth is expected there), and incidents that overlap a
    natural archetype burst are true positives but do not count toward recall."""
    labels = [e for e in ds.truth.events if e.kind != "burst"]
    recall, ttd = {}, {}
    for kind in ("spike", "parse", "silence"):
        ls = [e for e in labels if e.kind == kind]
        hits = 0
        ttd[kind] = []
        for e in ls:
            times = [d.alert_minute - e.start_minute for d in detections
                     if d.source_id == e.source_id and FAMILY[d.kind] == kind
                     and e.start_minute <= d.alert_minute <= max(e.end_minute, e.start_minute + window) + 60]
            if times:
                ttd[kind].append(min(times))
                hits += min(times) <= window
        recall[kind] = (hits, len(ls))
    src_tenant = {s.source_id: s.tenant_id for s in ds.sources}
    exempt = {t for t, c in ds.truth.breach_day.items() if c is not None}
    alerts = true_alerts = 0
    for inc in _incidents(detections):
        sid, fam = inc[0].source_id, FAMILY[inc[0].kind]
        if src_tenant[sid] in exempt:
            continue
        lo, hi = inc[0].event_minute, inc[-1].event_minute + 60
        alerts += 1
        true_alerts += any(FAMILY[e.kind] == fam and (e.source_id in (None, sid)) and e.tenant_id == src_tenant[sid]
                           and lo <= e.end_minute + 120 and hi >= e.start_minute - 60 for e in ds.truth.events)
    return DetectionScore(recall, ttd, alerts, true_alerts)
