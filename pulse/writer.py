"""Counter writer and Bigtable ``eps_counters`` with its two CMVs, emulated in memory (design §8.3, §8.4, §9.2).

The writer does one SetCell per source-minute with an explicit timestamp, so a redelivered message
overwrites the same cells with the same values. The CMV methods aggregate exactly what the SQL in
``sql/bigtable/`` declares (``tenant_hourly``, ``source_daily`` with ``last_seen``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import numpy as np

from pulse.model import LogSource, minute_to_dt
from pulse.pipeline import COUNTERS, MinuteStream

MAX_ITEMS = 500
ITEM_FIELDS = ("tenant_id", "source_id", "source_type", *COUNTERS)


def row_key(tenant_id: str, source_type: str, source_id: str, minute: datetime) -> str:
    """``tenant_id#source_type#source_id#yyyyMMddHHmm`` - tenant first, one tenant-source contiguous."""
    return f"{tenant_id}#{source_type}#{source_id}#{minute:%Y%m%d%H%M}"


def validate_message(msg: dict) -> None:
    """Schema check the writer applies before any mutation (a failure is a non-2xx, so Pub/Sub retries)."""
    if not isinstance(msg.get("minute"), datetime) or not isinstance(msg.get("items"), list):
        raise ValueError("message needs a datetime 'minute' and an 'items' list")
    if not 0 < len(msg["items"]) <= MAX_ITEMS:
        raise ValueError(f"items must hold 1..{MAX_ITEMS} entries")
    for item in msg["items"]:
        missing = [f for f in ITEM_FIELDS if f not in item]
        if missing:
            raise ValueError(f"item missing {missing}")
        if any(int(item[c]) < 0 for c in COUNTERS):
            raise ValueError("counters must be non-negative")


class CounterTable:
    """In-memory ``eps_counters``: family ``c`` (counters as decimal strings) and ``k`` (key parts)."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.mutations = 0

    def write(self, msg: dict) -> int:
        validate_message(msg)
        ts = msg["minute"]
        for it in msg["items"]:
            key = row_key(it["tenant_id"], it["source_type"], it["source_id"], ts)
            self.rows[key] = {"_timestamp": ts,
                              "c": {c: str(int(it[c])) for c in COUNTERS},
                              "k": {f: it[f] for f in ("tenant_id", "source_type", "source_id")}}
            self.mutations += 1
        return len(msg["items"])

    def tenant_hourly(self) -> list[dict]:
        """CMV tenant_hourly: GROUP BY tenant_id, TIMESTAMP_TRUNC(_timestamp, HOUR)."""
        agg: dict[tuple, dict] = {}
        for r in self.rows.values():
            hour = r["_timestamp"].replace(minute=0, second=0, microsecond=0)
            a = agg.setdefault((r["k"]["tenant_id"], hour), {**dict.fromkeys(COUNTERS, 0), "sources": set()})
            for c in COUNTERS:
                a[c] += int(r["c"][c])
            a["sources"].add(r["k"]["source_id"])  # HLL_COUNT.INIT in the CMV
        return [{"tenant_id": t, "_timestamp": h, **{c: a[c] for c in COUNTERS}, "sources": len(a["sources"])}
                for (t, h), a in sorted(agg.items())]

    def source_daily(self) -> list[dict]:
        """CMV source_daily: per tenant_id, source_id, day with last_seen and active minutes."""
        agg: dict[tuple, dict] = {}
        for r in self.rows.values():
            day = r["_timestamp"].replace(hour=0, minute=0, second=0, microsecond=0)
            a = agg.setdefault((r["k"]["tenant_id"], r["k"]["source_id"], day),
                               {"events": 0, "last_seen": r["_timestamp"], "active_minutes": 0})
            a["events"] += int(r["c"]["events"])
            a["last_seen"] = max(a["last_seen"], r["_timestamp"])
            a["active_minutes"] += int(r["c"]["events"]) > 0
        return [{"tenant_id": t, "source_id": s, "_timestamp": d, **a} for (t, s, d), a in sorted(agg.items())]


def batches(stream: MinuteStream, sources: list[LogSource], max_items: int = MAX_ITEMS) -> Iterator[dict]:
    """Group stream rows into ``ingest-metrics`` messages: one minute per message, <= max_items items."""
    by_key = {(s.tenant_id, s.source_id): s for s in sources}
    order = np.argsort(stream.minute, kind="stable")
    minutes = stream.minute[order]
    bounds = np.flatnonzero(np.diff(minutes)) + 1
    for n, chunk in enumerate(np.split(order, bounds)):
        if chunk.size == 0:
            continue
        ts = minute_to_dt(int(stream.minute[chunk[0]]))
        for j in range(0, chunk.size, max_items):
            items = []
            for i in chunk[j:j + max_items]:
                tid, sid = stream.catalog[stream.source_idx[i]]
                items.append({"tenant_id": tid, "source_id": sid, "source_type": by_key[(tid, sid)].source_type,
                              **{c: int(getattr(stream, c)[i]) for c in COUNTERS}})
            yield {"batch_id": f"b-{n:06d}-{j // max_items}", "minute": ts, "schema_version": "1", "items": items}
