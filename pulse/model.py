"""Shared record types, time helpers and severity rules (design §8.5, §9, §10.4)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

MINUTES_PER_DAY = 1440
EPOCH = datetime(2025, 1, 1, tzinfo=UTC)  # dataset day 0; all offline time is minutes since EPOCH

SOURCE_TYPES = ("firewall", "idp", "edr", "cloud_audit", "email", "proxy", "dns", "saas")

# Severity is stored as label + integer rank; alert selection compares ranks (§8.7).
SEVERITY_RANK = {"critical": 1, "high": 2, "medium": 3, "low": 4}
ALERT_MAX_RANK = 3


def minute_to_dt(minute: int) -> datetime:
    return EPOCH + timedelta(minutes=int(minute))


def dt_to_minute(ts: datetime) -> int:
    return int((ts - EPOCH).total_seconds() // 60)


def day_to_date(day: int) -> date:
    return (EPOCH + timedelta(days=int(day))).date()


def date_to_day(d: date) -> int:
    return (d - EPOCH.date()).days


@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    name: str
    region: str
    segment: str


@dataclass(frozen=True)
class LogSource:
    tenant_id: str
    source_id: str
    source_type: str
    criticality: int  # 1 (low) .. 4 (crown jewel)
    feeds_detections: bool
    expected_interval_min: int


@dataclass(frozen=True)
class Contract:
    tenant_id: str
    contract_id: str
    licensed_eps: int
    tier: str
    price_per_eps: float  # annual price per licensed EPS (illustrative)
    start_date: date
    renewal_date: date
    overage_policy: str = "true_up_at_renewal"


def severity_for(kind: str, *, days_to_breach: int | None = None, expected: bool = True,
                 criticality: int | None = None) -> str:
    """Severity label for an insight row (§10.4)."""
    if kind == "licence_breach":
        if not expected or days_to_breach is None:
            return "medium"
        if days_to_breach <= 30:
            return "critical"
        return "high" if days_to_breach <= 60 else "medium"
    if kind in ("silent_source", "drop"):
        return {4: "critical", 3: "high"}.get(criticality or 1, "medium")
    if kind in ("spike", "parse"):
        return "medium"
    return "low"  # cost_outlook, archetype_drift
