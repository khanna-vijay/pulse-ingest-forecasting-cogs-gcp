"""Wire the offline data plane together: minute_usage -> hourly_usage / tenant_minute_usage -> daily_eps."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from pulse.datagen import Dataset
from pulse.pipeline import (
    DailyEps,
    HourlyUsage,
    MinuteStream,
    daily_eps,
    dedup_minute_usage,
    densify_hourly,
    minute_matrix,
    tenant_minute_from_stream,
)


@dataclass
class Tables:
    minute_usage: MinuteStream  # de-duplicated
    hourly: HourlyUsage  # backfill + live, dense
    daily: DailyEps  # backfill + live tenant-minute, same p95 rule
    live_events: np.ndarray  # [catalog source, minute] for the eval window (feeds the sweep replay)


def build_tables(ds: Dataset) -> Tables:
    cfg = ds.config
    es, end = cfg.eval_start_minute, cfg.end_minute
    mu = dedup_minute_usage(ds.stream)
    hourly = ds.backfill_hourly.concat(densify_hourly(mu, ds.sources, es, end))
    live = tenant_minute_from_stream(mu, len(ds.tenants), es, end)
    daily = daily_eps(np.concatenate([ds.tenant_minute_backfill, live], axis=1), ds.tenant_ids)
    return Tables(mu, hourly, daily, minute_matrix(mu, len(mu.catalog), es, end))
