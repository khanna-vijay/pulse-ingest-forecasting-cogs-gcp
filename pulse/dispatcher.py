"""Alert dispatcher and notifier formatting (design §8.7).

Selection uses the integer ``severity_rank`` (critical = 1 ... low = 4), never the label: compared as
strings, 'medium' > 'high' > 'critical'.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from pulse.model import ALERT_MAX_RANK, SEVERITY_RANK, LogSource, severity_for

TOPIC = "pulse-alerts"


class Publisher(Protocol):
    def publish(self, topic: str, data: bytes, **attributes: str) -> str: ...


@dataclass
class InMemoryPublisher:
    messages: list[tuple[str, dict, dict]] = field(default_factory=list)

    def publish(self, topic: str, data: bytes, **attributes: str) -> str:
        self.messages.append((topic, json.loads(data), attributes))
        return str(len(self.messages))


def dedup_key(row: dict) -> str:
    """``tenant_id|kind|breach_date`` for breaches, ``tenant_id|kind|source_id|day`` otherwise."""
    if row.get("breach_date"):
        return f"{row['tenant_id']}|{row['kind']}|{row['breach_date']}"
    day = row.get("detected_at", row.get("run_date"))
    day = day.date() if isinstance(day, datetime) else day
    return f"{row['tenant_id']}|{row['kind']}|{row.get('source_id', '')}|{day}"


def _json_default(o):
    return o.isoformat() if isinstance(o, date | datetime) else str(o)


def dispatch(insights: Iterable[dict], publisher: Publisher, sent_keys: set[str],
             max_rank: int = ALERT_MAX_RANK, topic: str = TOPIC) -> list[dict]:
    """Publish new rows with severity_rank <= max_rank, most severe first; mark them sent."""
    sent = []
    for row in sorted(insights, key=lambda r: (r["severity_rank"], r["tenant_id"])):
        if row.get("status") != "new" or row["severity_rank"] > max_rank:
            continue
        key = dedup_key(row)
        if key not in sent_keys:
            publisher.publish(topic, json.dumps(row, default=_json_default).encode(), dedup_key=key)
            sent_keys.add(key)
            sent.append(row)
        row["status"] = "sent"
    return sent


def anomaly_insights(anomalies: Sequence[dict], sources: Sequence[LogSource]) -> list[dict]:
    """spike / parse / drop rows from pulse.anomalies; drops only on sources that feed detections."""
    by_key = {(s.tenant_id, s.source_id): s for s in sources}
    out = []
    for a in anomalies:
        src = by_key[(a["tenant_id"], a["source_id"])]
        if a["kind"] == "drop" and not src.feeds_detections:
            continue
        sev = severity_for(a["kind"], criticality=src.criticality)
        out.append({"run_date": a["hour"].date(), "tenant_id": a["tenant_id"], "kind": a["kind"],
                    "source_id": a["source_id"], "detected_at": a["hour"], "breach_date": None,
                    "severity": sev, "severity_rank": SEVERITY_RANK[sev], "status": "new",
                    "evidence": {k: a[k] for k in ("actual", "lower_bound", "upper_bound", "anomaly_probability")}})
    return out


def format_card(row: dict, dashboard_url: str = "https://pulse-console.example.internal") -> str:
    """Plain-text chat card used by the notifier."""
    head = f"[{row['severity'].upper()}] {row['tenant_id']} - {row['kind'].replace('_', ' ')}"
    ev = row.get("evidence", {})
    if row["kind"] == "licence_breach":
        body = (f"Projected breach on {row['breach_date']} (renewal {ev.get('renewal_date')}); "
                f"gap {row['gap_eps']:,.0f} EPS over licensed {ev.get('licensed_eps'):,}; "
                f"value at risk ${row['value_at_risk']:,.0f} (projected).")
    elif row["kind"] == "silent_source":
        body = f"Source {row['source_id']} silent since {ev.get('last_seen') or 'unknown'}."
    else:
        body = (f"Source {row.get('source_id')}: actual {ev.get('actual', 0):,.0f} outside "
                f"[{ev.get('lower_bound', 0):,.0f}, {ev.get('upper_bound', 0):,.0f}].")
    return f"{head}\n{body}\n{dashboard_url}/tenants/{row['tenant_id']}"
