"""Carry research calculations for the sectioned Carry tab.

All economic quantities are computed here or in carry_service.
Positive implied carry means backwardation.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from engine.carry_service import (
    CARRY_INSTRUMENTS,
    CONTRACT_MULTIPLIERS,
    DAY_COUNT,
    DEFAULT_MIN_DTE,
    MIN_DELTA_T,
    _build_price_maps,
    _day_curve,
    _latest_date,
    _pick_anchor_idx,
    _trading_dates_on_or_before,
    _years_between,
    annualized_implied,
    load_listed_futures,
    realised_for_pair,
)

CM_TENORS_M = (1, 2, 3, 6, 9, 12)
MIN_HIST = 60


def _resolve_asof(dates: Sequence[str], as_of: str) -> Optional[str]:
    if as_of in set(dates):
        return as_of
    prior = [d for d in dates if d <= as_of]
    return prior[-1] if prior else None


def _pair_ic(
    f_near: float,
    f_far: float,
    expiry_near: str,
    expiry_far: str,
    *,
    unit: str,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    dt = _years_between(expiry_near, expiry_far)
    ic = annualized_implied(f_near, f_far, dt, unit=unit)
    basis = annualized_implied(f_near, f_far, dt, unit="basis")
    return ic, basis, dt if dt > MIN_DELTA_T else None


def _hist_stats(values: Sequence[float], current: Optional[float]) -> Dict[str, Any]:
    xs = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    out: Dict[str, Any] = {
        "n": len(xs),
        "mean": None,
        "std": None,
        "zscore": None,
        "percentile": None,
        "insufficient": len(xs) < MIN_HIST,
    }
    if len(xs) < 2 or current is None or not math.isfinite(current):
        return out
    arr = np.asarray(xs, dtype=float)
    mu = float(arr.mean())
    sd = float(arr.std(ddof=1))
    out["mean"] = mu
    out["std"] = sd if sd > 0 else None
    if sd > 0:
        out["zscore"] = float((current - mu) / sd)
    out["percentile"] = float((arr <= current).mean())
    return out


def _front_pair(day: pd.DataFrame, carry_mode: str, anchor: str, min_dte: int) -> Optional[Tuple[Any, Any]]:
    if day is None or len(day) < 2:
        return None
    if carry_mode == "consecutive":
        return day.iloc[0], day.iloc[1]
    aidx = _pick_anchor_idx(day, anchor, min_dte)
    if aidx + 1 >= len(day):
        return None
    return day.iloc[aidx], day.iloc[aidx + 1]


def interpolate_cm(day: pd.DataFrame, as_of: str, tenor_m: int) -> Dict[str, Any]:
    target = tenor_m / 12.0
    rows = []
    for r in day.itertuples(index=False):
        tau = _years_between(as_of, str(r.expiry))
        if tau > 0 and float(r.close) > 0:
            rows.append((tau, float(r.close), str(r.wind_code), str(r.expiry)))
    rows.sort()
    flag = None
    price = None
    if len(rows) < 2:
        flag = "insufficient_curve"
    elif target < rows[0][0] or target > rows[-1][0]:
        flag = "insufficient_coverage"
    else:
        for i in range(1, len(rows)):
            t0, p0, _, _ = rows[i - 1]
            t1, p1, _, _ = rows[i]
            if t0 <= target <= t1:
                w = 0.0 if t1 == t0 else (target - t0) / (t1 - t0)
                price = p0 + w * (p1 - p0)
                break
        if price is None:
            flag = "insufficient_coverage"
    return {
        "tenor_m": tenor_m,
        "tau": target,
        "price": price,
        "flag": flag,
    }


def constant_maturity_curve(day: pd.DataFrame, as_of: str, *, unit: str = "ann") -> List[Dict[str, Any]]:
    points = [interpolate_cm(day, as_of, m) for m in CM_TENORS_M]
    out = []
    for i, p in enumerate(points):
        ic = None
        if i > 0 and p["price"] and points[i - 1]["price"]:
            dt = p["tau"] - points[i - 1]["tau"]
            ic = annualized_implied(points[i - 1]["price"], p["price"], dt, unit=unit)
        out.append({**p, "implied_carry": ic})
    return out


def curve_snapshot(
    instrument_id: str,
    as_of: str,
    *,
    carry_mode: str = "consecutive",
    anchor: str = "F1",
    unit: str = "ann",
    min_dte: int = DEFAULT_MIN_DTE,
) -> Dict[str, Any]:
    df, db = load_listed_futures(instrument_id)
    dates, by_code = _build_price_maps(df)
    used = _resolve_asof(dates, as_of)
    if used is None:
        return {"asset": instrument_id.upper(), "status": "empty", "as_of_date": as_of, "contracts": []}
    day = _day_curve(df, used, min_dte=min_dte)
    prev = _resolve_asof([d for d in dates if d < used], used)
    prev_px = by_code.get(prev or "", {})
    mode = "consecutive" if carry_mode == "consecutive" else "vs_anchor"
    aidx = _pick_anchor_idx(day, anchor, min_dte) if not day.empty else 0
    live_anchor = None
    if not day.empty:
        live_anchor = {
            "rank_label": str(day.iloc[aidx]["rank_label"]),
            "contract": str(day.iloc[aidx]["wind_code"]),
            "requested_anchor": anchor,
            "shifted": str(day.iloc[aidx]["rank_label"]) != str(anchor).upper(),
        }
    contracts = []
    for i, row in day.iterrows():
        ref_i = None
        if mode == "consecutive" and i > 0:
            ref_i = i - 1
        elif mode == "vs_anchor" and i != aidx and str(row["expiry"]) > str(day.iloc[aidx]["expiry"]):
            ref_i = aidx
        ic = basis = dt = None
        ref_code = None
        f_ref = None
        flags = ["expiry_estimated"]
        if ref_i is None:
            flags.append("anchor")
        else:
            ref = day.iloc[ref_i]
            ref_code = str(ref["wind_code"])
            f_ref = float(ref["close"])
            ic, basis, dt = _pair_ic(f_ref, float(row["close"]), str(ref["expiry"]), str(row["expiry"]), unit=unit)
            if ic is None:
                flags.append("maturity_gap")
        prev_close = prev_px.get(str(row["wind_code"]))
        chg = None if prev_close in (None, 0) else float(row["close"]) - float(prev_close)
        contracts.append({
            "rank": int(row["rank"]),
            "rank_label": str(row["rank_label"]),
            "contract": str(row["wind_code"]),
            "contract_ym": str(row["contract_ym"]),
            "expiry": str(row["expiry"]),
            "expiry_estimated": True,
            "dte": int(row["cal_dte"]),
            "close": float(row["close"]),
            "prev_close": None if prev_close is None else float(prev_close),
            "daily_change": chg,
            "ref_contract": ref_code,
            "ref_close": f_ref,
            "delta_t": dt,
            "implied_carry": ic,
            "price_basis": basis,
            "flags": flags,
        })
    return {
        "asset": instrument_id.upper(),
        "as_of_date": used,
        "requested_as_of": as_of,
        "carry_mode": mode,
        "anchor": anchor,
        "live_anchor": live_anchor,
        "unit": unit,
        "source_db": db.name,
        "latest_date": _latest_date(df),
        "price_field": "close",
        "day_count": "ACT/365.25",
        "contracts": contracts,
        "constant_maturity": constant_maturity_curve(day, used, unit=unit),
        "display_curve": densify_listed_curve(contracts, used),
        "suggested_pair": _suggest_pair(dates, by_code, contracts),
        "n_listed": len(contracts),
        "status": "ok",
    }


def densify_listed_curve(contracts: Sequence[Dict[str, Any]], as_of: str) -> List[Dict[str, Any]]:
    """Listed closes plus intra-curve interpolation. Does not invent contracts or extrapolate."""
    listed = []
    for c in contracts:
        if c.get("close") is None or c.get("dte") is None:
            continue
        listed.append({
            "dte": int(c["dte"]),
            "expiry": c["expiry"],
            "close": float(c["close"]),
            "rank_label": c["rank_label"],
            "contract": c["contract"],
            "interpolated": False,
        })
    listed.sort(key=lambda r: r["dte"])
    if len(listed) < 2:
        return listed
    out = []
    for i in range(len(listed) - 1):
        a, b = listed[i], listed[i + 1]
        out.append(a)
        span = b["dte"] - a["dte"]
        if span <= 7:
            continue
        step = 7 if span < 60 else 14
        dte = a["dte"] + step
        while dte < b["dte"]:
            w = (dte - a["dte"]) / span
            expiry = (pd.Timestamp(as_of) + pd.Timedelta(days=int(dte))).strftime("%Y-%m-%d")
            out.append({
                "dte": int(dte),
                "expiry": expiry,
                "close": a["close"] + w * (b["close"] - a["close"]),
                "rank_label": None,
                "contract": None,
                "interpolated": True,
            })
            dte += step
    out.append(listed[-1])
    return out


def _suggest_pair(
    dates: Sequence[str],
    by_code: Dict[str, Dict[str, float]],
    contracts: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Prefer the consecutive listed pair with the longest overlapping close history."""
    best = None
    for i in range(1, len(contracts)):
        near = contracts[i - 1]["contract"]
        far = contracts[i]["contract"]
        n = sum(1 for d in dates if near in by_code.get(d, {}) and far in by_code.get(d, {}))
        row = {
            "near_contract": near,
            "far_contract": far,
            "overlap_days": n,
            "near_rank": contracts[i - 1]["rank_label"],
            "far_rank": contracts[i]["rank_label"],
        }
        if best is None or n > best["overlap_days"]:
            best = row
    return best


def _pair_history(
    dates: Sequence[str],
    by_code: Dict[str, Dict[str, float]],
    expiry: Dict[str, str],
    near: str,
    far: str,
    start: str,
    end: str,
    unit: str,
) -> List[Dict[str, Any]]:
    rows = []
    for d in dates:
        if d < start or d > end:
            continue
        px = by_code.get(d, {})
        fn, ff = px.get(near), px.get(far)
        if not fn or not ff or fn <= 0 or ff <= 0:
            continue
        ic, basis, dt = _pair_ic(fn, ff, expiry[near], expiry[far], unit=unit)
        rows.append({
            "d": d,
            "near_close": fn,
            "far_close": ff,
            "spread": fn - ff,
            "log_spread": math.log(fn / ff),
            "implied_carry": ic,
            "price_basis": basis,
            "delta_t": dt,
        })
    return rows


def _code_expiry_map(df: pd.DataFrame) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for r in df.itertuples(index=False):
        out[str(r.wind_code)] = str(r.expiry)
    return out


def build_overview(
    instrument_id: str,
    as_of: str,
    start: str,
    end: str,
    *,
    carry_mode: str = "consecutive",
    anchor: str = "F1",
    unit: str = "ann",
    lookback: int = 63,
    assets: Optional[Sequence[str]] = None,
    include_ranking: bool = True,
) -> Dict[str, Any]:
    snap = curve_snapshot(instrument_id, as_of, carry_mode=carry_mode, anchor=anchor, unit=unit)
    if snap.get("status") != "ok":
        return snap
    df, _ = load_listed_futures(instrument_id)
    dates, by_code = _build_price_maps(df)
    used = snap["as_of_date"]
    day = _day_curve(df, used)
    pair = _front_pair(day, snap["carry_mode"], anchor, DEFAULT_MIN_DTE)
    definitions = {
        "implied_carry": "Annualised log slope ln(F_near/F_far)/ΔT. Positive = backwardation.",
        "seasonally_adjusted_carry": "Unavailable in this release.",
        "fixed_pair_momentum": "IC_pair(t) - IC_pair(t-L) on the same two contract codes.",
        "regime": "Front-pair implied carry > 0 is backwardation; < 0 is contango.",
    }
    if pair is None:
        return {
            **snap,
            "status": "insufficient",
            "reason": "Need at least two listed contracts for the selected pair.",
            "definitions": definitions,
            "seasonally_adjusted_carry": {"status": "unavailable", "reason": "Seasonal adjustment is not implemented."},
        }
    near, far = pair
    near_c, far_c = str(near["wind_code"]), str(far["wind_code"])
    ic, basis, dt = _pair_ic(float(near["close"]), float(far["close"]), str(near["expiry"]), str(far["expiry"]), unit=unit)
    hist = _pair_history(dates, by_code, _code_expiry_map(df), near_c, far_c, start, end, unit)
    stats = _hist_stats([r["implied_carry"] for r in hist if r["implied_carry"] is not None], ic)
    look_d = _trading_dates_on_or_before(dates, used, int(lookback))
    mom = None
    if look_d:
        px = by_code.get(look_d, {})
        if near_c in px and far_c in px:
            ic_prev, _, _ = _pair_ic(px[near_c], px[far_c], str(near["expiry"]), str(far["expiry"]), unit=unit)
            if ic is not None and ic_prev is not None:
                mom = float(ic - ic_prev)
    regime = None
    if ic is not None:
        regime = "backwardation" if ic > 0 else ("contango" if ic < 0 else "flat")
    stale = bool(snap.get("latest_date") and used < snap["latest_date"] and as_of >= snap["latest_date"])
    alerts = []
    pct = stats.get("percentile")
    if pct is not None and not stats["insufficient"]:
        if pct >= 0.9:
            alerts.append({"id": "carry_top_decile", "text": "Front-pair implied carry is in the top decile of the selected window."})
        if pct <= 0.1:
            alerts.append({"id": "carry_bottom_decile", "text": "Front-pair implied carry is in the bottom decile of the selected window."})
    if mom is not None and ic is not None and abs(mom) > 0 and ((ic > 0 and mom < 0) or (ic < 0 and mom > 0)):
        alerts.append({"id": "level_momentum_divergence", "text": "Carry level and fixed-pair momentum have opposite signs."})

    ranking = []
    if include_ranking:
        rank_ids = [a.upper() for a in (assets or [instrument_id]) if a]
        seen = set()
        for aid in rank_ids:
            if aid in seen:
                continue
            seen.add(aid)
            ranking.append(_rank_row(aid, as_of, start, end, carry_mode, anchor, unit, lookback))

    return {
        "asset": instrument_id.upper(),
        "as_of_date": used,
        "requested_as_of": as_of,
        "start_date": start,
        "end_date": end,
        "carry_mode": snap["carry_mode"],
        "unit": unit,
        "pair": {
            "near_contract": near_c,
            "far_contract": far_c,
            "near_rank": str(near["rank_label"]),
            "far_rank": str(far["rank_label"]),
            "delta_t": dt,
        },
        "kpis": {
            "implied_carry": ic,
            "price_basis": basis,
            "seasonally_adjusted_carry": None,
            "zscore": stats.get("zscore"),
            "percentile": stats.get("percentile"),
            "momentum": mom,
            "momentum_lookback": int(lookback),
            "regime": regime,
            "sample_size": stats.get("n"),
            "insufficient_history": stats.get("insufficient"),
        },
        "seasonally_adjusted_carry": {
            "status": "unavailable",
            "reason": "Seasonal adjustment is not implemented. The value is not filled with raw carry.",
        },
        "data_quality": {
            "expiry_estimated": True,
            "latest_date": snap.get("latest_date"),
            "stale_vs_requested": stale,
            "n_contracts": len(snap.get("contracts") or []),
            "status": "ok" if snap.get("contracts") else "insufficient",
        },
        "alerts": alerts,
        "ranking": ranking,
        "definitions": definitions,
        "status": "ok",
    }


def _rank_row(
    asset: str,
    as_of: str,
    start: str,
    end: str,
    carry_mode: str,
    anchor: str,
    unit: str,
    lookback: int,
) -> Dict[str, Any]:
    spec = CARRY_INSTRUMENTS.get(asset.upper())
    row = {
        "asset": asset.upper(),
        "status": "unavailable",
        "implied_carry": None,
        "percentile": None,
        "zscore": None,
        "momentum": None,
        "carry_vol": None,
        "pair": None,
        "reason": None,
    }
    if spec is None or spec.status != "available":
        row["reason"] = None if spec is None else (spec.reason or spec.status)
        row["status"] = "pending" if spec and spec.status == "pending" else "unavailable"
        return row
    try:
        ov = build_overview(
            asset,
            as_of,
            start,
            end,
            carry_mode=carry_mode,
            anchor=anchor,
            unit=unit,
            lookback=lookback,
            include_ranking=False,
        )
    except Exception as e:
        row["reason"] = str(e)
        return row
    if ov.get("status") != "ok":
        row["status"] = ov.get("status") or "unavailable"
        row["reason"] = ov.get("reason")
        return row
    k = ov["kpis"]
    row.update({
        "status": "ok",
        "implied_carry": k.get("implied_carry"),
        "percentile": k.get("percentile"),
        "zscore": k.get("zscore"),
        "momentum": k.get("momentum"),
        "pair": f"{ov['pair']['near_contract']} / {ov['pair']['far_contract']}",
        "insufficient_history": k.get("insufficient_history"),
    })
    return row


def build_roll_yield(
    instrument_id: str,
    as_of: str,
    start: str,
    end: str,
    *,
    unit: str = "ann",
    roll_dte: int = 5,
    horizon: str = "1M",
) -> Dict[str, Any]:
    snap = curve_snapshot(instrument_id, as_of, carry_mode="consecutive", unit=unit)
    if snap.get("status") != "ok":
        return snap
    segments = []
    contracts = snap["contracts"]
    for i in range(1, len(contracts)):
        near, far = contracts[i - 1], contracts[i]
        ry = None
        if near["close"] and far["close"] and far["delta_t"]:
            # Frozen-curve long roll yield ≈ local consecutive log slope.
            ry = annualized_implied(near["close"], far["close"], far["delta_t"], unit="ann")
        segments.append({
            "near_contract": near["contract"],
            "far_contract": far["contract"],
            "near_rank": near["rank_label"],
            "far_rank": far["rank_label"],
            "near_expiry": near["expiry"],
            "far_expiry": far["expiry"],
            "delta_t": far["delta_t"],
            "theoretical_long_roll_yield": ry,
            "theoretical_short_roll_yield": None if ry is None else -ry,
        })

    df, db = load_listed_futures(instrument_id)
    dates, by_code = _build_price_maps(df)
    hold = _holding_path(df, dates, by_code, start, end, roll_dte, instrument_id)
    relative = _fixed_pair_relative_series(df, dates, by_code, start, end, horizon=horizon, unit=unit)
    return {
        "asset": instrument_id.upper(),
        "as_of_date": snap["as_of_date"],
        "unit": unit,
        "price_field": "close",
        "segments": segments,
        "holding": hold,
        "fixed_pair_relative_return": relative,
        "fixed_pair_relative_return_note": (
            "Fixed-pair relative return is the change in the log price ratio of two fixed contract codes. "
            "It is not long-futures roll yield."
        ),
        "theoretical_note": (
            "Theoretical long roll yield is the frozen-curve slope -d ln F / d tau, "
            "approximated by ln(F_near/F_far)/ΔT. It is not a realised holding return."
        ),
        "source_db": db.name,
        "status": "ok",
    }


def _fixed_pair_relative_series(
    df: pd.DataFrame,
    dates: Sequence[str],
    by_code: Dict[str, Dict[str, float]],
    start: str,
    end: str,
    *,
    horizon: str = "1M",
    unit: str = "ann",
) -> Dict[str, Any]:
    """Each row uses the consecutive front pair on the entry date, then holds those codes."""
    series = []
    for d in dates:
        if d < start or d > end:
            continue
        day = _day_curve(df, d)
        pair = _front_pair(day, "consecutive", "F1", DEFAULT_MIN_DTE)
        if pair is None:
            series.append({
                "d": d,
                "near_contract": None,
                "far_contract": None,
                "fixed_pair_relative_return": None,
                "incomplete_forward": True,
                "exit_date": None,
                "flags": ["insufficient_curve"],
            })
            continue
        near, far = pair
        near_c, far_c = str(near["wind_code"]), str(far["wind_code"])
        val, incomplete, exit_d = realised_for_pair(
            dates,
            by_code,
            d,
            near_c,
            far_c,
            horizon=horizon,
            ref_expiry=str(near["expiry"]),
            tgt_expiry=str(far["expiry"]),
            unit=unit,
        )
        flags = []
        if incomplete:
            flags.append("incomplete_forward")
        if val is None:
            flags.append("missing_exit")
        series.append({
            "d": d,
            "near_contract": near_c,
            "far_contract": far_c,
            "fixed_pair_relative_return": val,
            "incomplete_forward": bool(incomplete),
            "exit_date": exit_d,
            "flags": flags,
        })
    return {
        "horizon": horizon,
        "unit": unit,
        "series": series,
        "note": (
            "R_relative = ln(F_near,exit/F_near,entry) - ln(F_far,exit/F_far,entry), "
            "annualised by holding years when unit=ann. Codes stay fixed from entry to exit. "
            "This is not long-futures roll yield."
        ),
    }


def _holding_path(df, dates, by_code, start, end, roll_dte, instrument_id) -> Dict[str, Any]:
    mult = CONTRACT_MULTIPLIERS.get(instrument_id.upper())
    sel = [d for d in dates if start <= d <= end]
    if len(sel) < 2 or mult is None:
        return {
            "status": "insufficient" if len(sel) < 2 else "unavailable",
            "reason": "Need a holding window and a code-constant multiplier.",
            "series": [],
        }
    equity = 0.0
    series = []
    contract = None
    expiry = None
    prev_px = None
    rolls = 0
    peak = 0.0
    max_dd = 0.0
    rets = []
    for d in sel:
        day = _day_curve(df, d, min_dte=0)
        if day.empty:
            continue
        if contract is None or d >= str(expiry) or int((pd.Timestamp(expiry) - pd.Timestamp(d)).days) <= roll_dte:
            nxt = None
            for r in day.itertuples(index=False):
                dte = int((pd.Timestamp(r.expiry) - pd.Timestamp(d)).days)
                if dte > roll_dte:
                    nxt = r
                    break
            if nxt is None:
                continue
            if contract is not None and str(nxt.wind_code) != contract:
                rolls += 1
                prev_px = by_code.get(d, {}).get(str(nxt.wind_code))
            contract = str(nxt.wind_code)
            expiry = str(nxt.expiry)
            if prev_px is None:
                prev_px = by_code.get(d, {}).get(contract)
                series.append({"d": d, "contract": contract, "pnl": equity, "rolled": False})
                continue
        px = by_code.get(d, {}).get(contract)
        if px is None or prev_px is None:
            series.append({"d": d, "contract": contract, "pnl": equity, "rolled": False, "missing": True})
            continue
        step = float(mult) * (float(px) - float(prev_px))
        equity += step
        rets.append(step)
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
        prev_px = float(px)
        series.append({"d": d, "contract": contract, "close": float(px), "pnl": equity, "rolled": False})
    n = len(rets)
    vol = float(np.std(rets, ddof=1) * math.sqrt(252)) if n > 2 else None
    avg = float(np.mean(rets) * 252) if n else None
    sharpe = None if not vol else float(avg / vol) if avg is not None else None
    return {
        "status": "ok",
        "multiplier": mult,
        "multiplier_source": "code_constant",
        "roll_dte": roll_dte,
        "rolls": rolls,
        "total_pnl": equity,
        "ann_pnl": avg,
        "ann_vol": vol,
        "sharpe": sharpe,
        "max_drawdown": max_dd,
        "series": series,
        "note": "One-lot long futures, roll when estimated DTE falls to the threshold. Costs are zero in this sketch. Not a full strategy backtest.",
    }


def build_calendar_spread(
    instrument_id: str,
    as_of: str,
    start: str,
    end: str,
    *,
    near: Optional[str] = None,
    far: Optional[str] = None,
    direction: str = "long_near_short_far",
    qty_near: float = 1.0,
    qty_far: float = 1.0,
    horizon_days: int = 21,
) -> Dict[str, Any]:
    snap = curve_snapshot(instrument_id, as_of, carry_mode="consecutive")
    if snap.get("status") != "ok":
        return snap
    contracts = snap["contracts"]
    if len(contracts) < 2:
        return {**snap, "status": "insufficient", "reason": "Need two listed contracts."}
    near_c = near or contracts[0]["contract"]
    far_c = far or contracts[1]["contract"]
    df, db = load_listed_futures(instrument_id)
    dates, by_code = _build_price_maps(df)
    expiry = _code_expiry_map(df)
    if near_c not in expiry or far_c not in expiry:
        return {"asset": instrument_id.upper(), "status": "invalid_pair", "reason": "Contract code is not on the listed tape."}
    if expiry[near_c] >= expiry[far_c]:
        near_c, far_c = far_c, near_c
    hist = _pair_history(dates, by_code, expiry, near_c, far_c, start, end, "ann")
    spreads = [r["spread"] for r in hist]
    current = next((r for r in reversed(hist) if r["d"] <= snap["as_of_date"]), None)
    stats = _hist_stats(spreads, None if current is None else current["spread"])
    sign = 1.0 if direction != "short_near_long_far" else -1.0
    mult = CONTRACT_MULTIPLIERS.get(instrument_id.upper())
    pnl_rows = []
    if mult is not None and len(hist) > horizon_days:
        for i in range(0, len(hist) - horizon_days):
            a, b = hist[i], hist[i + horizon_days]
            raw = qty_near * mult * (b["near_close"] - a["near_close"]) - qty_far * mult * (b["far_close"] - a["far_close"])
            pnl_rows.append({"d": a["d"], "exit": b["d"], "pnl": sign * raw})
    latest_pnl = pnl_rows[-1]["pnl"] if pnl_rows else None
    return {
        "asset": instrument_id.upper(),
        "as_of_date": snap["as_of_date"],
        "near_contract": near_c,
        "far_contract": far_c,
        "direction": direction,
        "qty_near": qty_near,
        "qty_far": qty_far,
        "multiplier": mult,
        "multiplier_source": "code_constant",
        "current": current,
        "stats": stats,
        "history": hist,
        "holding_horizon_days": horizon_days,
        "latest_holding_pnl": latest_pnl,
        "holding_samples": len(pnl_rows),
        "pnl_formula": "sign * (q_near * M * dF_near - q_far * M * dF_far)",
        "definitions": {
            "spread": "F_near - F_far",
            "log_spread": "ln(F_near / F_far)",
            "direction": "long_near_short_far and short_near_long_far have opposite P&L",
        },
        "source_db": db.name,
        "status": "ok",
    }


def build_momentum(
    instrument_id: str,
    as_of: str,
    start: str,
    end: str,
    *,
    near: Optional[str] = None,
    far: Optional[str] = None,
    lookback: int = 63,
    unit: str = "ann",
) -> Dict[str, Any]:
    snap = curve_snapshot(instrument_id, as_of, carry_mode="consecutive", unit=unit)
    if snap.get("status") != "ok":
        return snap
    contracts = snap["contracts"]
    if len(contracts) < 2:
        return {**snap, "status": "insufficient", "reason": "Need two listed contracts."}
    near_c = near or contracts[0]["contract"]
    far_c = far or contracts[1]["contract"]
    df, db = load_listed_futures(instrument_id)
    dates, by_code = _build_price_maps(df)
    expiry = _code_expiry_map(df)
    if near_c not in expiry or far_c not in expiry:
        return {"asset": instrument_id.upper(), "status": "invalid_pair", "reason": "Contract code is not on the listed tape."}
    # History needs dates before start so lookback exists.
    hist = _pair_history(dates, by_code, expiry, near_c, far_c, dates[0], end, unit)
    by_d = {r["d"]: r for r in hist}
    series = []
    date_index = {d: i for i, d in enumerate(dates)}
    for r in hist:
        if r["d"] < start or r["d"] > end:
            continue
        i = date_index[r["d"]]
        j = i - int(lookback)
        mom = None
        prev_ic = None
        if j >= 0:
            prev = by_d.get(dates[j])
            if prev and prev.get("implied_carry") is not None and r.get("implied_carry") is not None:
                prev_ic = prev["implied_carry"]
                mom = float(r["implied_carry"] - prev_ic)
        series.append({
            "d": r["d"],
            "implied_carry": r["implied_carry"],
            "momentum": mom,
            "near_contract": near_c,
            "far_contract": far_c,
        })
    # Constant-maturity momentum on 1M vs 3M interpolated prices.
    cm_series = []
    for d in dates:
        if d < start or d > end:
            continue
        day = _day_curve(df, d)
        cm = {p["tenor_m"]: p for p in constant_maturity_curve(day, d, unit=unit)}
        p1, p3 = cm.get(1), cm.get(3)
        ic = None
        if p1 and p3 and p1.get("price") and p3.get("price"):
            ic = annualized_implied(p1["price"], p3["price"], p3["tau"] - p1["tau"], unit=unit)
        cm_series.append({"d": d, "implied_carry": ic, "flag": None if ic is not None else "insufficient_coverage"})
    cm_by = {r["d"]: r for r in cm_series}
    for r in cm_series:
        i = date_index[r["d"]]
        j = i - int(lookback)
        r["momentum"] = None
        if j >= 0:
            prev = cm_by.get(dates[j])
            if prev and prev.get("implied_carry") is not None and r.get("implied_carry") is not None:
                r["momentum"] = float(r["implied_carry"] - prev["implied_carry"])

    current = series[-1] if series else None
    level_hist = [r["implied_carry"] for r in series if r.get("implied_carry") is not None]
    stats = _hist_stats(level_hist, None if not current else current.get("implied_carry"))
    quadrant = []
    for r in series:
        if r.get("implied_carry") is None or r.get("momentum") is None or stats.get("mean") is None:
            continue
        high = r["implied_carry"] >= stats["mean"]
        improving = r["momentum"] >= 0
        if high and improving:
            regime = "high_carry_improving"
        elif high and not improving:
            regime = "high_carry_deteriorating"
        elif (not high) and improving:
            regime = "low_carry_improving"
        else:
            regime = "low_carry_deteriorating"
        quadrant.append({
            "d": r["d"],
            "implied_carry": r["implied_carry"],
            "momentum": r["momentum"],
            "regime": regime,
        })
    return {
        "asset": instrument_id.upper(),
        "as_of_date": snap["as_of_date"],
        "near_contract": near_c,
        "far_contract": far_c,
        "lookback": int(lookback),
        "unit": unit,
        "fixed_pair_series": series,
        "constant_maturity_series": cm_series,
        "current": current,
        "level_stats": stats,
        "quadrant": quadrant[-1] if quadrant else None,
        "quadrant_history": quadrant,
        "definitions": {
            "fixed_pair_momentum": "IC of the same two contract codes today minus the same codes L sessions earlier.",
            "constant_maturity_momentum": "IC of interpolated 1M vs 3M today minus L sessions earlier.",
            "rank_warning": "Dynamic F-rank momentum is not used.",
        },
        "conditional_returns": {
            "status": "unavailable",
            "reason": "Conditional subsequent-return analysis is deferred to the backtest phase.",
        },
        "source_db": db.name,
        "status": "ok",
    }
