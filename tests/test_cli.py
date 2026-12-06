import json

from pulse.cli import main
from pulse.scorecard import render, run_scorecard

from .conftest import SMALL


def test_scorecard_end_to_end():
    sc = run_scorecard(SMALL, n_bootstrap=200)
    ids = [c.id for c in sc.criteria]
    assert ids == ["S1", "S2", "S3", "S4", "S5", "S6", "A1", "S8"]
    assert sc.model in {"ets-offline", "snaive-drift"}
    by_id = {c.id: c for c in sc.criteria}
    assert by_id["S1"].passed and by_id["S8"].passed
    assert all(a["severity_rank"] <= 3 for a in sc.live.alerts)
    assert "Pulse offline scorecard" in render(sc)


def test_generate_writes_ground_truth_separately(tmp_path, capsys):
    main(["--seed", "3", "--tenants", "6", "--days", "300", "generate", "--out", str(tmp_path)])
    assert "tenants=6" in capsys.readouterr().out
    assert (tmp_path / "contracts.csv").read_text().startswith("tenant_id,contract_id,licensed_eps")
    header = (tmp_path / "daily_eps.csv").read_text().splitlines()[0]
    assert "archetype" not in header
    gt = json.loads((tmp_path / "pulse_eval" / "ground_truth.json").read_text())
    assert set(gt) == {"archetype", "breach_day", "events"}
