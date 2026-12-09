#!/usr/bin/env python3
"""Enrich ie_trajectory for one mode+ticker; write slim chunk JSON.

Chunk rows only keep {ticker, ead_date, ie_trajectory} — assemble merges back
onto the full dashboard_payload panel (keeps curve_points etc.).

Usage: python _enrich_ie_trajectory_ticker.py orats AMAT
"""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PUBLIC = ROOT.parent.parent / "public" / "event-driven"
CHUNKS = DATA / "_traj_chunks"
LOOKBACK = 21

sys.path.insert(0, str(ROOT.parent))

from earnings_term_structure._enrich_ie_trajectory import (  # noqa: E402
    LOOKBACK as _LB,
    _anchor_from_row,
    _json_safe,
    _load_options_ticker,
)
from earnings_term_structure.earnings_vrp_backtest import (  # noqa: E402
    BacktestConfig,
    _as_date,
    _upcoming_eads_for_ticker,
    build_ie_trajectory,
    observation_offsets_to_t0,
)
from earnings_term_structure.effective_variance_time import TradingCalendar  # noqa: E402
from earnings_term_structure.interfaces import (  # noqa: E402
    ORATSPowerLawMultiEventStripper,
    RuleBased5xVolStripper,
)

assert _LB == LOOKBACK


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: _enrich_ie_trajectory_ticker.py <orats|rule5x> <TICKER>")
    mode_key = sys.argv[1]
    tkr = sys.argv[2].upper()
    CHUNKS.mkdir(parents=True, exist_ok=True)
    chunk_path = CHUNKS / f"enrich_{mode_key}_{tkr}.json"
    if chunk_path.exists():
        print(f"skip existing {chunk_path.name}", flush=True)
        return

    payload = json.loads((PUBLIC / "dashboard_payload.json").read_text())
    mode = "orats" if mode_key == "orats" else "rule_5x"
    # Slim in-memory rows: drop curve_points (re-attached at assemble).
    rows = []
    for r in payload["modes"][mode]["panel"]:
        if str(r.get("ticker", "")).upper() != tkr:
            continue
        rows.append({k: v for k, v in r.items() if k not in {"curve_points", "ie_trajectory"}})
    del payload

    events = pd.read_parquet(DATA / "events_df_wrds_overlap.parquet")
    prices = pd.read_parquet(DATA / "stock_prices_df.parquet")
    rates = pd.read_parquet(DATA / "rates_df.parquet")
    events["ticker"] = events["ticker"].astype(str).str.upper()
    prices["ticker"] = prices["ticker"].astype(str).str.upper()

    cfg = BacktestConfig(lookback_obs_days=LOOKBACK)
    stripper = ORATSPowerLawMultiEventStripper() if mode_key == "orats" else RuleBased5xVolStripper()

    enriched = []
    for row in rows:
        t0 = _as_date(row.get("t0") or row.get("ead_date"))
        ead = _as_date(row["ead_date"])
        hist = [
            float(r["realised_earning_move"]) ** 2
            for r in rows
            if str(r.get("ead_date", "")) < str(row.get("ead_date", ""))
            and r.get("realised_earning_move") is not None
            and np.isfinite(float(r["realised_earning_move"]))
        ]
        beta_prior = float(np.mean(hist)) if hist else None
        cal = TradingCalendar.build(t0 - timedelta(days=120), t0 + timedelta(days=5))
        offs = observation_offsets_to_t0(cal, t0, lookback_obs_days=LOOKBACK)
        need_dates = {d for _, d in offs}
        q0, q1 = min(need_dates), max(need_dates)
        opt_t = _load_options_ticker(tkr, quote_start=q0, quote_end=q1)
        opt_t["quote_date"] = pd.to_datetime(opt_t["quote_date"]).dt.date
        opt_t = opt_t.loc[opt_t["quote_date"].isin(need_dates)].copy()
        qd = set(opt_t["quote_date"].unique().tolist())
        traj = build_ie_trajectory(
            options_df=opt_t,
            prices=prices,
            calendar=cal,
            ticker=tkr,
            t0=t0,
            ead_date=ead,
            ead_timing=str(row.get("ead_timing") or "AMC"),
            next_ead_date=_as_date(row["next_ead_date"]) if row.get("next_ead_date") else None,
            next_ead_timing=row.get("next_ead_timing"),
            ex_div_date=_as_date(row["ex_div_date"]) if row.get("ex_div_date") else None,
            upcoming_eads=_upcoming_eads_for_ticker(events, tkr, ead, max_events=4),
            rates_df=rates,
            atm_config=cfg.atm,
            stripper=stripper,
            beta_prior=beta_prior,
            lookback_obs_days=LOOKBACK,
            quote_dates_with_options=qd,
            anchor_strip=_anchor_from_row(row),
        )
        enriched.append(
            {
                "ticker": tkr,
                "ead_date": row["ead_date"] if isinstance(row["ead_date"], str) else ead.isoformat(),
                "ie_trajectory": traj,
            }
        )
        print(f"  {tkr} {ead} traj={len(traj)} opt_window={len(opt_t)}", flush=True)
        del opt_t

    chunk_path.write_text(json.dumps(_json_safe(enriched)))
    print(f"wrote {chunk_path.name}", flush=True)


if __name__ == "__main__":
    main()
