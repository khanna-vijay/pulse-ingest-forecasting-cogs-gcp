import numpy as np
import pytest

from pulse.evaluation import (
    backtest_origins,
    bootstrap_wape_ci,
    breach_replay,
    coverage,
    detection_replay,
    rolling_backtest,
    score_detection,
    smape,
    wape,
    wilson,
)
from pulse.forecast import DampedTrendETS, SeasonalNaiveDrift


def test_metric_definitions():
    y, f = np.array([100.0, 200.0, 0.0]), np.array([110.0, 180.0, 0.0])
    assert wape(y, f) == pytest.approx(30 / 300)
    assert smape(y, f) == pytest.approx(np.mean([20 / 210, 40 / 380, 0.0]))
    assert coverage(y, y - 5, y + 5) == 1.0
    p, lo, hi = wilson(90, 100)
    assert p == 0.9 and lo == pytest.approx(0.826, abs=0.002) and hi == pytest.approx(0.945, abs=0.002)


def test_bootstrap_ci_brackets_point_estimate():
    rng = np.random.default_rng(0)
    act = rng.uniform(100, 1000, 50)
    err = act * rng.uniform(0.02, 0.1, 50)
    lo, hi = bootstrap_wape_ci(err, act, n=500)
    assert lo < err.sum() / act.sum() < hi
    d_lo, d_hi = bootstrap_wape_ci(err, act, n=500, other_abs_err=err * 2)
    assert d_hi < 0  # the first model is clearly better


def test_backtest_origins_leave_actuals_for_every_horizon():
    o = backtest_origins(548)
    assert o == [308, 338, 368, 398, 428, 458]
    assert 548 - o[-1] == 90
    with pytest.raises(ValueError):
        backtest_origins(200)


def test_rolling_backtest_on_synthetic_portfolio(tables):
    r = rolling_backtest(tables.daily, DampedTrendETS(), n_bootstrap=200)
    h30 = r.horizons[30]
    assert set(r.horizons) == {30, 60, 90}
    assert 0 < h30.portfolio_wape < 0.15 and h30.wape_ci[0] <= h30.portfolio_wape <= h30.wape_ci[1]
    assert 0.75 <= h30.coverage_95 <= 1.0 and h30.coverage_80 <= h30.coverage_95
    assert r.horizons[90].portfolio_wape >= h30.portfolio_wape * 0.8
    assert len(r.rows) == 6 * len(tables.daily.tenant_ids) * 3


def test_breach_replay_flags_injected_breaches_early(ds, tables):
    r = breach_replay(ds, tables.daily, SeasonalNaiveDrift())
    assert r.total == sum(d is not None for d in ds.truth.breach_day.values())
    assert r.caught >= r.total - 1
    assert len(r.false_flags) <= 2
    assert all(v is None or 0 <= v <= 120 for v in r.lead_days.values())


def test_detection_replay_meets_recall_and_precision(ds, tables):
    dets = detection_replay(ds, tables, 0.9999)
    score = score_detection(ds, dets)
    for kind in ("spike", "silence"):
        hit, n = score.recall[kind]
        assert n > 0 and hit / n >= 0.75
    assert score.precision >= 0.7
    assert all(t >= 0 for v in score.time_to_detect.values() for t in v)
