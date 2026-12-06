"""``pulse`` command line: generate, sweep, detect, forecast, backtest, breaches, ask, scorecard (all offline)."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from pulse.agent import DeterministicFinOpsAgent
from pulse.datagen import GenConfig, generate
from pulse.detect import q_detect
from pulse.dispatcher import format_card
from pulse.evaluation import breach_replay, rolling_backtest
from pulse.forecast import forecast_rows, forecast_tenant
from pulse.model import day_to_date
from pulse.runner import build_tables
from pulse.scorecard import OFFLINE_ANOMALY_THRESHOLD, forecasters, live_run, render, run_scorecard


def _cfg(a: argparse.Namespace) -> GenConfig:
    return GenConfig(seed=a.seed, n_tenants=a.tenants, days=a.days)


def cmd_generate(a) -> None:
    ds = generate(_cfg(a))
    tables = build_tables(ds)
    kinds = Counter(e.kind for e in ds.truth.events)
    print(f"tenants={len(ds.tenants)} sources={len(ds.sources)} days={ds.config.days} "
          f"stream_rows={len(ds.stream)} after_dedup={len(tables.minute_usage)}")
    print(f"labels: {dict(kinds)}; breach tenants: "
          f"{sorted(t for t, d in ds.truth.breach_day.items() if d is not None)}")
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        with open(out / "contracts.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["tenant_id", "contract_id", "licensed_eps", "tier", "price_per_eps", "renewal_date"])
            w.writerows([c.tenant_id, c.contract_id, c.licensed_eps, c.tier, c.price_per_eps, c.renewal_date]
                        for c in ds.contracts.values())
        with open(out / "daily_eps.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["day", "tenant_id", "eps_p95", "eps_avg"])
            for i, tid in enumerate(tables.daily.tenant_ids):
                w.writerows([day_to_date(d), tid, round(tables.daily.eps_p95[i, d], 1),
                             round(tables.daily.eps_avg[i, d], 1)] for d in range(ds.config.days))
        # ground truth goes to its own folder, mirroring the separate pulse_eval dataset
        (out / "pulse_eval").mkdir(exist_ok=True)
        (out / "pulse_eval" / "ground_truth.json").write_text(json.dumps({
            "archetype": ds.truth.archetype, "breach_day": ds.truth.breach_day,
            "events": [e.__dict__ for e in ds.truth.events]}, indent=1))
        print(f"wrote {out}/contracts.csv, daily_eps.csv, pulse_eval/ground_truth.json")


def cmd_detect(a) -> None:
    ds = generate(_cfg(a))
    tables = build_tables(ds)
    end_hour = ds.config.end_minute // 60
    for h in range(end_hour - a.hours, end_hour):
        for r in q_detect(tables.hourly, h, ds.config.detect_history_days * 24, a.threshold):
            print(f"{r['hour']:%Y-%m-%d %H:%M} {r['tenant_id']} {r['source_id']} {r['kind']:<5} "
                  f"actual={r['actual']:,.0f} bounds=[{r['lower_bound']:,.0f}, {r['upper_bound']:,.0f}]")


def cmd_sweep(a) -> None:
    ds = generate(_cfg(a))
    tables = build_tables(ds)
    live = live_run(ds, tables, forecasters()[a.model], a.threshold)
    for r in live.insights:
        if r["kind"] == "silent_source":
            print(f"{r['tenant_id']} {r['source_id']} last_seen={r['last_seen']} severity={r['severity']}")
    print(f"\n{len(live.alerts)} alerts dispatched to pulse-alerts; first cards:\n")
    for r in live.alerts[:3]:
        print(format_card(r), end="\n\n")


def cmd_forecast(a) -> None:
    ds = generate(_cfg(a))
    tables = build_tables(ds)
    tid = a.tenant or ds.tenant_ids[0]
    fc = forecast_tenant(tables.daily.series(tid), tid, ds.config.days, a.horizon, forecasters()[a.model])
    for row in forecast_rows(fc, ds.config.days)[:: max(1, a.horizon // 10)]:
        print(row)


def cmd_backtest(a) -> None:
    tables = build_tables(generate(_cfg(a)))
    for name, f in forecasters().items():
        r = rolling_backtest(tables.daily, f, n_bootstrap=a.bootstrap)
        for h, s in r.horizons.items():
            print(f"{name:<13} h={h:<3} WAPE={s.portfolio_wape:.3f} CI=({s.wape_ci[0]:.3f},{s.wape_ci[1]:.3f}) "
                  f"median_tenant={s.median_tenant_wape:.3f} sMAPE={s.median_smape:.3f} "
                  f"cov80={s.coverage_80:.2f} cov95={s.coverage_95:.2f}")


def cmd_breaches(a) -> None:
    ds = generate(_cfg(a))
    tables = build_tables(ds)
    r = breach_replay(ds, tables.daily, forecasters()[a.model])
    print(f"caught >= {r.min_lead}d ahead: {r.caught}/{r.total}; lead days {r.lead_days}; "
          f"false flags {r.false_flags}")


def cmd_ask(a) -> None:
    ds = generate(_cfg(a))
    live = live_run(ds, build_tables(ds), forecasters()[a.model])
    ans = DeterministicFinOpsAgent(live.read_model).answer(a.question, a.tenant)
    print(ans.text)
    print(f"\ntools: {ans.tool_calls}")


def cmd_scorecard(a) -> None:
    print(render(run_scorecard(_cfg(a), a.threshold, a.bootstrap)))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pulse", description=__doc__)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--tenants", type=int, default=GenConfig.n_tenants)
    p.add_argument("--days", type=int, default=GenConfig.days)
    p.add_argument("--threshold", type=float, default=OFFLINE_ANOMALY_THRESHOLD)
    p.add_argument("--model", default="ets-offline", choices=sorted(forecasters()))
    p.add_argument("--bootstrap", type=int, default=1000)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("generate").add_argument("--out", help="write CSV/JSON extracts here")
    sub.add_parser("detect").add_argument("--hours", type=int, default=24)
    sub.add_parser("sweep")
    fp = sub.add_parser("forecast")
    fp.add_argument("--tenant")
    fp.add_argument("--horizon", type=int, default=90)
    sub.add_parser("backtest")
    sub.add_parser("breaches")
    ap = sub.add_parser("ask")
    ap.add_argument("question")
    ap.add_argument("--tenant")
    sub.add_parser("scorecard")
    a = p.parse_args(argv)
    globals()[f"cmd_{a.cmd}"](a)


if __name__ == "__main__":
    main()
