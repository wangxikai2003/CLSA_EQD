#!/usr/bin/env python3
"""Extend ie_trajectory lookback on an existing dual-mode dashboard_payload.

Per-ticker option slices + chunk resume to avoid OOM. Reuses each row's t0 strip
as anchor (offset=0) and only re-strips earlier sessions.
"""

from __future__ import annotations

import gc
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PUBLIC = ROOT.parent.parent / "public" / "event-driven"
CHUNKS = DATA / "_traj_chunks"
LOOKBACK = 21
OPTIONS_PATH = DATA / "options_df.parquet"

sys.path.insert(0, str(ROOT.parent))

from earnings_term_structure.earnings_vrp_backtest import (  # noqa: E402
    BacktestConfig,
    _as_date,
    _upcoming_eads_for_ticker,
    build_ie_trajectory,
)
from earnings_term_structure.effective_variance_time import TradingCalendar  # noqa: E402
from earnings_term_structure.interfaces import (  # noqa: E402
    ORATSPowerLawMultiEventStripper,
    RuleBased5xVolStripper,
)
from earnings_term_structure.wls_strip import TermStructureResult  # noqa: E402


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
    if isinstance(obj, (pd.Timestamp, datetime, date)):
        return obj.isoformat() if hasattr(obj, "isoformat") else str(obj)
    return obj


def _anchor_from_row(row: dict[str, Any]) -> TermStructureResult:
    t0 = _as_date(row.get("t0") or row.get("ead_date"))
    ead = _as_date(row["ead_date"])
    return TermStructureResult(
        ticker=str(row["ticker"]),
        quote_date=t0,
        ead_date=ead,
        implied_earning_move=float(row.get("implied_earning_move") or np.nan),
        background_vol=float(row.get("background_vol") or np.nan),
        alpha_bg_var=float(row.get("alpha_bg_var") or np.nan),
        beta_jump_var=float(row.get("beta_jump_var") or np.nan),
        beta_tstat=float(row.get("beta_tstat") or np.nan),
        r_squared=float(row.get("r_squared") or np.nan),
        num_expiries=int(row.get("num_expiries") or 0),
        max_resid_expiry=None,
        max_std_resid=float(row.get("max_std_resid") or np.nan),
        status=str(row.get("wls_status") or ""),
        alpha_floor_hit=bool(row.get("alpha_floor_hit") or False),
        diagnostics={},
    )


def _load_options_ticker(
    tkr: str,
    *,
    quote_start: date | None = None,
    quote_end: date | None = None,
) -> pd.DataFrame:
    filters: list[tuple[str, str, Any]] = [("ticker", "==", tkr)]
    if quote_start is not None:
        filters.append(("quote_date", ">=", quote_start))
    if quote_end is not None:
        filters.append(("quote_date", "<=", quote_end))
    try:
        import pyarrow.parquet as pq

        table = pq.read_table(OPTIONS_PATH, filters=filters)
        df = table.to_pandas()
    except Exception:
        df = pd.read_parquet(OPTIONS_PATH)
        df["ticker"] = df["ticker"].astype(str).str.upper()
        df = df.loc[df["ticker"] == tkr].copy()
        if quote_start is not None or quote_end is not None:
            qd = pd.to_datetime(df["quote_date"]).dt.date
            if quote_start is not None:
                df = df.loc[qd >= quote_start]
            if quote_end is not None:
                df = df.loc[qd <= quote_end]
    if "ticker" in df.columns:
        df["ticker"] = df["ticker"].astype(str).str.upper()
    return df


def _enrich_mode(
    *,
    mode_key: str,
    stripper: Any,
    panel: list[dict[str, Any]],
    events: pd.DataFrame,
    prices: pd.DataFrame,
    rates: pd.DataFrame,
    cfg: BacktestConfig,
) -> list[dict[str, Any]]:
    CHUNKS.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    by_ticker: dict[str, list[dict[str, Any]]] = {}
    for row in panel:
        by_ticker.setdefault(str(row["ticker"]).upper(), []).append(row)

    tickers = sorted(by_ticker)
    for i, tkr in enumerate(tickers, start=1):
        chunk_path = CHUNKS / f"enrich_{mode_key}_{tkr}.json"
        if chunk_path.exists():
            enriched = json.loads(chunk_path.read_text())
            out.extend(enriched)
            print(f"  [{mode_key}] {i}/{len(tickers)} {tkr} resume ({len(enriched)})", flush=True)
            continue

        rows = by_ticker[tkr]
        print(f"  [{mode_key}] {i}/{len(tickers)} {tkr} events={len(rows)} loading options…", flush=True)
        opt_t = _load_options_ticker(tkr)
        print(f"    opt_rows={len(opt_t)}", flush=True)
        qd = (
            set(pd.to_datetime(opt_t["quote_date"]).dt.date.unique().tolist())
            if len(opt_t)
            else set()
        )
        enriched_rows: list[dict[str, Any]] = []
        for row in rows:
            t0 = _as_date(row.get("t0") or row.get("ead_date"))
            ead = _as_date(row["ead_date"])
            timing = str(row.get("ead_timing") or "AMC")
            next_ead = row.get("next_ead_date")
            next_ead_d = _as_date(next_ead) if next_ead else None
            upcoming = _upcoming_eads_for_ticker(events, tkr, ead, max_events=4)
            hist = [
                float(r["realised_earning_move"]) ** 2
                for r in by_ticker[tkr]
                if str(r.get("ead_date", "")) < str(row.get("ead_date", ""))
                and r.get("realised_earning_move") is not None
                and np.isfinite(float(r["realised_earning_move"]))
            ]
            beta_prior = float(np.mean(hist)) if hist else None
            cal = TradingCalendar.build(t0 - timedelta(days=120), t0 + timedelta(days=5))
            traj = build_ie_trajectory(
                options_df=opt_t,
                prices=prices,
                calendar=cal,
                ticker=tkr,
                t0=t0,
                ead_date=ead,
                ead_timing=timing,
                next_ead_date=next_ead_d,
                next_ead_timing=row.get("next_ead_timing"),
                ex_div_date=_as_date(row["ex_div_date"]) if row.get("ex_div_date") else None,
                upcoming_eads=upcoming,
                rates_df=rates,
                atm_config=cfg.atm,
                stripper=stripper,
                beta_prior=beta_prior,
                lookback_obs_days=LOOKBACK,
                quote_dates_with_options=qd,
                anchor_strip=_anchor_from_row(row),
            )
            new_row = dict(row)
            new_row["ie_trajectory"] = traj
            enriched_rows.append(new_row)
            gc.collect()

        chunk_path.write_text(json.dumps(_json_safe(enriched_rows)))
        out.extend(enriched_rows)
        del opt_t, enriched_rows
        gc.collect()
        print(f"    wrote {chunk_path.name}", flush=True)
    return out


def main() -> None:
    payload_path = PUBLIC / "dashboard_payload.json"
    payload = json.loads(payload_path.read_text())
    events = pd.read_parquet(DATA / "events_df_wrds_overlap.parquet")
    prices = pd.read_parquet(DATA / "stock_prices_df.parquet")
    rates = pd.read_parquet(DATA / "rates_df.parquet")
    events["ticker"] = events["ticker"].astype(str).str.upper()
    prices["ticker"] = prices["ticker"].astype(str).str.upper()

    cfg = BacktestConfig(lookback_obs_days=LOOKBACK)
    mode_orats = payload["modes"]["orats"]
    mode_rule = payload["modes"]["rule_5x"]
    print(f"Enriching trajectories lookback={LOOKBACK}…", flush=True)
    mode_orats["panel"] = _enrich_mode(
        mode_key="orats",
        stripper=ORATSPowerLawMultiEventStripper(),
        panel=mode_orats["panel"],
        events=events,
        prices=prices,
        rates=rates,
        cfg=cfg,
    )
    mode_rule["panel"] = _enrich_mode(
        mode_key="rule5x",
        stripper=RuleBased5xVolStripper(),
        panel=mode_rule["panel"],
        events=events,
        prices=prices,
        rates=rates,
        cfg=cfg,
    )
    mode_orats["algorithms"] = {
        **(mode_orats.get("algorithms") or {}),
        "ie_trajectory": (
            f"Pre-event IE evolution: re-strip on each of the last {LOOKBACK} trading sessions "
            f"through t0 (offset −{LOOKBACK}…0). UI defaults to 1M (21) with selectable window."
        ),
    }
    mode_rule["algorithms"] = {
        **(mode_rule.get("algorithms") or {}),
        "ie_trajectory": (
            f"Pre-event IE evolution: re-strip Rule-5× on each of the last {LOOKBACK} trading "
            f"sessions through t0 (offset −{LOOKBACK}…0). UI defaults to 1M (21) with selectable window."
        ),
    }
    payload["generated_at"] = datetime.now().isoformat()
    payload["modes"]["orats"] = mode_orats
    payload["modes"]["rule_5x"] = mode_rule
    payload["panel"] = mode_orats["panel"]
    payload["algorithms"] = mode_orats["algorithms"]

    text = json.dumps(_json_safe(payload), indent=2)
    payload_path.write_text(text)
    (DATA / "dashboard_payload.json").write_text(text)
    print(f"Wrote {payload_path} ({payload_path.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
