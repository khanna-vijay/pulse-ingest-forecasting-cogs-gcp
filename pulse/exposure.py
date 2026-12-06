"""Licence exposure and cost outlook written to pulse.insights (design §9.6, §10.4)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from pulse.forecast import TenantForecast
from pulse.model import SEVERITY_RANK, Contract, date_to_day, day_to_date, severity_for

DAYS_PER_MONTH = 365.25 / 12
# Illustrative unit cost: ingest compute + storage per EPS-day at p95 (not a price).
UNIT_COST_PER_EPS_DAY = 0.0021


@dataclass(frozen=True)
class Exposure:
    tenant_id: str
    expected: bool  # forecast_value crosses (True) or only the 95% upper bound (False)
    breach_date: date
    gap_eps: float
    months_to_renewal: float
    value_at_risk: float
    renewal_date: date
    licensed_eps: int


def licence_exposure(fc: TenantForecast, contract: Contract, level: float = 0.95) -> Exposure | None:
    """First forecast day before renewal above licensed EPS; gap and value at risk.

    * expected breach: ``forecast_value > licensed_eps``; possible breach: only the upper bound crosses.
    * gap_eps = max(forecast) - licensed over [breach date, renewal) within the horizon (upper bound
      for a possible-only breach).
    * value_at_risk = gap_eps x price_per_eps x months(breach -> renewal) / 12.
    """
    renewal_day = date_to_day(contract.renewal_date)
    window = fc.days < renewal_day
    if not window.any():
        return None
    for expected, series in ((True, fc.value), (False, fc.upper[level])):
        over = np.nonzero(window & (series > contract.licensed_eps))[0]
        if over.size:
            first = int(over[0])
            gap = float(series[first:][window[first:]].max() - contract.licensed_eps)
            months = (renewal_day - int(fc.days[first])) / DAYS_PER_MONTH
            return Exposure(fc.tenant_id, expected, day_to_date(int(fc.days[first])), round(gap, 1),
                            round(months, 2), round(gap * contract.price_per_eps * months / 12, 2),
                            contract.renewal_date, contract.licensed_eps)
    return None


def breach_insight(exp: Exposure, run_day: int, model: str) -> dict:
    days_to = date_to_day(exp.breach_date) - run_day
    sev = severity_for("licence_breach", days_to_breach=days_to, expected=exp.expected)
    return {"run_date": day_to_date(run_day), "tenant_id": exp.tenant_id, "kind": "licence_breach",
            "breach_date": exp.breach_date, "gap_eps": exp.gap_eps, "value_at_risk": exp.value_at_risk,
            "severity": sev, "severity_rank": SEVERITY_RANK[sev], "status": "new",
            "evidence": {"model": model, "expected": exp.expected, "licensed_eps": exp.licensed_eps,
                         "renewal_date": exp.renewal_date.isoformat(), "days_to_breach": days_to,
                         "months_to_renewal": exp.months_to_renewal}}


def cost_outlook_insight(fc: TenantForecast, run_day: int, days: int = 30, level: float = 0.95) -> dict:
    """Projected ingest COGS for the next ``days`` with the interval (low severity, not alerted)."""
    k = min(days, fc.value.size)

    def cost(series: np.ndarray) -> float:
        return round(float(series[:k].sum() * UNIT_COST_PER_EPS_DAY), 2)

    return {"run_date": day_to_date(run_day), "tenant_id": fc.tenant_id, "kind": "cost_outlook",
            "breach_date": None, "gap_eps": None, "value_at_risk": None, "severity": "low",
            "severity_rank": SEVERITY_RANK["low"], "status": "new",
            "evidence": {"model": fc.model, "days": k, "cost": cost(fc.value), "cost_lower": cost(fc.lower[level]),
                         "cost_upper": cost(fc.upper[level]), "unit_cost_per_eps_day": UNIT_COST_PER_EPS_DAY}}


def daily_insights(forecasts: dict[str, TenantForecast], contracts: dict[str, Contract], run_day: int) -> list[dict]:
    """One statement per kind, all with the same run_date (licence_breach, cost_outlook)."""
    rows = []
    for tid, fc in forecasts.items():
        exp = licence_exposure(fc, contracts[tid])
        if exp is not None:
            rows.append(breach_insight(exp, run_day, fc.model))
        rows.append(cost_outlook_insight(fc, run_day))
    return rows
