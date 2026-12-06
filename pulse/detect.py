"""Spike, parse-burst, drop and silence detection (design §10.2, ADR-7).

``detect_anomalies`` is an offline stand-in for ``AI.DETECT_ANOMALIES``: it takes a history block and a
target block and returns the same output columns. The model behind it is deliberately simple - a
robust (weekday/weekend x hour-of-day) median profile with a MAD-based scale - so results are
reproducible without TimesFM.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from math import erf, sqrt
from statistics import NormalDist

import numpy as np

from pulse.model import SEVERITY_RANK, LogSource, dt_to_minute, minute_to_dt, severity_for
from pulse.pipeline import HourlyUsage

DETECT_OUTPUT_COLUMNS = ("time_series_timestamp", "time_series_data", "is_anomaly", "lower_bound",
                         "upper_bound", "anomaly_probability", "ai_detect_anomalies_status")
SILENCE_AFTER = timedelta(minutes=60)
SWEEP_MAX_INTERVAL_MIN = 15

_erf = np.vectorize(erf)


def _profile_key(hours: np.ndarray) -> np.ndarray:
    day = hours // 24
    weekend = ((day + 2) % 7) >= 5  # EPOCH is a Wednesday
    return weekend.astype(int) * 24 + hours % 24


def score_block(history: np.ndarray, history_hours: np.ndarray, target: np.ndarray, target_hours: np.ndarray,
                anomaly_prob_threshold: float = 0.95, recent: int = 5,
                min_rel_sigma: float = 0.05) -> dict[str, np.ndarray]:
    """Vectorised scoring of [series, hour] blocks. Returns lower/upper bounds, probability, flag.

    Expected value: median of the ``recent`` latest history points in the same (weekday/weekend, hour)
    slot. Scale: MAD of relative changes between consecutive points in a slot (floored at
    ``min_rel_sigma`` because day-level swings hit every hour of a day at once), plus a Poisson term.
    """
    history = np.asarray(history, dtype=float)
    target = np.asarray(target, dtype=float)
    hk, tk = _profile_key(history_hours), _profile_key(target_hours)
    base = np.zeros_like(target)
    diffs = []
    med_by_key: dict[int, np.ndarray] = {}
    for key in np.unique(hk):
        x = history[:, hk == key]
        med_by_key[int(key)] = np.median(x[:, -recent:], axis=1)
        if x.shape[1] > 1:  # same slot, consecutive occurrences: unbiased by the profile fit
            diffs.append(x[:, 1:] / np.maximum(x[:, :-1], 1.0) - 1.0)
    for key in np.unique(tk):
        med = med_by_key.get(int(key))
        base[:, tk == key] = (np.median(history, axis=1) if med is None else med)[:, None]
    d = np.concatenate(diffs, axis=1) if diffs else np.zeros((history.shape[0], 1))
    sigma_rel = 1.4826 * np.median(np.abs(d - np.median(d, axis=1, keepdims=True)), axis=1) / sqrt(2)
    sigma_rel = np.maximum(sigma_rel, min_rel_sigma)
    # multiplicative (level) noise plus count noise, floored at one event
    sigma = np.sqrt((sigma_rel[:, None] * base) ** 2 + np.maximum(base, 0.0)) + 1.0
    z_thr = NormalDist().inv_cdf((1 + anomaly_prob_threshold) / 2)
    z = (target - base) / sigma
    prob = _erf(np.abs(z) / sqrt(2)) if z.size else z
    return {"lower_bound": np.maximum(base - z_thr * sigma, 0.0), "upper_bound": base + z_thr * sigma,
            "anomaly_probability": prob, "is_anomaly": prob > anomaly_prob_threshold, "expected": base}


def detect_anomalies(history: dict, target: dict, *, data_col: str, timestamp_col: str,
                     id_cols: Sequence[str], anomaly_prob_threshold: float = 0.95) -> list[dict]:
    """``AI.DETECT_ANOMALIES(history, target, data_col=>, timestamp_col=>, id_cols=>)`` over column dicts.

    ``history``/``target`` map column names to equal-length lists; timestamps are hour-aligned datetimes.
    Output rows carry the id columns plus ``DETECT_OUTPUT_COLUMNS`` (input names are not passed through).
    """
    def block(cols: dict) -> dict[tuple, dict[datetime, float]]:
        out: dict[tuple, dict[datetime, float]] = {}
        for i, ts in enumerate(cols[timestamp_col]):
            out.setdefault(tuple(cols[c][i] for c in id_cols), {})[ts] = float(cols[data_col][i])
        return out

    hist, targ = block(history), block(target)
    rows = []
    for ids, points in targ.items():
        h = hist.get(ids, {})
        if len(h) < 24:
            rows.extend({**dict(zip(id_cols, ids, strict=True)), "time_series_timestamp": ts,
                         "time_series_data": v, "is_anomaly": None, "lower_bound": None, "upper_bound": None,
                         "anomaly_probability": None, "ai_detect_anomalies_status": "insufficient history"}
                        for ts, v in points.items())
            continue
        h_ts, t_ts = sorted(h), sorted(points)
        res = score_block(np.array([[h[t] for t in h_ts]]), _hour_index(h_ts),
                          np.array([[points[t] for t in t_ts]]), _hour_index(t_ts), anomaly_prob_threshold)
        for j, ts in enumerate(t_ts):
            rows.append({**dict(zip(id_cols, ids, strict=True)), "time_series_timestamp": ts,
                         "time_series_data": points[ts], "is_anomaly": bool(res["is_anomaly"][0, j]),
                         "lower_bound": float(res["lower_bound"][0, j]),
                         "upper_bound": float(res["upper_bound"][0, j]),
                         "anomaly_probability": float(res["anomaly_probability"][0, j]),
                         "ai_detect_anomalies_status": ""})
    return rows


def _hour_index(ts: Iterable[datetime]) -> np.ndarray:
    return np.array([dt_to_minute(t) // 60 for t in ts])


def q_detect(hourly: HourlyUsage, cutoff_hour: int, history_hours: int,
             anomaly_prob_threshold: float = 0.95) -> list[dict]:
    """Mirror of sql/q_detect.sql: score hour ``cutoff_hour`` per source on events and parse_errors.

    Returns pulse.anomalies rows (``WHERE is_anomaly``): kind spike/drop on events, parse on parse_errors.
    """
    c = cutoff_hour - hourly.hour0
    lo = max(0, c - history_hours)
    if c <= lo or c >= hourly.n_hours:
        raise ValueError("cutoff hour outside the hourly block or no history")
    hist_h, targ_h = hourly.hours[lo:c], hourly.hours[c:c + 1]
    rows = []
    volume_spike = set()
    for col in ("events", "parse_errors"):
        mat = getattr(hourly, col)
        res = score_block(mat[:, lo:c], hist_h, mat[:, c:c + 1], targ_h, anomaly_prob_threshold)
        for i in np.nonzero(res["is_anomaly"][:, 0])[0]:
            actual, upper = float(mat[i, c]), float(res["upper_bound"][i, 0])
            if col == "parse_errors" and (actual <= upper or i in volume_spike):
                continue  # parse bursts only when not explained by an events spike
            kind = "parse" if col == "parse_errors" else ("spike" if actual > upper else "drop")
            if kind == "spike":
                volume_spike.add(i)
            tenant_id, source_id = hourly.source_keys[i]
            rows.append({"hour": minute_to_dt(cutoff_hour * 60), "tenant_id": tenant_id, "source_id": source_id,
                         "kind": kind, "is_anomaly": True,
                         "anomaly_probability": float(res["anomaly_probability"][i, 0]),
                         "lower_bound": float(res["lower_bound"][i, 0]), "upper_bound": upper, "actual": actual})
    return rows


def sweep_eligible(src: LogSource) -> bool:
    return src.feeds_detections and src.expected_interval_min <= SWEEP_MAX_INTERVAL_MIN


def is_silent(now: datetime, last_seen: datetime | None) -> bool:
    """No events for >= 60 minutes, or no row at all in today's/yesterday's source_daily."""
    return last_seen is None or now - last_seen >= SILENCE_AFTER


def silence_sweep(now: datetime, source_daily: Iterable[dict], inventory: Sequence[LogSource],
                  run_date=None) -> list[dict]:
    """The 15-minute sweep: source_daily.last_seen (Bigtable CMV) joined with the source inventory.

    ``source_daily`` rows need tenant_id, source_id, _timestamp (UTC day) and last_seen; only today's
    and yesterday's rows are considered. Returns ``silent_source`` insight rows.
    """
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    last: dict[tuple[str, str], datetime] = {}
    for r in source_daily:
        if r["_timestamp"] >= today - timedelta(days=1) and r["last_seen"] <= now:
            k = (r["tenant_id"], r["source_id"])
            last[k] = max(last.get(k, r["last_seen"]), r["last_seen"])
    out = []
    for src in inventory:
        if not sweep_eligible(src):
            continue
        seen = last.get((src.tenant_id, src.source_id))
        if is_silent(now, seen):
            sev = severity_for("silent_source", criticality=src.criticality)
            out.append({"run_date": (run_date or now.date()), "tenant_id": src.tenant_id, "kind": "silent_source",
                        "source_id": src.source_id, "detected_at": now, "last_seen": seen,
                        "severity": sev, "severity_rank": SEVERITY_RANK[sev], "status": "new",
                        "evidence": {"criticality": src.criticality, "last_seen": seen.isoformat() if seen else None,
                                     "expected_interval_min": src.expected_interval_min}})
    return out
