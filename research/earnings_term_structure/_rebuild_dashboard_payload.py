#!/usr/bin/env python3
"""Rebuild dual-mode event panels + dashboard_payload.json from local research data."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from earnings_term_structure.earnings_vrp_backtest import (
    EarningsBacktestEngine,
    generate_vrp_report,
    is_inverted_ok_status,
)
from earnings_term_structure.interfaces import (
    ORATSPowerLawMultiEventStripper,
    RuleBased5xVolStripper,
)

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PUBLIC = ROOT.parent.parent / "public" / "event-driven"


def _json_safe(obj: Any) -> Any:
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
    if hasattr(obj, "isoformat"):
        try:
            return obj.isoformat()
        except Exception:
            return str(obj)
    return obj


def _normalize_panel_dates(panel: pd.DataFrame) -> pd.DataFrame:
    out = panel.copy()
    for c in out.columns:
        sample = out[c].dropna().head(1)
        if len(sample) and hasattr(sample.iloc[0], "isoformat"):
            out[c] = out[c].map(lambda x: x.isoformat() if hasattr(x, "isoformat") else x)
        elif out[c].dtype == object:
            # Keep list/dict diagnostics as-is for JSON; stringify only scalars.
            def _cell(x: Any) -> Any:
                if isinstance(x, (list, dict)):
                    return x
                if x is None or (isinstance(x, float) and not np.isfinite(x)):
                    return None
                s = str(x)
                return None if s in {"NaT", "nan", "None"} else x

            out[c] = out[c].map(_cell)
    return out


def _ticker_summary(panel: pd.DataFrame) -> pd.DataFrame:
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
    return pd.DataFrame(summary_rows).sort_values("ticker")


def _algorithms_orats() -> dict[str, str]:
    return {
        "model": (
            "ORATS Multi-Event: σ²_ATM(T)=α_∞ + γ·T_eff^{-0.5} + (1/T_eff)·Σ_m D_m·β_m. "
            "Bounded ridge WLS; α_∞≥0.05²; β_m≥0; κ=0.5 fixed."
        ),
        "implied_earning_move": "IE = √max(β_1, 0) — front-event jump std (non-annualized).",
        "background_vol": "BgVol = √max(α_∞ + γ·t_front^{-0.5}, 0.05²) — local front-end annualized background vol.",
        "realised_earning_move": (
            "RE = |ln(adj_close_t1/adj_close_t0)|. "
            "AMC: t0=EAD, t1=next session; BMO: t0=prev session, t1=EAD."
        ),
        "earning_risk_premium": "ERP = IE − RE (positive ⇒ ex-ante rich / short-vol favorable).",
        "std_move": "r / √(IE² + max(α_bg,0)·ΔT_eff(t0,t1)).",
        "win_rate": "P(ERP > 0) among inverted OK / OK_LOW_DOF events.",
        "ie_trajectory": (
            "Pre-event IE evolution: re-strip on each of the last 21 trading sessions "
            "through t0 using only that day's option quotes + spot (offset −21…0). "
            "UI defaults to 1M (21) with selectable 1W/2W/1M windows."
        ),
    }


def _algorithms_rule5x() -> dict[str, str]:
    return {
        "model": (
            "Rule-Based 5×: s₁²T₁ = s₀²T₀ + s²(T₁−T₀−1/365) + (5s)²(1/365); "
            "T = calendar days/365; IE = 5s/√365."
        ),
        "implied_earning_move": "IE = event_vol_5s = 5 · s_daily_1d (single-day event move).",
        "background_vol": "BgVol = s_annual = √s² from the T0/T1 variance bridge.",
        "realised_earning_move": (
            "RE = |ln(adj_close_t1/adj_close_t0)|. "
            "AMC: t0=EAD, t1=next session; BMO: t0=prev session, t1=EAD."
        ),
        "earning_risk_premium": "ERP = IE − RE.",
        "std_move": "r / √(IE² + max(α_bg,0)·ΔT_eff(t0,t1)).",
        "win_rate": "P(ERP > 0) among OK_RULE_5X events.",
        "ie_trajectory": (
            "Pre-event IE evolution: re-strip Rule-5× on each of the last 21 trading "
            "sessions through t0 (offset −21…0); AMC may use synthetic T0 on late days. "
            "UI defaults to 1M (21) with selectable 1W/2W/1M windows."
        ),
    }


def _panel_records(panel: pd.DataFrame) -> list[dict[str, Any]]:
    # JSON via pandas then sanitize nested structures.
    raw = json.loads(panel.to_json(orient="records", date_format="iso", default_handler=str))
    return _json_safe(raw)


def _run_mode(name: str, stripper: Any, events: pd.DataFrame, prices: pd.DataFrame, options: pd.DataFrame, rates: pd.DataFrame) -> dict[str, Any]:
    print(f"Running backtest [{name}]…", flush=True)
    engine = EarningsBacktestEngine(stripper=stripper)
    # Per-ticker option slices keep peak RAM bounded (full OPRA frame × trajectory OOMs).
    events = events.copy()
    events["ticker"] = events["ticker"].astype(str).str.upper()
    options = options.copy()
    options["ticker"] = options["ticker"].astype(str).str.upper()
    tickers = sorted(events["ticker"].unique().tolist())
    chunks: list[pd.DataFrame] = []
    for i, tkr in enumerate(tickers, start=1):
        ev_t = events.loc[events["ticker"] == tkr]
        opt_t = options.loc[options["ticker"] == tkr]
        print(f"  [{name}] {i}/{len(tickers)} {tkr} events={len(ev_t)} opt_rows={len(opt_t)}", flush=True)
        chunk = engine.run(opt_t, ev_t, prices, rates)
        chunks.append(chunk)
    panel = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame()
    print(f"  rows={len(panel)}", flush=True)
    panel = _normalize_panel_dates(panel)

    csv_name = f"event_panel_{name}.csv"
    # Drop nested cols for CSV flatness.
    flat = panel.copy()
    for c in list(flat.columns):
        if flat[c].map(lambda x: isinstance(x, (list, dict))).any():
            flat[c] = flat[c].map(lambda x: json.dumps(x) if isinstance(x, (list, dict)) else x)
    flat.to_csv(DATA / csv_name, index=False)

    report = generate_vrp_report(panel, inverted_only=True)
    summary = _ticker_summary(panel)
    if name == "orats":
        label = "ORATS Multi-Event Power-Law"
        description = "σ²_ATM(T) = α_∞ + γ·T^(-0.5) + (1/T)·Σ D_m·β_m (Bounded Ridge WLS)"
        algorithms = _algorithms_orats()
        stripper_name = "ORATSPowerLawMultiEventStripper"
    else:
        label = "Rule-Based (Event Vol = 5× Daily Vol)"
        description = "s₁²T₁ = s₀²T₀ + s²(T₁ - T₀ - 1/365) + (5s)²(1/365); IE = 5s/√365"
        algorithms = _algorithms_rule5x()
        stripper_name = "RuleBased5xVolStripper"

    return {
        "label": label,
        "description": description,
        "stripper": stripper_name,
        "n_tickers": int(panel["ticker"].nunique()) if len(panel) else 0,
        "n_events": int(len(panel)),
        "report": _json_safe(report),
        "ticker_summary": _json_safe(summary.to_dict(orient="records")),
        "panel": _panel_records(panel),
        "algorithms": algorithms,
    }


def main() -> None:
    events = pd.read_parquet(DATA / "events_df_wrds_overlap.parquet")
    prices = pd.read_parquet(DATA / "stock_prices_df.parquet")
    options = pd.read_parquet(DATA / "options_df.parquet")
    rates = pd.read_parquet(DATA / "rates_df.parquet")

    mode_orats = _run_mode("orats", ORATSPowerLawMultiEventStripper(), events, prices, options, rates)
    mode_rule = _run_mode("rule5x", RuleBased5xVolStripper(), events, prices, options, rates)

    payload = {
        "generated_at": datetime.now().isoformat(),
        "active_default": "orats",
        "universe_note": (
            "NDX30 research universe; WRDS option-window overlap. "
            "Dual modes: ORATS Multi-Event (default) and Rule-Based 5× Daily Vol."
        ),
        "n_tickers": mode_orats["n_tickers"],
        "n_events": mode_orats["n_events"],
        "modes": {
            "orats": mode_orats,
            "rule_5x": mode_rule,
        },
        # Back-compat shallow aliases for older clients (ORATS default).
        "model": {
            "active": mode_orats["label"],
            "extractor": "ATMInterpolatedExtractor",
            "stripper": mode_orats["stripper"],
            "modes": ["orats", "rule_5x"],
        },
        "report": mode_orats["report"],
        "ticker_summary": mode_orats["ticker_summary"],
        "panel": mode_orats["panel"],
        "algorithms": mode_orats["algorithms"],
    }

    PUBLIC.mkdir(parents=True, exist_ok=True)
    out_public = PUBLIC / "dashboard_payload.json"
    out_data = DATA / "dashboard_payload.json"
    text = json.dumps(_json_safe(payload), indent=2)
    out_public.write_text(text)
    out_data.write_text(text)
    print(f"Wrote {out_public} ({out_public.stat().st_size} bytes)", flush=True)
    print(f"Wrote {out_data}", flush=True)


if __name__ == "__main__":
    main()
