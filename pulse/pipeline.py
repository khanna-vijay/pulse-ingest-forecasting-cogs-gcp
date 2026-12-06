"""Offline mirror of the BigQuery data plane (design §8.2, §9.3).

* ``dedup_minute_usage``   - QUALIFY ROW_NUMBER() ... ORDER BY publish_time DESC = 1 (at-least-once landing)
* ``densify_hourly``       - q_hourly_usage: inventory x hour cross join, zero-filled
* ``tenant_minute_from_stream`` + ``daily_eps`` - the daily p95 target, computed the same way for
  backfill and live minutes so the series has no seam.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from pulse.model import MINUTES_PER_DAY, LogSource

COUNTERS = ("events", "bytes", "parse_errors", "dropped")


def p95(x: np.ndarray, axis: int = -1) -> np.ndarray:
    """APPROX_QUANTILES(x, 100)[OFFSET(95)] stand-in: smallest observed value with CDF >= 0.95."""
    return np.quantile(x, 0.95, axis=axis, method="inverted_cdf")


@dataclass
class MinuteStream:
    """Column arrays shaped like pulse.minute_usage (flat BigQuery-subscription rows)."""

    catalog: list[tuple[str, str]]  # (tenant_id, source_id) referenced by source_idx
    minute: np.ndarray
    source_idx: np.ndarray
    tenant_idx: np.ndarray
    events: np.ndarray
    bytes: np.ndarray
    parse_errors: np.ndarray
    dropped: np.ndarray
    message_id: np.ndarray
    publish_time: np.ndarray  # seconds since EPOCH

    _COLS = ("minute", "source_idx", "tenant_idx", *COUNTERS, "message_id", "publish_time")

    def __len__(self) -> int:
        return int(self.minute.size)

    def take(self, idx: np.ndarray) -> MinuteStream:
        return MinuteStream(self.catalog, **{c: getattr(self, c)[idx] for c in self._COLS})


@dataclass
class HourlyUsage:
    """Dense source-hour matrix: one row per inventory source, one column per hour."""

    source_keys: list[tuple[str, str]]
    hour0: int  # absolute hour index (minutes since EPOCH // 60)
    events: np.ndarray
    bytes: np.ndarray
    parse_errors: np.ndarray
    dropped: np.ndarray
    eps_avg: np.ndarray
    eps_p95: np.ndarray
    _index: dict[tuple[str, str], int] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._index = {k: i for i, k in enumerate(self.source_keys)}

    @property
    def n_hours(self) -> int:
        return int(self.events.shape[1])

    @property
    def hours(self) -> np.ndarray:
        return np.arange(self.hour0, self.hour0 + self.n_hours)

    def row(self, tenant_id: str, source_id: str) -> int:
        return self._index[(tenant_id, source_id)]

    def concat(self, other: HourlyUsage) -> HourlyUsage:
        if other.source_keys != self.source_keys or other.hour0 != self.hour0 + self.n_hours:
            raise ValueError("hourly blocks must share the inventory and be contiguous")
        cols = ("events", "bytes", "parse_errors", "dropped", "eps_avg", "eps_p95")
        return HourlyUsage(self.source_keys, self.hour0,
                           **{c: np.concatenate([getattr(self, c), getattr(other, c)], axis=1) for c in cols})


def hourly_from_minutes(minutes: dict[str, np.ndarray], minute0: int,
                        source_keys: Sequence[tuple[str, str]]) -> HourlyUsage:
    """Roll dense [source, minute] counters up to hours; minute0 and the width must be hour-aligned."""
    if minute0 % 60 or minutes["events"].shape[1] % 60:
        raise ValueError("minute block must be hour-aligned")
    s, m = minutes["events"].shape
    hourly = {c: minutes[c].reshape(s, m // 60, 60).sum(axis=2) for c in COUNTERS}
    eps = minutes["events"].reshape(s, m // 60, 60) / 60.0
    return HourlyUsage(list(source_keys), minute0 // 60, **hourly,
                       eps_avg=eps.mean(axis=2), eps_p95=p95(eps, axis=2))


def dedup_minute_usage(stream: MinuteStream) -> MinuteStream:
    """Keep one row per (tenant_id, source_id, minute), the latest publish_time wins."""
    order = np.lexsort((-stream.publish_time, stream.minute, stream.source_idx))
    s, m = stream.source_idx[order], stream.minute[order]
    first = np.ones(order.size, dtype=bool)
    first[1:] = (s[1:] != s[:-1]) | (m[1:] != m[:-1])
    return stream.take(order[first])


def densify_hourly(stream: MinuteStream, inventory: Sequence[LogSource], minute0: int, minute1: int) -> HourlyUsage:
    """q_hourly_usage: every inventory source gets a row for every hour, 0 when nothing arrived.

    Rows for sources that are not in the inventory are dropped (inventory LEFT JOIN usage)."""
    keys = [(s.tenant_id, s.source_id) for s in inventory]
    pos = {k: i for i, k in enumerate(keys)}
    cat_to_row = np.array([pos.get(k, -1) for k in stream.catalog])
    rows = cat_to_row[stream.source_idx]
    keep = (rows >= 0) & (stream.minute >= minute0) & (stream.minute < minute1)
    mats = {}
    for c in COUNTERS:
        mat = np.zeros((len(keys), minute1 - minute0), dtype=np.int64)
        np.add.at(mat, (rows[keep], stream.minute[keep] - minute0), getattr(stream, c)[keep])
        mats[c] = mat
    return hourly_from_minutes(mats, minute0, keys)


def minute_matrix(stream: MinuteStream, n_sources: int, minute0: int, minute1: int) -> np.ndarray:
    """Dense [catalog source, minute] events from a de-duplicated stream."""
    keep = (stream.minute >= minute0) & (stream.minute < minute1)
    mat = np.zeros((n_sources, minute1 - minute0), dtype=np.int64)
    np.add.at(mat, (stream.source_idx[keep], stream.minute[keep] - minute0), stream.events[keep])
    return mat


def tenant_minute_from_stream(stream: MinuteStream, n_tenants: int, minute0: int, minute1: int) -> np.ndarray:
    """tenant_minute_usage (live part) from de-duplicated minute_usage rows."""
    keep = (stream.minute >= minute0) & (stream.minute < minute1)
    mat = np.zeros((n_tenants, minute1 - minute0), dtype=np.int64)
    np.add.at(mat, (stream.tenant_idx[keep], stream.minute[keep] - minute0), stream.events[keep])
    return mat


@dataclass
class DailyEps:
    """pulse.daily_eps view: tenant-day eps_p95 and eps_avg (day index from EPOCH)."""

    tenant_ids: list[str]
    eps_p95: np.ndarray  # [tenant, day]
    eps_avg: np.ndarray
    day0: int = 0
    eps_max: np.ndarray | None = None

    def series(self, tenant_id: str) -> np.ndarray:
        return self.eps_p95[self.tenant_ids.index(tenant_id)]


def daily_eps(tenant_minute: np.ndarray, tenant_ids: list[str], day0: int = 0) -> DailyEps:
    """p95 of the 1,440 per-minute tenant EPS values in each UTC day."""
    t, m = tenant_minute.shape
    if m % MINUTES_PER_DAY:
        raise ValueError("tenant-minute series must cover whole days")
    eps = tenant_minute.reshape(t, m // MINUTES_PER_DAY, MINUTES_PER_DAY) / 60.0
    return DailyEps(list(tenant_ids), p95(eps, axis=2), eps.mean(axis=2), day0, eps.max(axis=2))
