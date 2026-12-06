from datetime import datetime, timedelta

import pytest

from pulse.writer import CounterTable, batches, row_key, validate_message

T0 = datetime(2026, 2, 1, 23, 58)


def _msg(minute, events=10, source="S-1"):
    return {"batch_id": "b", "minute": minute, "items": [
        {"tenant_id": "T-1", "source_id": source, "source_type": "dns", "events": events, "bytes": events * 9,
         "parse_errors": 0, "dropped": 0}]}


def test_row_key_is_tenant_first():
    assert row_key("T-1", "dns", "S-1", T0) == "T-1#dns#S-1#202602012358"


def test_redelivery_is_idempotent():
    t = CounterTable()
    for _ in range(3):
        t.write(_msg(T0))
    assert len(t.rows) == 1 and t.mutations == 3
    assert t.tenant_hourly()[0]["events"] == 10


def test_cmvs_aggregate_and_track_last_seen():
    t = CounterTable()
    for i in range(4):  # crosses midnight
        t.write(_msg(T0 + timedelta(minutes=i), events=5))
    t.write(_msg(T0, events=0, source="S-2"))
    daily = {(r["source_id"], r["_timestamp"].day): r for r in t.source_daily()}
    assert daily[("S-1", 1)]["last_seen"] == T0 + timedelta(minutes=1)
    assert daily[("S-1", 2)]["active_minutes"] == 2
    assert daily[("S-2", 1)]["active_minutes"] == 0
    hourly = t.tenant_hourly()
    assert hourly[0]["sources"] == 2 and sum(h["events"] for h in hourly) == 20


@pytest.mark.parametrize("bad", [{"minute": "x", "items": []}, {"minute": T0, "items": []},
                                 {"minute": T0, "items": [{"tenant_id": "T"}]},
                                 {**_msg(T0), "items": [{**_msg(T0)["items"][0], "events": -1}]}])
def test_invalid_messages_are_rejected(bad):
    with pytest.raises(ValueError):
        validate_message(bad)


def test_batches_respect_item_limit_and_cover_stream(ds):
    msgs = list(batches(ds.stream, ds.sources, max_items=50))
    assert all(len(m["items"]) <= 50 for m in msgs)
    assert sum(len(m["items"]) for m in msgs) == len(ds.stream)
    assert all(len({i["source_id"] for i in m["items"]}) >= 1 for m in msgs[:5])
