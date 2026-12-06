from datetime import date, datetime

from pulse.dispatcher import InMemoryPublisher, anomaly_insights, dedup_key, dispatch, format_card
from pulse.model import SEVERITY_RANK, LogSource, severity_for


def _row(tenant, kind, sev, **kw):
    return {"tenant_id": tenant, "kind": kind, "severity": sev, "severity_rank": SEVERITY_RANK[sev],
            "status": "new", "run_date": date(2026, 2, 1), "evidence": {}, **kw}


def test_severity_rank_not_string_order():
    assert sorted(SEVERITY_RANK, key=SEVERITY_RANK.get) == ["critical", "high", "medium", "low"]
    assert "medium" > "critical"  # why the rank exists
    assert severity_for("silent_source", criticality=4) == "critical"
    assert severity_for("archetype_drift") == "low"


def test_dispatch_selects_rank_three_or_better_most_severe_first():
    rows = [_row("T-1", "cost_outlook", "low"), _row("T-2", "spike", "medium", source_id="S-1"),
            _row("T-3", "licence_breach", "critical", breach_date=date(2026, 3, 1))]
    pub = InMemoryPublisher()
    sent = dispatch(rows, pub, set())
    assert [r["tenant_id"] for r in sent] == ["T-3", "T-2"]
    assert rows[0]["status"] == "new" and rows[1]["status"] == "sent"
    assert pub.messages[0][2]["dedup_key"] == "T-3|licence_breach|2026-03-01"


def test_dispatch_is_idempotent_on_dedup_key():
    keys: set[str] = set()
    pub = InMemoryPublisher()
    dispatch([_row("T-1", "silent_source", "high", source_id="S-1", detected_at=datetime(2026, 2, 1, 10))], pub, keys)
    again = [_row("T-1", "silent_source", "high", source_id="S-1", detected_at=datetime(2026, 2, 1, 10, 15))]
    assert dispatch(again, pub, keys) == [] and len(pub.messages) == 1
    assert again[0]["status"] == "sent"
    assert dedup_key(again[0]) == "T-1|silent_source|S-1|2026-02-01"


def test_anomaly_insights_keep_drops_only_on_detection_feeds():
    srcs = [LogSource("T-1", "S-1", "edr", 3, True, 1), LogSource("T-1", "S-2", "dns", 4, False, 1)]
    hour = datetime(2026, 2, 1, 9)
    base = {"hour": hour, "tenant_id": "T-1", "actual": 0.0, "lower_bound": 5.0, "upper_bound": 9.0,
            "anomaly_probability": 0.99}
    out = anomaly_insights([{**base, "source_id": "S-1", "kind": "drop"},
                            {**base, "source_id": "S-2", "kind": "drop"},
                            {**base, "source_id": "S-2", "kind": "spike"}], srcs)
    assert [(r["source_id"], r["kind"], r["severity"]) for r in out] == [("S-1", "drop", "high"),
                                                                        ("S-2", "spike", "medium")]


def test_format_card_mentions_projection_and_link():
    row = _row("T-9", "licence_breach", "high", breach_date=date(2026, 4, 1), gap_eps=120.0, value_at_risk=900.0,
               evidence={"renewal_date": "2026-05-01", "licensed_eps": 5000})
    card = format_card(row)
    assert "[HIGH] T-9" in card and "projected" in card and card.endswith("/tenants/T-9")
