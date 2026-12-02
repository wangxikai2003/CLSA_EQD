#!/usr/bin/env python3
"""Rebuild event panel + dashboard_payload.json from local research data."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from earnings_term_structure.earnings_vrp_backtest import (
    EarningsBacktestEngine,
    generate_vrp_report,
    is_inverted_ok_status,
)

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PUBLIC = ROOT.parent.parent / "public" / "event-driven"


def _json_safe(obj):
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if not np.isfinite(v) else v
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.isoformat()
    if isinstance(obj, pd.Timestamp):
        return obj.date().isoformat()
    if hasattr(obj, "isoformat"):
        try:
            return obj.isoformat()
        except Exception:
            return str(obj)
    return obj


def main() -> None:
    events = pd.read_parquet(DATA / "events_df_wrds_overlap.parquet")
    prices = pd.read_parquet(DATA / "stock_prices_df.parquet")
    options = pd.read_parquet(DATA / "options_df.parquet")
    rates = pd.read_parquet(DATA / "rates_df.parquet")

    engine = EarningsBacktestEngine()
    print("Running backtest…", flush=True)
    panel = engine.run(options, events, prices, rates)
    print(f"Panel rows={len(panel)}", flush=True)

    # Normalize date-like object columns for parquet/csv/json.
    for c in panel.columns:
        sample = panel[c].dropna().head(1)
        if len(sample) and hasattr(sample.iloc[0], "isoformat"):
            panel[c] = panel[c].map(lambda x: x.isoformat() if hasattr(x, "isoformat") else x)
        elif panel[c].dtype == object:
            panel[c] = panel[c].astype(str).replace({"NaT": None, "nan": None, "None": None})

    panel.to_csv(DATA / "event_panel.csv", index=False)
    try:
        panel.to_parquet(DATA / "event_panel.parquet", index=False, engine="pyarrow")
    except Exception as exc:
        print(f"parquet write skipped: {exc}", flush=True)

    report = generate_vrp_report(panel, inverted_only=True)
    inv = panel["wls_status"].map(is_inverted_ok_status)
    summary_rows = []
    for ticker, g in panel.groupby("ticker"):
        gi = g.loc[inv.reindex(g.index).fillna(False)]
        summary_rows.append(
            {
                "ticker": ticker,
                "n_events": int(len(g)),
                "n_ok": int(len(gi)),
                "mean_implied_earning_move": float(gi["implied_earning_move"].mean()) if len(gi) else None,
                "mean_realised_earning_move": float(gi["realised_earning_move"].mean()) if len(gi) else None,
                "mean_earning_risk_premium": float(gi["earning_risk_premium"].mean()) if len(gi) else None,
                "win_rate": float((gi["earning_risk_premium"] > 0).mean()) if len(gi) else None,
                "mean_background_vol": float(gi["background_vol"].mean()) if len(gi) else None,
                "mean_r2": float(gi["r_squared"].mean()) if len(gi) else None,
                "std_std_move": float(gi["std_move"].std(ddof=1)) if len(gi) > 1 else None,
            }
        )
    summary = pd.DataFrame(summary_rows).sort_values("ticker")
    summary.to_parquet(DATA / "ticker_summary.parquet", index=False)

    algorithms = {
        "implied_earning_move": (
            "Bounded WLS: σ²_ATM(T)=α+β(D/T_eff); IE=√max(β,0). "
            "Bounds α≥0.05² (annualized), β≥0. D=1 if expiry close (16:00 ET) > earnings timestamp "
            "(BMO 09:30 ET / AMC 16:00 ET). T_eff = NYSE weights / 344.55."
        ),
        "realised_earning_move": (
            "RE = |ln(adj_close_t1/adj_close_t0)|. "
            "AMC: t0=EAD, t1=next session; BMO: t0=prev session, t1=EAD."
        ),
        "realised_idio_move": (
            "|r − β_SPY·r_SPY|; β_SPY = 60-day OLS vs SPY ending at t0."
        ),
        "earning_risk_premium": "ERP = IE − RE (positive ⇒ ex-ante rich / short-vol favorable).",
        "background_vol": "BgVol = √max(α,0); α is annualized background variance (WLS intercept).",
        "surprise_ratio": "RE / IE; NaN if IE ≤ 1e-6 (non-inverted).",
        "std_move": (
            "r / √(IE² + max(α,0)·ΔT_eff(t0,t1)); ΔT_eff is effective variance time "
            "from t0 close to t1 close (not /252)."
        ),
        "win_rate": "P(ERP > 0) among inverted OK events.",
    }

    # serialize panel rows
    panel_out = panel.copy()
    for c in panel_out.columns:
        if np.issubdtype(panel_out[c].dtype, np.datetime64) or str(panel_out[c].dtype) == "object":
            panel_out[c] = panel_out[c].astype(str)
    records = json.loads(panel_out.to_json(orient="records", date_format="iso"))

    payload = {
        "generated_at": datetime.now().isoformat(),
        "universe_note": (
            "NDX30 research universe; WRDS option-window overlap has 29 names "
            "(SPCX missing events in window). Active model: ATM Bounded WLS."
        ),
        "model": {
            "active": "ATM Bounded WLS",
            "extractor": "ATMInterpolatedExtractor",
            "stripper": "DubinskyBoundedWLSStripper",
            "coming_soon": ["SVI Wing-Adjusted", "ORATS Power-Law Curve"],
        },
        "n_tickers": int(panel["ticker"].nunique()),
        "n_events": int(len(panel)),
        "report": _json_safe(report),
        "ticker_summary": _json_safe(summary.to_dict(orient="records")),
        "panel": _json_safe(records),
        "algorithms": algorithms,
    }

    DATA.mkdir(parents=True, exist_ok=True)
    PUBLIC.mkdir(parents=True, exist_ok=True)
    out_data = DATA / "dashboard_payload.json"
    out_pub = PUBLIC / "dashboard_payload.json"
    text = json.dumps(payload, allow_nan=False)
    out_data.write_text(text)
    out_pub.write_text(text)
    print(
        f"Wrote {out_data} and {out_pub}: "
        f"{payload['n_events']} events / {payload['n_tickers']} tickers; "
        f"inverted n={report['full_sample']['n']}"
    )


if __name__ == "__main__":
    main()
