"""Synthetic tenants, sources, contracts and counters with ground truth (design §8.1, §9.5).

Everything that a detector or forecaster may read lives on ``Dataset``; labels, archetypes and the
noise-free trajectories live on ``GroundTruth`` and must only be read by ``pulse.evaluation``.

Time layout (minutes since ``model.EPOCH``)::

    0 ........ window_start ........ eval_start ........ end
    tenant-minute backfill (whole history, used for daily p95)
               source-hour backfill  | per-minute stream (with redelivery duplicates)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

import numpy as np

from pulse.model import (
    MINUTES_PER_DAY,
    SOURCE_TYPES,
    Contract,
    LogSource,
    Tenant,
    day_to_date,
)
from pulse.pipeline import HourlyUsage, MinuteStream, hourly_from_minutes

ARCHETYPE_SHARES = {"flat": 0.40, "growth": 0.20, "bursty": 0.25, "seasonal": 0.15}
BYTES_PER_EVENT = {"firewall": 450, "idp": 900, "edr": 1200, "cloud_audit": 1500,
                   "email": 2000, "proxy": 700, "dns": 250, "saas": 1100}
P_PARSE_ERROR = 0.002
P_DROPPED = 0.0005
DAYS_PER_MONTH = 30.4375


@dataclass(frozen=True)
class GenConfig:
    seed: int = 1
    n_tenants: int = 20
    days: int = 420
    sources_min: int = 3
    sources_max: int = 6
    eval_days: int = 3
    detect_history_days: int = 14
    n_spikes: int = 6  # one third are parse-error bursts
    n_silences: int = 6  # half on critical sources
    n_breaches: int = 4
    dup_rate: float = 0.01
    future_days: int = 240

    @property
    def end_minute(self) -> int:
        return self.days * MINUTES_PER_DAY

    @property
    def eval_start_minute(self) -> int:
        return (self.days - self.eval_days) * MINUTES_PER_DAY

    @property
    def window_start_minute(self) -> int:
        return (self.days - self.eval_days - self.detect_history_days) * MINUTES_PER_DAY


@dataclass(frozen=True)
class LabelledEvent:
    kind: str  # spike | parse | silence | burst (natural archetype burst; context only, not scored)
    tenant_id: str
    source_id: str | None  # None means every source of the tenant
    start_minute: int
    end_minute: int
    factor: float = 0.0


@dataclass
class GroundTruth:
    archetype: dict[str, str]
    trajectory: dict[str, np.ndarray]  # noise-free daily p95 EPS for days + future_days
    breach_day: dict[str, int | None]  # first trajectory day above licensed EPS before renewal
    events: list[LabelledEvent]
    tenant_minute_live: np.ndarray  # what the counters really summed to in the eval window


@dataclass
class Dataset:
    config: GenConfig
    tenants: list[Tenant]
    sources: list[LogSource]
    contracts: dict[str, Contract]
    tenant_minute_backfill: np.ndarray  # [tenant, minute] events, minutes [0, eval_start)
    backfill_hourly: HourlyUsage  # dense source-hours for [window_start, eval_start)
    stream: MinuteStream  # minute_usage rows for [eval_start, end), at-least-once delivery
    truth: GroundTruth = field(repr=False)

    @property
    def tenant_ids(self) -> list[str]:
        return [t.tenant_id for t in self.tenants]

    def sources_of(self, tenant_id: str) -> list[LogSource]:
        return [s for s in self.sources if s.tenant_id == tenant_id]


@dataclass
class _TenantModel:
    archetype: str
    level: np.ndarray  # daily level incl. trend, steps and annual cycle (days + future)
    weekly: np.ndarray  # weekday/weekend factor per day
    profile: np.ndarray  # 1440-minute diurnal profile, mean 1
    steps: tuple[int, ...] = ()  # onboarding-wave step days (growth archetype)


def _weekday(day: np.ndarray) -> np.ndarray:
    return (day + 2) % 7  # EPOCH (2025-01-01) is a Wednesday


def _tenant_model(rng: np.random.Generator, archetype: str, n_days: int) -> _TenantModel:
    d = np.arange(n_days)
    months = d / DAYS_PER_MONTH
    steps: tuple[int, ...] = ()
    base = float(np.clip(rng.lognormal(np.log(3000), 0.7), 400, 25000))
    if archetype == "flat":
        level = base * (1 + rng.uniform(0.01, 0.02)) ** months
        amp, weekend = 1.2, 0.6
    elif archetype == "growth":
        level = base * (1 + rng.uniform(0.04, 0.08)) ** months
        steps = tuple(int(x) for x in rng.integers(30, n_days, size=rng.integers(1, 4)))
        for step_day in steps:
            level = level * np.where(d >= step_day, 1 + rng.uniform(0.10, 0.25), 1.0)
        amp, weekend = 0.8, 0.75
    elif archetype == "bursty":
        level = 0.4 * base * (1 + rng.uniform(0.0, 0.01)) ** months
        amp, weekend = 0.4, 0.9
    else:  # seasonal / declining
        phase = rng.uniform(0, 365)
        dates = [day_to_date(int(x)) for x in d]
        quarter_end = np.array([dt.month in (3, 6, 9, 12) and dt.day >= 25 for dt in dates])
        level = (base * (1 + rng.uniform(-0.01, 0.01)) ** months
                 * (1 + 0.2 * np.cos(2 * np.pi * (d - phase) / 365.25)) * np.where(quarter_end, 1.15, 1.0))
        amp, weekend = 0.8, 0.7
    hour = np.arange(MINUTES_PER_DAY) / 60
    profile = 1 + amp * np.exp(-0.5 * ((hour - 14) / 3.5) ** 2)
    weekly = np.where(_weekday(d) >= 5, weekend, 1.0)
    return _TenantModel(archetype, level, weekly, profile / profile.mean(), steps)


def _trajectory(m: _TenantModel) -> np.ndarray:
    """Noise-free daily p95 EPS: p95 of the noise-free per-minute rate in each day."""
    return m.level * m.weekly * float(np.quantile(m.profile, 0.95, method="higher"))


def _assign_archetypes(rng: np.random.Generator, n: int) -> list[str]:
    raw = {k: v * n for k, v in ARCHETYPE_SHARES.items()}
    counts = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - counts[k], reverse=True)[: n - sum(counts.values())]:
        counts[k] += 1
    labels = [k for k, c in counts.items() for _ in range(c)]
    rng.shuffle(labels)
    return labels


def _make_sources(rng: np.random.Generator, cfg: GenConfig, tenant_id: str, t_idx: int) -> list[LogSource]:
    n = int(rng.integers(cfg.sources_min, cfg.sources_max + 1))
    types = list(rng.permutation(SOURCE_TYPES))
    out = []
    for j in range(n):
        batch = j > 0 and rng.random() < 0.12
        out.append(LogSource(
            tenant_id=tenant_id, source_id=f"S-{t_idx + 1:04d}-{j + 1:02d}", source_type=types[j % len(types)],
            criticality=int(rng.choice([1, 2, 3, 4], p=[0.3, 0.3, 0.25, 0.15])),
            feeds_detections=bool(j == 0 or rng.random() < 0.6),
            expected_interval_min=60 if batch else 1))
    return out


def _tier(eps: int) -> str:
    return "standard" if eps < 2000 else "professional" if eps < 10000 else "enterprise"


def _make_contracts(rng, cfg: GenConfig, tenants: list[Tenant], models: dict[str, _TenantModel],
                    traj: dict[str, np.ndarray]) -> tuple[dict[str, Contract], dict[str, int | None]]:
    """Licensed EPS is set from the noise-free trajectory: n_breaches tenants cross it 30–120 days before
    renewal; every other tenant stays at least 10% below it until renewal. A breach is placed on a
    record high of a genuinely growing trajectory (>= 2%/month over the prior 60 days, no onboarding
    step in the 120 days before), so the crossing is driven by growth rather than a single jump."""
    archetypes = {tid: m.archetype for tid, m in models.items()}
    order = {"growth": 0, "flat": 1, "seasonal": 2, "bursty": 9}
    candidates = sorted((t.tenant_id for t in tenants), key=lambda tid: (order[archetypes[tid]], rng.random()))
    licensed: dict[str, int] = {}
    renewal: dict[str, int] = {}
    c_lo = max(200, cfg.days // 2)
    for tid in candidates:
        if len(licensed) >= cfg.n_breaches or archetypes[tid] == "bursty":
            break
        y = traj[tid]
        prev_max = np.maximum.accumulate(y)
        highs = [d for d in range(c_lo, cfg.days)
                 if y[d] > prev_max[d - 1] + 1
                 and np.log(y[d - 6:d + 1].mean() / y[d - 66:d - 59].mean()) >= 0.02 * 60 / DAYS_PER_MONTH
                 and not any(d - 120 <= st <= d for st in models[tid].steps)]
        if not highs:
            continue
        c = int(rng.choice(highs))
        licensed[tid] = int((prev_max[c - 1] + y[c]) / 2)
        renewal[tid] = c + int(rng.integers(30, 121))
    for t in tenants:
        tid = t.tenant_id
        if tid in licensed:
            continue
        renewal[tid] = int(rng.integers(cfg.days - 60, cfg.days + 150))
        margin = (1 + rng.uniform(0.0, 0.15)) * (1.15 if archetypes[tid] == "bursty" else 1.0)
        licensed[tid] = int(np.ceil(traj[tid][: renewal[tid] + 1].max() / 0.9 * margin))
    contracts, breach_day = {}, {}
    for i, t in enumerate(tenants):
        tid = t.tenant_id
        rdate = day_to_date(renewal[tid])
        contracts[tid] = Contract(
            tenant_id=tid, contract_id=f"C-{i + 1:04d}", licensed_eps=licensed[tid], tier=_tier(licensed[tid]),
            price_per_eps=round(float(rng.uniform(24, 60)), 2),
            start_date=rdate - timedelta(days=365), renewal_date=rdate)
        over = np.nonzero(traj[tid][: renewal[tid]] > licensed[tid])[0]
        breach_day[tid] = int(over[0]) if over.size else None
    return contracts, breach_day


def _free_slot(used: list[tuple[int, int]], start: int, end: int) -> bool:
    return all(end <= a or start >= b for a, b in used)


def generate(cfg: GenConfig | None = None) -> Dataset:
    """Build a seeded synthetic universe. Small defaults run in a few seconds."""
    cfg = cfg or GenConfig()
    rng = np.random.default_rng(cfg.seed)
    n_days_total = cfg.days + cfg.future_days
    labels = _assign_archetypes(rng, cfg.n_tenants)
    segments = {"flat": "enterprise", "growth": "growth", "bursty": "mssp", "seasonal": "retail"}
    tenants, sources, models = [], [], {}
    for i, arch in enumerate(labels):
        tid = f"T-{i + 1:04d}"
        tenants.append(Tenant(tid, f"Tenant {i + 1:04d}", str(rng.choice(["us", "eu", "apac"])), segments[arch]))
        sources.extend(_make_sources(rng, cfg, tid, i))
        models[tid] = _tenant_model(rng, arch, n_days_total)
    archetypes = {tid: m.archetype for tid, m in models.items()}
    traj = {tid: _trajectory(m) for tid, m in models.items()}
    contracts, breach_day = _make_contracts(rng, cfg, tenants, models, traj)

    # Tenant-minute series for the whole period (noise: day-level, minute-level, Poisson; bursts).
    total = cfg.end_minute
    ws, es = cfg.window_start_minute, cfg.eval_start_minute
    tenant_minute = np.zeros((len(tenants), total), dtype=np.int64)
    events: list[LabelledEvent] = []
    for ti, t in enumerate(tenants):
        m = models[t.tenant_id]
        day_noise = rng.lognormal(0, 0.03, cfg.days)
        daily = (m.level[: cfg.days] * m.weekly[: cfg.days] * day_noise)[:, None]
        rate = (daily * m.profile[None, :]).ravel() * rng.lognormal(0, 0.02, total)
        if m.archetype == "bursty":
            for day in np.nonzero(rng.random(cfg.days) < 0.35)[0]:
                start = int(day * MINUTES_PER_DAY + rng.integers(0, MINUTES_PER_DAY - 60))
                end, factor = start + int(rng.integers(30, 61)), float(rng.uniform(3, 10))
                rate[start:end] *= factor
                if end > ws:
                    events.append(LabelledEvent("burst", t.tenant_id, None, start, end, factor))
        tenant_minute[ti] = rng.poisson(rate * 60)

    # Split the detection window across sources; batch-style sources upload once per hour.
    t_pos = {t.tenant_id: i for i, t in enumerate(tenants)}
    src_tidx = np.array([t_pos[s.tenant_id] for s in sources])
    w = total - ws
    ev = np.zeros((len(sources), w), dtype=np.int64)
    for ti in range(len(tenants)):
        idx = np.nonzero(src_tidx == ti)[0]
        shares = rng.dirichlet(np.full(idx.size, 2.0))
        batch = np.array([sources[k].expected_interval_min > 15 for k in idx])
        shares = np.where(batch, np.minimum(shares, 0.02), shares)
        ev[idx] = rng.multinomial(tenant_minute[ti, ws:], shares / shares.sum()).T
        for k in idx[batch]:
            hourly = ev[k].reshape(-1, 60).sum(axis=1)
            ev[k] = 0
            ev[k, 59::60] = hourly

    # Injected spikes, parse-error bursts and silences (eval window only, non-overlapping per source).
    used: dict[int, list[tuple[int, int]]] = {k: [] for k in range(len(sources))}
    parse_factor = np.ones_like(ev, dtype=float)
    streaming = [k for k, s in enumerate(sources) if s.expected_interval_min <= 15]
    n_parse = cfg.n_spikes // 3
    for n in range(cfg.n_spikes):
        kind = "parse" if n < n_parse else "spike"
        for _ in range(100):
            k = int(rng.choice(streaming))
            dur = int(rng.integers(60, 361))
            start = int(rng.integers(es, total - dur))
            if _free_slot(used[k], start, start + dur + 120):
                break
        used[k].append((start, start + dur + 120))
        factor = float(rng.uniform(3, 12))
        if kind == "spike":
            ev[k, start - ws:start - ws + dur] = np.round(ev[k, start - ws:start - ws + dur] * factor)
        else:
            parse_factor[k, start - ws:start - ws + dur] = factor
        events.append(LabelledEvent(kind, sources[k].tenant_id, sources[k].source_id, start, start + dur, factor))
    pool = [k for k in streaming if sources[k].feeds_detections]
    critical = [k for k in pool if sources[k].criticality >= 3] or pool
    for n in range(cfg.n_silences):
        for _ in range(100):
            k = int(rng.choice(critical if n % 2 == 0 else pool))
            start = int(rng.integers(es, total - 150))
            end = min(total, start + int(rng.integers(120, 72 * 60 + 1)))
            if _free_slot(used[k], start - 120, end + 120):
                break
        used[k].append((start - 120, end + 120))
        ev[k, start - ws:end - ws] = 0
        events.append(LabelledEvent("silence", sources[k].tenant_id, sources[k].source_id, start, end))

    byte_rate = np.array([BYTES_PER_EVENT[s.source_type] for s in sources])[:, None]
    by = ev * byte_rate
    pe = rng.binomial(ev, np.minimum(P_PARSE_ERROR * parse_factor, 0.5))
    dr = rng.binomial(ev, P_DROPPED)

    # Counters as they really arrived: tenant-minute in the window is the sum over its sources.
    for ti in range(len(tenants)):
        tenant_minute[ti, ws:] = ev[src_tidx == ti].sum(axis=0)

    keys = [(s.tenant_id, s.source_id) for s in sources]
    split = es - ws
    backfill_hourly = hourly_from_minutes(
        {"events": ev[:, :split], "bytes": by[:, :split], "parse_errors": pe[:, :split], "dropped": dr[:, :split]},
        minute0=ws, source_keys=keys)
    stream = _to_stream(rng, cfg, keys, src_tidx, es, ev[:, split:], by[:, split:], pe[:, split:], dr[:, split:])
    truth = GroundTruth(archetypes, traj, breach_day, events, tenant_minute[:, es:].copy())
    return Dataset(cfg, tenants, sources, contracts, tenant_minute[:, :es].copy(), backfill_hourly, stream, truth)


def _to_stream(rng, cfg: GenConfig, keys, src_tidx, minute0, ev, by, pe, dr) -> MinuteStream:
    """Flat minute_usage rows (one per source-minute with events) plus redelivered duplicates."""
    s_idx, m_off = np.nonzero(ev)
    minute = minute0 + m_off
    publish = minute * 60.0 + 60 + rng.uniform(0, 20, minute.size)
    dup = np.nonzero(rng.random(minute.size) < cfg.dup_rate)[0]
    cols = {
        "minute": np.concatenate([minute, minute[dup]]),
        "source_idx": np.concatenate([s_idx, s_idx[dup]]),
        "events": np.concatenate([ev[s_idx, m_off], ev[s_idx[dup], m_off[dup]]]),
        "bytes": np.concatenate([by[s_idx, m_off], by[s_idx[dup], m_off[dup]]]),
        "parse_errors": np.concatenate([pe[s_idx, m_off], pe[s_idx[dup], m_off[dup]]]),
        "dropped": np.concatenate([dr[s_idx, m_off], dr[s_idx[dup], m_off[dup]]]),
        "publish_time": np.concatenate([publish, publish[dup] + rng.uniform(30, 600, dup.size)]),
    }
    order = rng.permutation(cols["minute"].size)
    cols = {k: v[order] for k, v in cols.items()}
    cols["tenant_idx"] = src_tidx[cols["source_idx"]]
    cols["message_id"] = np.arange(cols["minute"].size)
    return MinuteStream(catalog=list(keys), **cols)
