import numpy as np
import pytest

from pulse.forecast import (
    FORECAST_OUTPUT_COLUMNS,
    DampedTrendETS,
    SeasonalNaiveDrift,
    ai_forecast,
    clean_spikes_and_dips,
    forecast_tenant,
)
from pulse.pipeline import DailyEps


def _series(n=300, growth=0.05, seed=0):
    rng = np.random.default_rng(seed)
    d = np.arange(n)
    weekly = np.where((d + 2) % 7 >= 5, 0.7, 1.0)
    return 1000 * (1 + growth) ** (d / 30.4) * weekly * rng.lognormal(0, 0.02, n)


def test_ai_forecast_rows_have_ai_forecast_columns():
    daily = DailyEps(["T-1", "T-2"], np.stack([_series(), _series(seed=1)]), np.zeros((2, 300)))
    rows = ai_forecast(daily, 300, horizon=90, confidence_level=0.95)
    assert len(rows) == 180
    assert set(rows[0]) == {"tenant_id", *FORECAST_OUTPUT_COLUMNS}
    r = rows[0]
    assert r["prediction_interval_lower_bound"] < r["forecast_value"] < r["prediction_interval_upper_bound"]
    assert r["forecast_timestamp"].hour == 0 and r["confidence_level"] == 0.95


def test_short_history_is_reported_not_forecast():
    daily = DailyEps(["T-1"], np.ones((1, 10)), np.ones((1, 10)))
    assert ai_forecast(daily, 10)[0]["ai_forecast_status"] == "insufficient history"
    with pytest.raises(ValueError):
        forecast_tenant(np.ones(10), "T-1", 10, 30, DampedTrendETS())


@pytest.mark.parametrize("model", [DampedTrendETS(), SeasonalNaiveDrift()])
def test_forecasters_track_growth_and_weekly_shape(model):
    y = _series(390)
    fc = forecast_tenant(y[:300], "T", 300, 90, model)
    wape = np.abs(fc.value - y[300:]).sum() / y[300:].sum()
    assert wape < 0.08
    assert np.all(fc.lower[0.95] <= fc.lower[0.8]) and np.all(fc.upper[0.8] <= fc.upper[0.95])
    assert np.all(np.diff(np.log(fc.upper[0.95] / fc.lower[0.95])) >= -1e-9)  # widen with horizon
    weekend = (np.arange(300, 390) + 2) % 7 >= 5
    assert fc.value[weekend].mean() < 0.8 * fc.value[~weekend].mean()


def test_context_window_ignores_older_points():
    y = _series(600)
    altered = y.copy()
    altered[:50] *= 3
    a = forecast_tenant(y, "T", 600, 30, DampedTrendETS(), context_window=512)
    b = forecast_tenant(altered, "T", 600, 30, DampedTrendETS(), context_window=512)
    assert np.allclose(a.value, b.value)


def test_clean_spikes_and_dips_removes_one_off_incident_day():
    y = _series(120)
    spiky = y.copy()
    spiky[100] *= 4
    cleaned = clean_spikes_and_dips(spiky)
    assert cleaned[100] < 1.3 * y[100]
    assert np.allclose(cleaned[:100], y[:100])
