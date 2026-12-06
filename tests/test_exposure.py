from datetime import date

import numpy as np
import pytest

from pulse.exposure import (
    DAYS_PER_MONTH,
    breach_insight,
    cost_outlook_insight,
    daily_insights,
    licence_exposure,
)
from pulse.forecast import TenantForecast
from pulse.model import Contract, date_to_day


def _fc(values, upper=None, first_day=400):
    v = np.asarray(values, dtype=float)
    up = np.asarray(upper if upper is not None else v * 1.1, dtype=float)
    return TenantForecast("T-1", "ets-offline", first_day, v, {0.8: v * 0.95, 0.95: v * 0.9}, {0.8: v * 1.05, 0.95: up})


def _contract(licensed=1000, renewal_offset=60, first_day=400, price=40.0):
    renewal = date.fromordinal(date(2025, 1, 1).toordinal() + first_day + renewal_offset)
    return Contract("T-1", "C-1", licensed, "standard", price, date(2025, 1, 1), renewal)


def test_expected_breach_gap_and_value_at_risk():
    values = np.linspace(900, 1200, 90)
    c = _contract(renewal_offset=60)
    e = licence_exposure(_fc(values), c)
    first = int(np.nonzero(values > 1000)[0][0])
    assert e.expected and date_to_day(e.breach_date) == 400 + first
    assert e.gap_eps == pytest.approx(values[:60].max() - 1000, abs=0.1)  # window ends at renewal
    months = (60 - first) / DAYS_PER_MONTH
    assert e.value_at_risk == pytest.approx(e.gap_eps * 40.0 * months / 12, rel=1e-3)


def test_possible_breach_when_only_upper_bound_crosses():
    values = np.full(90, 950.0)
    e = licence_exposure(_fc(values, upper=np.full(90, 1100.0)), _contract())
    assert e is not None and not e.expected and e.gap_eps == pytest.approx(100.0)


def test_no_breach_after_renewal_or_below_licence():
    values = np.concatenate([np.full(60, 900.0), np.full(30, 1500.0)])
    assert licence_exposure(_fc(values, upper=values * 1.05), _contract(renewal_offset=60)) is None
    assert licence_exposure(_fc(np.full(90, 500.0)), _contract(renewal_offset=-5)) is None


@pytest.mark.parametrize(("days_to", "severity", "rank"), [(10, "critical", 1), (45, "high", 2), (80, "medium", 3)])
def test_breach_severity_by_days_to_breach(days_to, severity, rank):
    values = np.where(np.arange(90) >= days_to, 1200.0, 900.0)
    row = breach_insight(licence_exposure(_fc(values), _contract(renewal_offset=89)), 400, "ets-offline")
    assert (row["severity"], row["severity_rank"]) == (severity, rank)
    assert row["evidence"]["days_to_breach"] == days_to


def test_cost_outlook_and_daily_insights():
    fc = _fc(np.full(90, 1000.0))
    row = cost_outlook_insight(fc, 400)
    assert row["severity_rank"] == 4 and row["evidence"]["cost_lower"] < row["evidence"]["cost"]
    rows = daily_insights({"T-1": _fc(np.full(90, 1200.0))}, {"T-1": _contract()}, 400)
    assert sorted(r["kind"] for r in rows) == ["cost_outlook", "licence_breach"]
