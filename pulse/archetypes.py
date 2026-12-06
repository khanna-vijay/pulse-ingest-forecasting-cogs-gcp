"""Tenant archetypes: features, a frozen K-means model and drift flags (design §10.3, ADR-8).

Offline counterpart of ``sql/q_kmeans.sql`` (KMEANS++, standardised features, predict-only after G2).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from pulse.model import Contract
from pulse.pipeline import DailyEps

FEATURES = ("growth_per_month", "weekend_ratio", "cv_daily", "burstiness", "utilisation")


def _weekend(days: np.ndarray) -> np.ndarray:
    return ((days + 2) % 7) >= 5


def tenant_features(daily: DailyEps, contracts: dict[str, Contract], run_day: int, window: int = 90) -> np.ndarray:
    """pulse.tenant_features over the last ``window`` days before ``run_day``: one row per tenant."""
    days = np.arange(run_day - window, run_day)
    sl = slice(run_day - window - daily.day0, run_day - daily.day0)
    rows = []
    for i, tid in enumerate(daily.tenant_ids):
        y = daily.eps_p95[i, sl]
        wk = ~_weekend(days)
        slope = np.polyfit(days[wk], np.log(np.maximum(y[wk], 1.0)), 1)[0] * 30.4375
        burst = float(np.median(daily.eps_max[i, sl] / np.maximum(y, 1.0))) if daily.eps_max is not None else 1.0
        rows.append([slope, y[~wk].mean() / y[wk].mean(), y.std() / y.mean(), burst,
                     y[-30:].mean() / contracts[tid].licensed_eps])
    return np.array(rows)


@dataclass(frozen=True)
class KMeansModel:
    centroids: np.ndarray  # standardised space
    mean: np.ndarray
    scale: np.ndarray
    labels: tuple[str, ...]
    dist_sd: np.ndarray  # per-cluster std of training distances (drift threshold)

    def transform(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mean) / self.scale

    def predict(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """centroid_id and distance to it (``ML.PREDICT`` nearest_centroids_distance minimum)."""
        d = np.linalg.norm(self.transform(x)[:, None, :] - self.centroids[None], axis=2)
        return d.argmin(axis=1), d.min(axis=1)


def _name_clusters(centroids: np.ndarray) -> tuple[str, ...]:
    names: list[str | None] = [None] * len(centroids)
    g, w, b = (FEATURES.index(f) for f in ("growth_per_month", "weekend_ratio", "burstiness"))
    for col, label, pick in ((g, "high growth", np.argmax), (b, "bursty", np.argmax),
                             (w, "steady enterprise", np.argmin)):
        free = [i for i in range(len(names)) if names[i] is None]
        if free:
            names[free[int(pick(centroids[free, col]))]] = label
    return tuple(n or "seasonal / declining" for n in names)


def train_kmeans(x: np.ndarray, k: int = 4, seed: int = 0, n_init: int = 8, iters: int = 100) -> KMeansModel:
    """KMEANS++ init, standardised features, best of ``n_init`` runs by inertia."""
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale = np.where(scale > 0, scale, 1.0)
    z = (x - mean) / scale
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(n_init):
        c = [z[rng.integers(len(z))]]
        while len(c) < k:
            d2 = np.min([np.sum((z - ci) ** 2, axis=1) for ci in c], axis=0)
            c.append(z[rng.choice(len(z), p=d2 / d2.sum())] if d2.sum() > 0 else z[rng.integers(len(z))])
        cent = np.array(c)
        for _ in range(iters):
            lab = np.linalg.norm(z[:, None] - cent[None], axis=2).argmin(axis=1)
            new = np.array([z[lab == j].mean(axis=0) if np.any(lab == j) else cent[j] for j in range(k)])
            if np.allclose(new, cent):
                break
            cent = new
        dist = np.linalg.norm(z[:, None] - cent[None], axis=2)
        inertia = float(np.sum(dist.min(axis=1) ** 2))
        if best is None or inertia < best[0]:
            best = (inertia, cent, dist)
    _, cent, dist = best
    lab, dmin = dist.argmin(axis=1), dist.min(axis=1)
    sd = np.array([dmin[lab == j].std() if np.sum(lab == j) > 1 else 0.0 for j in range(k)])
    return KMeansModel(cent, mean, scale, _name_clusters(cent), sd)


def drift_flags(model: KMeansModel, prev_x: np.ndarray, cur_x: np.ndarray, n_sd: float = 2.0) -> np.ndarray:
    """Drifting if the centroid changes or the distance grows by more than ``n_sd`` cluster SDs."""
    p_lab, p_d = model.predict(prev_x)
    c_lab, c_d = model.predict(cur_x)
    return (p_lab != c_lab) | (c_d - p_d > n_sd * np.maximum(model.dist_sd[c_lab], 1e-9))


def adjusted_rand_index(a: list, b: list) -> float:
    """ARI between two labelings (1 = identical partitions, ~0 = chance)."""
    _, ai = np.unique(a, return_inverse=True)
    _, bi = np.unique(b, return_inverse=True)
    table = np.zeros((ai.max() + 1, bi.max() + 1))
    np.add.at(table, (ai, bi), 1)

    def comb(n):
        return n * (n - 1) / 2

    sum_ij = comb(table).sum()
    sum_a, sum_b = comb(table.sum(axis=1)).sum(), comb(table.sum(axis=0)).sum()
    expected = sum_a * sum_b / comb(len(a))
    max_index = (sum_a + sum_b) / 2
    return float((sum_ij - expected) / (max_index - expected)) if max_index != expected else 1.0
