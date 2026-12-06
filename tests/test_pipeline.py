import numpy as np
import pytest

from pulse.model import LogSource
from pulse.pipeline import (
    MinuteStream,
    daily_eps,
    dedup_minute_usage,
    densify_hourly,
    hourly_from_minutes,
    tenant_minute_from_stream,
)


def _stream(rows, catalog):
    cols = {k: np.array([r[i] for r in rows]) for i, k in
            enumerate(("minute", "source_idx", "events", "publish_time"))}
    n = len(rows)
    z = np.zeros(n, dtype=np.int64)
    return MinuteStream(catalog=catalog, tenant_idx=z, bytes=cols["events"] * 10, parse_errors=z, dropped=z,
                        message_id=np.arange(n), **cols)


def test_dedup_keeps_latest_publish_time():
    cat = [("T-1", "S-1"), ("T-1", "S-2")]
    s = _stream([(0, 0, 5, 10.0), (0, 0, 7, 20.0), (0, 1, 3, 11.0), (1, 0, 4, 12.0)], cat)
    d = dedup_minute_usage(s)
    assert len(d) == 3
    got = {(int(m), int(i)): int(e) for m, i, e in zip(d.minute, d.source_idx, d.events, strict=True)}
    assert got == {(0, 0): 7, (0, 1): 3, (1, 0): 4}


def test_dedup_removes_generator_redeliveries(ds):
    d = dedup_minute_usage(ds.stream)
    assert len(d) < len(ds.stream)
    keys = d.source_idx.astype(np.int64) * 10**9 + d.minute
    assert np.unique(keys).size == len(d)


def test_densify_zero_fills_inventory_and_drops_unknown_sources():
    inv = [LogSource("T-1", "S-1", "dns", 2, True, 1), LogSource("T-1", "S-9", "edr", 4, True, 1)]
    s = _stream([(0, 0, 60, 1.0), (61, 0, 120, 2.0), (5, 1, 999, 3.0)], [("T-1", "S-1"), ("T-1", "S-unknown")])
    h = densify_hourly(s, inv, 0, 180)
    assert h.events.shape == (2, 3)
    assert h.events[h.row("T-1", "S-1")].tolist() == [60, 120, 0]
    assert h.events[h.row("T-1", "S-9")].tolist() == [0, 0, 0]  # silent source still has rows
    assert h.events.sum() == 180


def test_hourly_p95_uses_all_sixty_minutes():
    ev = np.zeros((1, 60), dtype=np.int64)
    ev[0, :3] = 600  # 3 busy minutes out of 60 (5%) leave p95 at zero; a fourth lifts it
    cols = ("events", "bytes", "parse_errors", "dropped")
    h = hourly_from_minutes({c: ev for c in cols}, 0, [("T", "S")])
    assert h.eps_p95[0, 0] == 0 and h.eps_avg[0, 0] == pytest.approx(1800 / 3600)
    ev[0, 3] = 600
    assert hourly_from_minutes({c: ev for c in cols}, 0, [("T", "S")]).eps_p95[0, 0] == 10
    with pytest.raises(ValueError):
        hourly_from_minutes({c: ev[:, :30] for c in ("events", "bytes", "parse_errors", "dropped")}, 0, [("T", "S")])


def test_live_tenant_minutes_match_backfill_rule(ds):
    cfg = ds.config
    live = tenant_minute_from_stream(dedup_minute_usage(ds.stream), len(ds.tenants),
                                     cfg.eval_start_minute, cfg.end_minute)
    assert np.array_equal(live, ds.truth.tenant_minute_live)  # duplicates did not double count
    a = daily_eps(live, ds.tenant_ids)
    b = daily_eps(ds.truth.tenant_minute_live, ds.tenant_ids)
    assert np.array_equal(a.eps_p95, b.eps_p95)


def test_tables_cover_history_and_live_without_seam(ds, tables):
    cfg = ds.config
    assert tables.daily.eps_p95.shape == (len(ds.tenants), cfg.days)
    assert tables.hourly.hour0 == cfg.window_start_minute // 60
    assert tables.hourly.n_hours == (cfg.end_minute - cfg.window_start_minute) // 60
    live = daily_eps(ds.truth.tenant_minute_live, ds.tenant_ids)
    assert np.array_equal(tables.daily.eps_p95[:, -cfg.eval_days:], live.eps_p95)


def test_hourly_concat_requires_contiguous_blocks(tables):
    with pytest.raises(ValueError):
        tables.hourly.concat(tables.hourly)
