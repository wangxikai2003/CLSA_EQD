#!/usr/bin/env python3
"""One-factor-at-a-time sweep for the HOM Research strategies.

Usage (from CLSA_EQD/):
  PYTHONPATH=backend python scripts/hom_research_sweep.py
  PYTHONPATH=backend python scripts/hom_research_sweep.py --quick
"""
from __future__ import annotations

import argparse
import copy
import json
import multiprocessing as mp
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from engine.hom_research import KURTOSIS_ID, SKEWNESS_ID  # noqa: E402
from engine.hom_research import analytics  # noqa: E402
from engine.hom_research.backtest import Backtest  # noqa: E402
from engine.hom_research.config import build_config, strategy_default, weight_methods  # noqa: E402
from engine.hom_research.data import load_market  # noqa: E402

OUT = ROOT / "data" / "exports" / "hom_research" / "sweep"
START, END = "2023-01-03", "2026-11-02"

NAV_COLS = ["date", "nav", "net_pnl", "option_mtm", "futures_mtm", "total_cost"]


def _merge(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def _deltas(near: float, deep: float) -> Dict[str, Any]:
    return {"construction": {"selection_mode": "delta", "buckets": {
        "otm_put": {"delta": near}, "otm_call": {"delta": near},
        "deep_otm_put": {"delta": deep}, "deep_otm_call": {"delta": deep}}}}


def _moneyness(near: float, deep: float) -> Dict[str, Any]:
    return {"construction": {"selection_mode": "moneyness", "buckets": {
        "otm_put": {"moneyness": 1 - near}, "otm_call": {"moneyness": 1 + near},
        "deep_otm_put": {"moneyness": 1 - deep}, "deep_otm_call": {"moneyness": 1 + deep}}}}


def cases(sid: str, start: str, end: str) -> List[Dict[str, Any]]:
    base = {"universe": "300", "start_date": start, "end_date": end}
    default = strategy_default(sid)
    dc, dv = default["construction"], default["budget"]["vega_budget_frac"]
    out: List[Dict[str, Any]] = []

    def add(factor: str, label: str, over: Dict[str, Any], portfolio: str = "actual"):
        out.append({"strategy_id": sid, "factor": factor, "label": label, "portfolio": portfolio,
                    "overrides": _merge(base, over)})

    add("base", "default", {})
    add("base", "theoretical_default", {}, "theoretical")
    for direction in ("long", "short"):
        if direction != default["direction"]:
            add("direction", direction, {"direction": direction})
            add("direction", f"theoretical_{direction}", {"direction": direction}, "theoretical")
    for uni in ("50", "1000"):
        add("universe", uni, {"universe": uni})

    for lo in (3, 10, 15):
        add("dte", f"min_dte_{lo}", {"lifecycle": {"min_dte": lo}})
    for lo, hi in ((20, 45), (40, 70)):
        add("dte", f"band_{lo}_{hi}", {"lifecycle": {"dte_bands": [{"min_dte": lo, "max_dte": hi, "share": 1.0}]}})
    add("dte", "two_bands", {"lifecycle": {"dte_bands": [
        {"min_dte": 5, "max_dte": 25, "share": 0.5}, {"min_dte": 26, "max_dte": 60, "share": 0.5}]}})
    add("dte", "n_roll_3", {"lifecycle": {"n_roll": 3, "min_dte": 7}})

    pairs = ((0.35, 0.25), (0.20, 0.10), (0.30, 0.10)) if sid == SKEWNESS_ID else ((0.25, 0.15), (0.15, 0.05), (0.30, 0.20))
    for near, deep in pairs:
        add("delta", f"delta_{near:.2f}_{deep:.2f}", _deltas(near, deep))
    for near, deep in ((0.04, 0.07), (0.06, 0.10)):
        add("moneyness", f"moneyness_{near:.2f}_{deep:.2f}", _moneyness(near, deep))
    add("structure", "atm_leg", {"construction": {"buckets": {"atm": {"enabled": True}}}})
    add("structure", "put_tilt_1.5", {"construction": {"put_weight": 1.5, "call_weight": 0.75}})
    add("structure", "missing_skip", {"construction": {"missing_strike_mode": "skip"}})

    for m in weight_methods(sid):
        if m != dc["weight_method"]:
            add("weight", m, {"construction": {"weight_method": m}})
    for mode in ("dollar_notional", "moment", "bucket_risk"):
        add("sizing", mode, {"construction": {"sizing_mode": mode}})

    for k in (0.5, 2.0):
        add("budget", f"vega_x{k}", {"budget": {"vega_budget_frac": dv * k}})
    add("risk", "risk_off", {"risk": {"enabled": False}})
    add("risk", "stress_limit_15pct", {"risk": {"max_stress_loss": 0.15}})
    add("risk", "leverage_1.5x", {"risk": {"max_short_put_leverage": 1.5}})
    add("risk", "emergency_liquidation", {"risk": {"emergency_liquidation": True, "emergency_daily_loss": 0.03,
                                                   "emergency_drawdown": 0.20}})

    add("cost", "zero_cost", {"costs": {"cost_multiplier": 0.0}})
    add("cost", "fees_only_mid", {"execution": {"mode": "mid"}})
    add("cost", "bid_ask_no_slip", {"execution": {"mode": "bid_ask"}})
    for k in (0.25, 0.5, 2.0):
        add("cost", f"cost_x{k}", {"costs": {"cost_multiplier": k}})
    add("cost", "theoretical_zero_cost", {"costs": {"cost_multiplier": 0.0}}, "theoretical")

    add("hedge", "no_hedge", {"hedge": {"enabled": False}})
    add("hedge", "unrounded_hedge", {"hedge": {"round_lots": False, "min_trade_unit": 0.0}})
    add("hedge", "half_hedge", {"hedge": {"hedge_ratio": 0.5}})
    add("cadence", "weekly_open", {"lifecycle": {"open_every_n_days": 5}})
    add("execution_lag", "next_day_fill", {"execution": {"lag_days": 1}})
    add("execution_lag", "lag_2", {"execution": {"lag_days": 2}})
    return out


_MKT: Dict[str, Any] = {}


def run_case(case: Dict[str, Any]) -> Dict[str, Any]:
    cfg = build_config(case["strategy_id"], case["overrides"])
    uni = cfg["universe"]
    if uni not in _MKT:
        _MKT[uni] = load_market(uni)
    mkt = _MKT[uni]
    t0 = time.time()
    res = Backtest(cfg, mkt, theoretical=case["portfolio"] == "theoretical", record_positions=False).run()
    block = analytics.clean(analytics.portfolio_block(res, mkt, cfg))
    cid = f"{'skew' if case['strategy_id'] == SKEWNESS_ID else 'kurt'}__{case['factor']}__{case['label']}"
    return {"id": cid, **case, "config": cfg, "summary": block, "daily": res["daily"][NAV_COLS].assign(run_id=cid),
            "runtime_sec": round(time.time() - t0, 2)}


def flat(r: Dict[str, Any]) -> Dict[str, Any]:
    s = r["summary"]
    p, a, q, t = s["performance"], s["attribution"]["accounting"], s["risk"], s["trading"]
    gross = (a["option_mtm"] or 0) + (a["futures_mtm"] or 0)
    return {
        "run_id": r["id"], "strategy_id": r["strategy_id"], "factor": r["factor"], "label": r["label"],
        "portfolio": r["portfolio"], "universe": r["config"]["universe"], "direction": r["config"]["direction"],
        "weight_method": r["config"]["construction"]["weight_method"],
        "sizing_mode": r["config"]["construction"]["sizing_mode"],
        "gross_pnl": gross, "cost": (a["fees"] or 0) + (a["spread_slippage"] or 0), "net_pnl": a["total_pnl"],
        "option_mtm": a["option_mtm"], "futures_mtm": a["futures_mtm"],
        "total_return": p["total_return"], "ann_return": p["annualized_return"], "ann_vol": p["annualized_vol"],
        "sharpe": p["sharpe"], "sortino": p["sortino"], "max_dd": p["max_drawdown"], "calmar": p["calmar"],
        "win_rate": p["win_rate"], "profit_factor": p["profit_factor"],
        "cvar_95": q["cvar_95"], "max_stress_loss": q["max_stress_loss"],
        "max_gross_notional": q["max_gross_notional"], "avg_gross_vega": s["exposure"]["average"]["gross_vega"],
        "n_vintages": t.get("n_vintages"), "avg_holding_days": t.get("avg_holding_days"),
        "avg_risk_scale": t.get("avg_risk_scale"), "runtime_sec": r["runtime_sec"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", default=START)
    ap.add_argument("--end", default=END)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--quick", action="store_true", help="run a short smoke version into sweep/quick")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    todo = cases(SKEWNESS_ID, args.start, args.end) + cases(KURTOSIS_ID, args.start, args.end)
    out = Path(args.out) if args.out else OUT
    if args.quick:
        out = out / "quick"
        todo = cases(SKEWNESS_ID, "2024-01-02", "2024-03-29")[:3] + cases(KURTOSIS_ID, "2024-01-02", "2024-03-29")[:3]
    root = OUT.parent
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".gitignore").exists():
        (root / ".gitignore").write_text("*\n")
    (out / "runs").mkdir(parents=True, exist_ok=True)

    for uni in sorted({c["overrides"]["universe"] for c in todo}):
        _MKT[uni] = load_market(uni)

    rows, navs = [], []
    ctx = mp.get_context("fork") if "fork" in mp.get_all_start_methods() else mp.get_context()
    t0 = time.time()
    with ctx.Pool(max(1, args.workers)) as pool:
        for i, r in enumerate(pool.imap(run_case, todo), 1):
            rows.append(flat(r))
            navs.append(r.pop("daily"))
            (out / "runs" / f"{r['id']}.json").write_text(json.dumps(r, ensure_ascii=False))
            f = rows[-1]
            print(f"[{i}/{len(todo)}] {r['id']}: net {f['net_pnl']/1e6:+.2f}m gross {f['gross_pnl']/1e6:+.2f}m "
                  f"sharpe {f['sharpe'] if f['sharpe'] is not None else float('nan'):+.2f}", flush=True)
    pd.DataFrame(rows).to_csv(out / "sweep_results.csv", index=False)
    (out / "sweep_results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    pd.concat(navs).to_parquet(out / "sweep_nav.parquet", index=False)
    (out / "manifest.json").write_text(json.dumps({
        "start": args.start, "end": args.end, "n_runs": len(rows), "elapsed_sec": round(time.time() - t0, 1),
        "method": "one-factor-at-a-time around each strategy default",
        "defaults": {SKEWNESS_ID: strategy_default(SKEWNESS_ID), KURTOSIS_ID: strategy_default(KURTOSIS_ID)},
    }, indent=1))
    print(f"saved {len(rows)} runs to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
