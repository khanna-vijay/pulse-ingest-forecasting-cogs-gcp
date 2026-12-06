from dataclasses import replace
from datetime import timedelta

import pytest

from pulse.agent import (
    DeterministicFinOpsAgent,
    GenAIFinOpsAgent,
    get_forecast,
    licence_exposure,
    numbers_grounded,
    silent_sources,
)
from pulse.exposure import daily_insights
from pulse.model import day_to_date
from pulse.scorecard import forecasters, live_run


@pytest.fixture(scope="module")
def live(ds, tables):
    state = live_run(ds, tables, forecasters()["ets-offline"])
    # Guarantee one renewal at risk: tighten the first tenant's licence below its 30-day forecast.
    rm = state.read_model
    tid = rm.daily.tenant_ids[0]
    fc = rm.forecasts[tid]
    rm.contracts = {**rm.contracts, tid: replace(rm.contracts[tid], licensed_eps=int(fc.value[30]),
                                                 renewal_date=day_to_date(rm.run_day) + timedelta(days=80))}
    rm.insights = [r for r in rm.insights if r["tenant_id"] != tid]
    rm.insights += daily_insights({tid: fc}, rm.contracts, rm.run_day)
    return state


def test_tools_return_status_and_data(live):
    rm = live.read_model
    tid = rm.daily.tenant_ids[0]
    out = get_forecast(rm, tid, horizon_days=500)
    assert out["status"] == "ok" and out["data"]["horizon_days"] == 90
    assert out["data"]["lower_95_end"] <= out["data"]["forecast_end"] <= out["data"]["upper_95_end"]
    assert get_forecast(rm, "T-9999")["status"] == "error"
    assert silent_sources(rm, hours=500)["data"]["hours"] == 72


def test_licence_exposure_never_exposes_price(live):
    rows = licence_exposure(live.read_model, top_n=50)["data"]
    assert rows, "expected at least one projected breach in the synthetic portfolio"
    assert all("price_per_eps" not in r for r in rows)
    assert [r["breach_date"] for r in rows] == sorted(r["breach_date"] for r in rows)


def test_deterministic_agent_quotes_only_tool_numbers(live):
    agent = DeterministicFinOpsAgent(live.read_model)
    tid = licence_exposure(live.read_model)["data"][0]["tenant_id"]
    ans = agent.answer("Why is this tenant breaching and what should we offer at renewal?", tid)
    assert {"licence_exposure", "get_forecast", "archetype_summary"} <= set(ans.tool_calls)
    assert "projected" in ans.text and "95% interval" in ans.text
    assert "decided by" in ans.text and "$" not in ans.text
    assert numbers_grounded(ans)


def test_grounding_check_catches_invented_numbers(live):
    ans = DeterministicFinOpsAgent(live.read_model).answer("Which sources are silent?")
    ans.text += " Roughly 12345 EPS are at risk."
    assert not numbers_grounded(ans)


def test_genai_agent_requires_explicit_opt_in(live, monkeypatch):
    monkeypatch.delenv("PULSE_GENAI_ENABLED", raising=False)
    with pytest.raises(RuntimeError):
        GenAIFinOpsAgent(live.read_model)
