"""FinOps agent: typed read-only tools over the Pulse tables, plus two agent implementations (design §8.9).

* ``DeterministicFinOpsAgent`` - template answers; every number is copied from a tool output. Used by
  tests, the CLI and ``DEMO_OFFLINE=1``.
* ``GenAIFinOpsAgent`` - phrases the same tool outputs with Gemini through ``google-genai``. Only built
  when ``PULSE_GENAI_ENABLED=1`` and a project is configured; it never computes numbers itself.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Protocol

from pulse.forecast import TenantForecast
from pulse.model import Contract, day_to_date
from pulse.pipeline import DailyEps

INSTRUCTIONS = ("Quote numbers only from tool outputs. Always show the interval and the word 'projected' for "
                "future values. Never recommend a price; suggest the next tier and say who decides.")
NEXT_TIER = {"standard": "professional", "professional": "enterprise", "enterprise": "enterprise (custom)"}


@dataclass
class ReadModel:
    """What the agent may read: pre-computed tables only (no ground truth, no price_per_eps)."""

    run_day: int
    daily: DailyEps
    forecasts: dict[str, TenantForecast]
    contracts: dict[str, Contract]
    insights: list[dict]
    clusters: dict[str, dict] = field(default_factory=dict)


def _ok(data) -> dict:
    return {"status": "ok", "data": data}


def _err(msg: str) -> dict:
    return {"status": "error", "data": {"message": msg}}


def get_forecast(rm: ReadModel, tenant_id: str, horizon_days: int = 90) -> dict:
    fc = rm.forecasts.get(tenant_id)
    if fc is None:
        return _err(f"unknown tenant {tenant_id}")
    h = max(1, min(int(horizon_days), 90, fc.value.size))
    i = rm.daily.tenant_ids.index(tenant_id)
    last = rm.daily.eps_p95[i, rm.run_day - 90:rm.run_day]
    return _ok({"tenant_id": tenant_id, "model": fc.model, "run_date": str(day_to_date(rm.run_day)),
                "actual_p95_last_day": round(float(last[-1]), 1),
                "actual_p95_max_90d": round(float(last.max()), 1), "horizon_days": h,
                "forecast_end": round(float(fc.value[h - 1]), 1),
                "lower_95_end": round(float(fc.lower[0.95][h - 1]), 1),
                "upper_95_end": round(float(fc.upper[0.95][h - 1]), 1),
                "lower_80_end": round(float(fc.lower[0.8][h - 1]), 1),
                "upper_80_end": round(float(fc.upper[0.8][h - 1]), 1)})


def licence_exposure(rm: ReadModel, tenant_id: str | None = None, top_n: int = 5) -> dict:
    """Terms via the finops_reader role (no price_per_eps) joined with pre-computed breach insights."""
    rows = []
    for r in rm.insights:
        if r["kind"] != "licence_breach" or (tenant_id and r["tenant_id"] != tenant_id):
            continue
        c = rm.contracts[r["tenant_id"]]
        rows.append({"tenant_id": c.tenant_id, "licensed_eps": c.licensed_eps, "tier": c.tier,
                     "renewal_date": str(c.renewal_date), "breach_date": str(r["breach_date"]),
                     "expected": r["evidence"]["expected"], "gap_eps": r["gap_eps"],
                     "value_at_risk": r["value_at_risk"], "severity": r["severity"]})
    rows.sort(key=lambda x: x["breach_date"])
    return _ok(rows if tenant_id else rows[:top_n])


def silent_sources(rm: ReadModel, tenant_id: str | None = None, hours: int = 72) -> dict:
    hours = min(int(hours), 72)
    rows = [{"tenant_id": r["tenant_id"], "source_id": r["source_id"], "kind": r["kind"],
             "criticality": r["evidence"].get("criticality"), "severity": r["severity"],
             "last_seen": r["evidence"].get("last_seen")}
            for r in rm.insights if r["kind"] in ("silent_source", "drop")
            and (tenant_id is None or r["tenant_id"] == tenant_id)]
    return _ok({"hours": hours, "count": len(rows), "sources": rows})


def archetype_summary(rm: ReadModel, tenant_id: str) -> dict:
    c = rm.clusters.get(tenant_id)
    return _ok({"tenant_id": tenant_id, **c}) if c else _err(f"no cluster assignment for {tenant_id}")


TOOLS = {"get_forecast": get_forecast, "licence_exposure": licence_exposure,
         "silent_sources": silent_sources, "archetype_summary": archetype_summary}


@dataclass
class AgentAnswer:
    text: str
    tool_calls: list[str]
    tool_outputs: list[dict]


class FinOpsAgent(Protocol):
    def answer(self, question: str, tenant_id: str | None = None) -> AgentAnswer: ...


def _call_tools(rm: ReadModel, question: str, tenant_id: str | None) -> tuple[list[str], list[dict]]:
    q = question.lower()
    calls: list[tuple[str, dict]] = []
    if any(w in q for w in ("silent", "coverage", "quiet", "blind")):
        calls.append(("silent_sources", {"tenant_id": tenant_id}))
    if any(w in q for w in ("breach", "renewal", "licen", "overage")):
        calls.append(("licence_exposure", {"tenant_id": tenant_id}))
    if tenant_id and not calls or tenant_id and any(w in q for w in ("why", "forecast", "cost", "breach")):
        calls += [("get_forecast", {"tenant_id": tenant_id}), ("archetype_summary", {"tenant_id": tenant_id})]
    outputs = [TOOLS[name](rm, **args) for name, args in calls]
    return [name for name, _ in calls], outputs


class DeterministicFinOpsAgent:
    def __init__(self, rm: ReadModel) -> None:
        self.rm = rm

    def answer(self, question: str, tenant_id: str | None = None) -> AgentAnswer:
        names, outs = _call_tools(self.rm, question, tenant_id)
        lines = []
        for name, out in zip(names, outs, strict=True):
            d = out["data"]
            if out["status"] != "ok":
                lines.append(f"{name}: {d['message']}.")
            elif name == "licence_exposure":
                if not d:
                    lines.append("No projected licence breach before renewal.")
                for r in d:
                    lines.append(
                        f"{r['tenant_id']} {'is projected to' if r['expected'] else 'may (95% upper bound)'} "
                        f"exceed {r['licensed_eps']} licensed EPS on "
                        f"{r['breach_date']}, before renewal on {r['renewal_date']}; "
                        f"{'projected' if r['expected'] else 'upper-bound'} gap {r['gap_eps']} "
                        f"EPS, value at risk {r['value_at_risk']} ({r['severity']}). Next tier to discuss: "
                        f"{NEXT_TIER[r['tier']]}; pricing is decided by the account owner and finance.")
            elif name == "get_forecast":
                lines.append(
                    f"{d['tenant_id']} p95 EPS was {d['actual_p95_last_day']} on the last day; projected "
                    f"{d['forecast_end']} in {d['horizon_days']} days (95% interval {d['lower_95_end']} to "
                    f"{d['upper_95_end']}), model {d['model']}, run {d['run_date']}.")
            elif name == "archetype_summary":
                lines.append(f"Archetype: {d['archetype']} (distance {d['distance']}).")
            elif name == "silent_sources":
                srcs = d["sources"]
                lines.append(f"{d['count']} silent or dropping sources in the last {d['hours']} hours"
                             + (": " + ", ".join(f"{s['source_id']} ({s['severity']})" for s in srcs[:5]) if srcs
                                else "."))
        return AgentAnswer(" ".join(lines) or "I can answer forecast, licence and coverage questions.", names, outs)


_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def numbers_grounded(ans: AgentAnswer) -> bool:
    """Exact-match check: every number in the answer text appears verbatim in a tool output."""
    blob = json.dumps(ans.tool_outputs)
    allowed = set(_NUM.findall(blob)) | {"95", "80"}
    return all(n in allowed for n in _NUM.findall(ans.text))


class GenAIFinOpsAgent:
    """Gemini phrasing over the same tool outputs. Requires PULSE_GENAI_ENABLED=1 and a project."""

    def __init__(self, rm: ReadModel) -> None:
        if os.environ.get("PULSE_GENAI_ENABLED") != "1":
            raise RuntimeError("set PULSE_GENAI_ENABLED=1 to use the google-genai agent")
        project = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("PROJECT_ID")
        if not project or project.startswith("$"):
            raise RuntimeError("set GOOGLE_CLOUD_PROJECT (or PROJECT_ID)")
        from google import genai  # optional dependency: pip install -e .[genai]

        self.rm = rm
        self.model = os.environ.get("PULSE_GENAI_MODEL", "gemini-3.8-flash")
        self.client = genai.Client(vertexai=True, project=project,
                                   location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"))

    def answer(self, question: str, tenant_id: str | None = None) -> AgentAnswer:
        names, outs = _call_tools(self.rm, question, tenant_id)
        prompt = (f"{INSTRUCTIONS}\n\nQuestion: {question}\n\nTool outputs (JSON):\n"
                  + json.dumps(dict(zip(names, outs, strict=True)), default=str))
        resp = self.client.models.generate_content(model=self.model, contents=prompt)
        return AgentAnswer(resp.text or "", names, outs)

