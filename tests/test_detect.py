from datetime import timedelta

import numpy as np
import pytest

from pulse.detect import DETECT_OUTPUT_COLUMNS, detect_anomalies, q_detect, score_block, silence_sweep
from pulse.model import LogSource, minute_to_dt
from pulse.pipeline import HourlyUsage


def _hourly(events: np.ndarray, parse: np.ndarray | None = None, hour0: int = 0) -> HourlyUsage:
    s = events.shape[0]
    keys = [("T-1", f"S-{i}") for i in range(s)]
    z = np.zeros_like(events)
    return HourlyUsage(keys, hour0, events, events * 100, parse if parse is not None else events // 100, z,
                       events / 3600, events / 60)


def _diurnal(days: int, level: float = 10_000, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    hours = np.arange(days * 24)
    return rng.poisson(level * (1 + 0.5 * np.sin(2 * np.pi * hours / 24))).astype(np.int64)


def test_detect_anomalies_output_columns_and_spike():
    hist_ts = [minute_to_dt(h * 60) for h in range(14 * 24)]
    vals = _diurnal(15)
    hist = {"hour": hist_ts, "tenant_id": ["T"] * len(hist_ts), "events": vals[:len(hist_ts)].tolist()}
    t = minute_to_dt(14 * 24 * 60)
    target = {"hour": [t, t + timedelta(hours=1)], "tenant_id": ["T", "T"],
              "events": [int(vals[336] * 5), int(vals[337])]}
    rows = detect_anomalies(hist, target, data_col="events", timestamp_col="hour", id_cols=["tenant_id"],
                            anomaly_prob_threshold=0.999)
    assert set(DETECT_OUTPUT_COLUMNS) | {"tenant_id"} == set(rows[0])
    assert "hour" not in rows[0] and "events" not in rows[0]  # input names are not passed through
    assert rows[0]["is_anomaly"] and rows[0]["time_series_data"] > rows[0]["upper_bound"]
    assert not rows[1]["is_anomaly"]


def test_detect_anomalies_reports_insufficient_history():
    t = minute_to_dt(0)
    rows = detect_anomalies({"hour": [], "tenant_id": [], "events": []},
                            {"hour": [t], "tenant_id": ["T"], "events": [1]},
                            data_col="events", timestamp_col="hour", id_cols=["tenant_id"])
    assert rows[0]["ai_detect_anomalies_status"] == "insufficient history" and rows[0]["is_anomaly"] is None


def test_bounds_respect_threshold_and_floor():
    hist = np.full((1, 336), 1000.0)
    hours = np.arange(336)
    loose = score_block(hist, hours, np.array([[1000.0]]), np.array([336]), 0.9)
    tight = score_block(hist, hours, np.array([[1000.0]]), np.array([336]), 0.9999)
    assert tight["upper_bound"][0, 0] > loose["upper_bound"][0, 0] > 1000  # flat history still has a band
    assert tight["lower_bound"][0, 0] >= 0


def test_q_detect_classifies_spike_drop_and_parse():
    days = 15
    ev = np.stack([_diurnal(days, seed=i) for i in range(3)])
    parse = ev // 100
    c = 14 * 24
    ev[0, c] *= 6  # events spike (parse rises with it: no separate parse row)
    parse[0, c] = ev[0, c] // 100
    ev[1, c] = 0  # silent hour on a dense series -> drop
    parse[2, c] *= 10  # parser problem without a volume change
    rows = q_detect(_hourly(ev, parse), c, 14 * 24, 0.9999)
    kinds = {(r["source_id"], r["kind"]) for r in rows}
    assert kinds == {("S-0", "spike"), ("S-1", "drop"), ("S-2", "parse")}
    with pytest.raises(ValueError):
        q_detect(_hourly(ev), 0, 24)


INV = [LogSource("T-1", "S-crit", "firewall", 4, True, 1),
       LogSource("T-1", "S-low", "dns", 1, True, 5),
       LogSource("T-1", "S-batch", "saas", 3, True, 60),
       LogSource("T-1", "S-nofeed", "email", 4, False, 1)]


def _cmv(now, ages):
    rows = []
    for sid, age in ages.items():
        seen = now - timedelta(minutes=age)
        rows.append({"tenant_id": "T-1", "source_id": sid, "last_seen": seen,
                     "_timestamp": seen.replace(hour=0, minute=0)})
    return rows


def test_sweep_applies_sixty_minute_rule():
    now = minute_to_dt(10 * 1440 + 600)
    out = silence_sweep(now, _cmv(now, {"S-crit": 60, "S-low": 59, "S-batch": 500, "S-nofeed": 500}), INV)
    assert [r["source_id"] for r in out] == ["S-crit"]
    assert out[0]["severity"] == "critical" and out[0]["severity_rank"] == 1


def test_sweep_flags_sources_without_recent_rows():
    now = minute_to_dt(10 * 1440 + 600)
    rows = _cmv(now, {"S-crit": 3 * 1440, "S-low": 1})  # crit row is three days old
    out = silence_sweep(now, rows, INV)
    assert [(r["source_id"], r["last_seen"]) for r in out] == [("S-crit", None)]


def test_sweep_ignores_rows_from_the_future():
    now = minute_to_dt(10 * 1440 + 600)
    rows = _cmv(now, {"S-crit": -5, "S-low": 1})
    assert [r["source_id"] for r in silence_sweep(now, rows, INV)] == ["S-crit"]
