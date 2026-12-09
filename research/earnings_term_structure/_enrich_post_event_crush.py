#!/usr/bin/env python3
"""Enrich post_event_crush on existing dual-mode dashboard_payload (per ticker).

Usage:
  python _enrich_post_event_crush.py orats AAPL
  python _enrich_post_event_crush.py --assemble
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PUBLIC = ROOT.parent.parent / "public" / "event-driven"
CHUNKS = DATA / "_crush_chunks"

sys.path.insert(0, str(ROOT.parent))

from earnings_term_structure._enrich_ie_trajectory import (  # noqa: E402
    _json_safe,
    _load_options_ticker,
)
from earnings_term_structure.atm_term_structure import ATMConfig  # noqa: E402
from earnings_term_structure.earnings_vrp_backtest import (  # noqa: E402
    _as_date,
    build_post_event_crush,
    resolve_crush_anchor_expiry,
)
from earnings_term_structure.effective_variance_time import TradingCalendar  # noqa: E402


def _key(ticker: str, ead: str) -> str:
    return f"{str(ticker).upper()}|{str(ead)[:10]}"


def enrich_ticker(mode_key: str, tkr: str) -> None:
    CHUNKS.mkdir(parents=True, exist_ok=True)
    chunk_path = CHUNKS / f"crush_{mode_key}_{tkr}.json"
    if chunk_path.exists():
        print(f"skip {chunk_path.name}", flush=True)
        return

    payload = json.loads((PUBLIC / "dashboard_payload.json").read_text())
    mode = "orats" if mode_key == "orats" else "rule_5x"
    rows = [
        r
        for r in payload["modes"][mode]["panel"]
        if str(r.get("ticker", "")).upper() == tkr.upper()
    ]
    del payload

    prices = pd.read_parquet(DATA / "stock_prices_df.parquet")
    rates = pd.read_parquet(DATA / "rates_df.parquet")
    prices["ticker"] = prices["ticker"].astype(str).str.upper()
    atm_config = ATMConfig()

    out = []
    for row in rows:
        t0 = _as_date(row.get("t0") or row.get("ead_date"))
        ead = _as_date(row["ead_date"])
        anchor = resolve_crush_anchor_expiry(
            diagnostics={
                "exp_T1": row.get("exp_T1"),
                "curve_points": row.get("curve_points"),
                "bridge": row.get("bridge"),
            },
            curve_points=row.get("curve_points"),
            exp_T1=(row.get("bridge") or {}).get("exp_T1")
            if isinstance(row.get("bridge"), dict)
            else row.get("exp_T1"),
            t0=t0,
            min_calendar_days=5,
        )
        cal = TradingCalendar.build(t0 - timedelta(days=30), t0 + timedelta(days=60))
        # Bound option load to crush window (need quotes through lookforward).
        q0 = t0 - timedelta(days=10)
        q1 = t0 + timedelta(days=30)
        # Rule-5× often only has ultra-short exp_T1; promote to a durable post-EAD expiry.
        opt_probe = _load_options_ticker(tkr, quote_start=t0, quote_end=t0)
        if len(opt_probe):
            opt_probe = opt_probe.copy()
            opt_probe["expiration"] = pd.to_datetime(opt_probe["expiration"]).dt.date
            post_exps = sorted(
                {
                    d
                    for d in opt_probe["expiration"].unique().tolist()
                    if d is not None and d > ead and (d - t0).days >= 5
                }
            )
            if post_exps and (anchor is None or (anchor - t0).days < 5):
                anchor = post_exps[0]
        if anchor is not None:
            q1 = max(q1, anchor + timedelta(days=1))
        opt_t = _load_options_ticker(tkr, quote_start=q0, quote_end=q1)
        crush = build_post_event_crush(
            options_df=opt_t,
            prices=prices,
            calendar=cal,
            ticker=tkr,
            t0=t0,
            ead_date=ead,
            anchor_expiration=anchor,
            rates_df=rates,
            atm_config=atm_config,
            ex_div_date=_as_date(row["ex_div_date"]) if row.get("ex_div_date") else None,
            lookforward_obs_days=10,
            lookback_pre_days=2,
        )
        out.append(
            {
                "ticker": tkr,
                "ead_date": row["ead_date"] if isinstance(row["ead_date"], str) else ead.isoformat(),
                "post_event_crush": crush,
                "crush_anchor_expiration": anchor.isoformat() if anchor else None,
            }
        )
        print(
            f"  {tkr} {ead} anchor={anchor} pts={len(crush)} "
            f"ok={sum(1 for p in crush if p.get('atm_iv') is not None)}",
            flush=True,
        )

    chunk_path.write_text(json.dumps(_json_safe(out)))
    print(f"wrote {chunk_path.name}", flush=True)


def assemble() -> None:
    payload_path = PUBLIC / "dashboard_payload.json"
    payload = json.loads(payload_path.read_text())
    for mode_key, mode_name in (("orats", "orats"), ("rule5x", "rule_5x")):
        panel = payload["modes"][mode_name]["panel"]
        tickers = sorted({str(r["ticker"]).upper() for r in panel})
        trajs: dict[str, dict] = {}
        missing = []
        for tkr in tickers:
            p = CHUNKS / f"crush_{mode_key}_{tkr}.json"
            if not p.exists():
                missing.append(tkr)
                continue
            for row in json.loads(p.read_text()):
                trajs[_key(row["ticker"], row["ead_date"])] = row
        if missing:
            raise SystemExit(f"missing {mode_key} crush chunks: {missing}")
        hit = 0
        for row in panel:
            k = _key(row["ticker"], row["ead_date"])
            if k in trajs:
                row["post_event_crush"] = trajs[k]["post_event_crush"]
                row["crush_anchor_expiration"] = trajs[k].get("crush_anchor_expiration")
                hit += 1
        payload["modes"][mode_name]["algorithms"] = {
            **(payload["modes"][mode_name].get("algorithms") or {}),
            "post_event_crush": (
                "Post-event crush: ATM IV of the fixed front post-event (earnings-straddle) "
                "expiry from t0−2 through t0+10 trading days. atm_iv_rel = ATM/ATM(t0)."
            ),
        }
        print(f"{mode_name}: patched crush {hit}/{len(panel)}", flush=True)

    payload["generated_at"] = datetime.now().isoformat()
    payload["panel"] = payload["modes"]["orats"]["panel"]
    payload["algorithms"] = payload["modes"]["orats"]["algorithms"]
    text = json.dumps(payload, indent=2)
    payload_path.write_text(text)
    (DATA / "dashboard_payload.json").write_text(text)
    print(f"Wrote {payload_path} ({payload_path.stat().st_size} bytes)", flush=True)


def main() -> None:
    if len(sys.argv) == 2 and sys.argv[1] == "--assemble":
        assemble()
        return
    if len(sys.argv) != 3:
        raise SystemExit("usage: _enrich_post_event_crush.py <orats|rule5x> <TICKER> | --assemble")
    enrich_ticker(sys.argv[1], sys.argv[2].upper())


if __name__ == "__main__":
    main()
