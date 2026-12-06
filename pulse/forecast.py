"""Daily p95 EPS forecasting (design §10.1).

``ai_forecast`` returns rows with the ``AI.FORECAST`` output columns. Two offline forecasters stand in
for the managed models so the whole pipeline, backtest and breach replay run without Google Cloud:

* ``DampedTrendETS``      - additive Holt-Winters on log EPS, weekly season, damped trend (TimesFM stand-in)
* ``SeasonalNaiveDrift``  - last week's pattern plus a log-linear drift (ARIMA_PLUS stand-in)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from statistics import NormalDist
from typing import Protocol

import numpy as np

from pulse.model import day_to_date, minute_to_dt
from pulse.pipeline import DailyEps

FORECAST_OUTPUT_COLUMNS = ("forecast_timestamp", "forecast_value", "prediction_interval_lower_bound",
                           "prediction_interval_upper_bound", "confidence_level", "ai_forecast_status")
SEASON = 7
MIN_HISTORY = 3 * SEASON


def _z(confidence_level: float) -> float:
    return NormalDist().inv_cdf((1 + confidence_level) / 2)


@dataclass
class LogForecast:
    """Point forecast and per-step standard deviation on the log scale."""

    mean: np.ndarray
    sigma: np.ndarray

    def bounds(self, confidence_level: float) -> tuple[np.ndarray, np.ndarray]:
        z = _z(confidence_level)
        return np.exp(self.mean - z * self.sigma), np.exp(self.mean + z * self.sigma)


class Forecaster(Protocol):
    model: str

    def fit_predict(self, y: np.ndarray, horizon: int) -> LogForecast: ...


@dataclass
class DampedTrendETS:
    model: str = "ets-offline"
    alphas: tuple[float, ...] = (0.2, 0.4, 0.6)
    betas: tuple[float, ...] = (0.0, 0.01, 0.03)
    gamma: float = 0.05
    phi: float = 0.995

    @staticmethod
    def _run(x: np.ndarray, alpha: float, beta: float, gamma: float, phi: float):
        m = SEASON
        level = x[:m].mean()
        trend = (x[m:2 * m].mean() - level) / m
        season = list(x[:m] - level)
        resid = np.empty(x.size - m)
        for t in range(m, x.size):
            s = season[t - m]
            e = x[t] - (level + phi * trend + s)
            resid[t - m] = e
            level = level + phi * trend + alpha * e
            trend = phi * trend + beta * e
            season.append(s + gamma * e)
        return level, trend, np.array(season[-m:]), resid

    def fit_predict(self, y: np.ndarray, horizon: int) -> LogForecast:
        x = np.log(np.maximum(np.asarray(y, dtype=float), 1.0))
        best = None
        for a in self.alphas:
            for b in self.betas:
                state = self._run(x, a, b, self.gamma, self.phi)
                sse = float(np.sum(state[3][SEASON:] ** 2))
                if best is None or sse < best[0]:
                    best = (sse, a, b, state)
        _, alpha, beta, (level, trend, season, resid) = best
        h = np.arange(1, horizon + 1)
        damp = np.cumsum(self.phi ** h)
        mean = level + trend * damp + season[(h - 1) % SEASON]
        sigma1 = float(np.std(resid[SEASON:])) if resid.size > SEASON + 2 else 0.1
        c = alpha + beta * self.phi * (1 - self.phi ** h) / (1 - self.phi)
        var = 1 + np.concatenate([[0.0], np.cumsum(c[:-1] ** 2)])
        return LogForecast(mean, sigma1 * np.sqrt(var))


@dataclass
class SeasonalNaiveDrift:
    model: str = "snaive-drift"
    drift_window: int = 28

    def fit_predict(self, y: np.ndarray, horizon: int) -> LogForecast:
        x = np.log(np.maximum(np.asarray(y, dtype=float), 1.0))
        w = min(self.drift_window, x.size // 2)
        drift = (x[-w:].mean() - x[-2 * w:-w].mean()) / w
        h = np.arange(1, horizon + 1)
        weeks = np.ceil(h / SEASON)
        mean = x[x.size - SEASON + (h - 1) % SEASON] + drift * SEASON * weeks
        e = x[SEASON:] - x[:-SEASON] - SEASON * drift
        return LogForecast(mean, float(np.std(e)) * np.sqrt(weeks))


@dataclass
class TenantForecast:
    tenant_id: str
    model: str
    first_day: int  # day index of the first forecast point
    value: np.ndarray
    lower: dict[float, np.ndarray] = field(default_factory=dict)
    upper: dict[float, np.ndarray] = field(default_factory=dict)

    @property
    def days(self) -> np.ndarray:
        return np.arange(self.first_day, self.first_day + self.value.size)


def clean_spikes_and_dips(y: np.ndarray, weeks: int = 4, k: float = 4.0, min_rel: float = 0.15) -> np.ndarray:
    """Replace isolated outliers with the median of the same weekday over the previous ``weeks`` weeks.

    Same intent as ARIMA_PLUS ``clean_spikes_and_dips``: a one-off incident day should not bend the trend.
    """
    x = np.log(np.maximum(np.asarray(y, dtype=float), 1.0))
    n = x.size
    if n <= SEASON * weeks:
        return np.asarray(y, dtype=float)
    lags = np.stack([x[SEASON * (weeks - j): n - SEASON * j] for j in range(1, weeks + 1)])
    ref = np.median(lags, axis=0)
    r = x[SEASON * weeks:] - ref
    sigma = 1.4826 * np.median(np.abs(r - np.median(r)))
    bad = np.abs(r) > max(k * sigma, min_rel)
    out = x.copy()
    out[SEASON * weeks:][bad] = ref[bad]
    return np.exp(out)


def forecast_tenant(y: np.ndarray, tenant_id: str, first_day: int, horizon: int, forecaster: Forecaster,
                    context_window: int = 512, levels: tuple[float, ...] = (0.80, 0.95),
                    clean: bool = True) -> TenantForecast:
    """Forecast one series from its history (points beyond the context window are ignored, newest kept)."""
    y = np.asarray(y, dtype=float)[-context_window:]
    if y.size < MIN_HISTORY:
        raise ValueError(f"need at least {MIN_HISTORY} days of history, got {y.size}")
    lf = forecaster.fit_predict(clean_spikes_and_dips(y) if clean else y, horizon)
    fc = TenantForecast(tenant_id, forecaster.model, first_day, np.exp(lf.mean))
    for lvl in levels:
        fc.lower[lvl], fc.upper[lvl] = lf.bounds(lvl)
    return fc


def forecast_portfolio(daily: DailyEps, end_day: int, horizon: int, forecaster: Forecaster,
                       context_window: int = 512) -> dict[str, TenantForecast]:
    """Forecast every tenant using days strictly before ``end_day`` (``WHERE day < CURRENT_DATE()``)."""
    cut = end_day - daily.day0
    return {tid: forecast_tenant(daily.eps_p95[i, :cut], tid, end_day, horizon, forecaster, context_window)
            for i, tid in enumerate(daily.tenant_ids)}


def ai_forecast(daily: DailyEps, end_day: int, *, horizon: int = 90, confidence_level: float = 0.95,
                forecaster: Forecaster | None = None, context_window: int = 512) -> list[dict]:
    """Rows shaped like ``AI.FORECAST(..., id_cols => ['tenant_id'])`` output."""
    forecaster = forecaster or DampedTrendETS()
    rows = []
    for i, tid in enumerate(daily.tenant_ids):
        y = daily.eps_p95[i, : end_day - daily.day0]
        if y.size < MIN_HISTORY:
            rows.append({"tenant_id": tid, **dict.fromkeys(FORECAST_OUTPUT_COLUMNS),
                         "ai_forecast_status": "insufficient history"})
            continue
        fc = forecast_tenant(y, tid, end_day, horizon, forecaster, context_window, (confidence_level,))
        t0 = minute_to_dt(end_day * 1440)
        rows.extend({"tenant_id": tid, "forecast_timestamp": t0 + timedelta(days=j),
                     "forecast_value": float(fc.value[j]),
                     "prediction_interval_lower_bound": float(fc.lower[confidence_level][j]),
                     "prediction_interval_upper_bound": float(fc.upper[confidence_level][j]),
                     "confidence_level": confidence_level, "ai_forecast_status": ""} for j in range(horizon))
    return rows


def forecast_rows(fc: TenantForecast, run_day: int) -> list[dict]:
    """pulse.forecasts rows (both interval levels on one row for convenience)."""
    lv = sorted(fc.lower)
    return [{"run_date": day_to_date(run_day), "model": fc.model, "tenant_id": fc.tenant_id,
             "forecast_date": day_to_date(int(d)), "forecast_value": round(float(fc.value[j]), 1),
             **{f"lower_{int(c * 100)}": round(float(fc.lower[c][j]), 1) for c in lv},
             **{f"upper_{int(c * 100)}": round(float(fc.upper[c][j]), 1) for c in lv}}
            for j, d in enumerate(fc.days)]

