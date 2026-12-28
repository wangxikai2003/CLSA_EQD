"""Carry research engine — listed futures roll yield (GS-aligned).

Definitions (Phase 1)
---------------------
Day-count: ACT/365.25. Prices: futures ``close`` only (repo convention).

``carry_mode=vs_anchor`` (default)
    IC_k(t) = ln(F_0 / F_k) / ΔT_{0,k}

``carry_mode=consecutive`` (GS Daily Selective local)
    IC_k(t) = ln(F_{k-1} / F_k) / ΔT_{k-1,k}
    Rank F1 has no predecessor → implied_carry=None, flag ``anchor``.

Carry momentum: Mom_k(t) = IC_k(t) - IC_k(t - L), default L ≈ 63 sessions.

Realised carry (same pair / same contract codes):
    RC = [ln(F_ref_exit/F_ref_entry) - ln(F_tgt_exit/F_tgt_entry)] / hold_years
    Incomplete windows flagged ``incomplete_forward``; never swap contract codes.

Spread: default Realised - Implied. ``deseasonalize`` is Phase-2 identity hook.

Data: freshest SQLite first; continuous / c1 / non-YYMM filtered out.
"""
from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

DAY_COUNT = 365.25
MIN_DELTA_T = 1.0 / DAY_COUNT
DEFAULT_MIN_DTE = 5
DEFAULT_MOM_LOOKBACK = 63
_YYMM_RE = re.compile(r"^\d{4}$")
# Chinese listed codes end with YYMM. Overseas listed codes use a month letter.
_CN_LISTED_RE = re.compile(r"(?i)^[A-Z]{1,3}\d{4}$")
_OS_LISTED_RE = re.compile(r"(?i)^(?:ES|NQ|CL|GC|HG)[FGHJKMNQUVXZ]\d{2}$")


def third_friday(ym: str) -> pd.Timestamp:
    y = 2000 + int(str(ym)[:2])
    m = int(str(ym)[2:])
    days = pd.date_range(f"{y}-{m:02d}-01", periods=31, freq="D")
    days = days[days.month == m]
    fridays = days[days.day_of_week == 4]
    return fridays[2] if len(fridays) >= 3 else days[-1]


def month_end(ym: str) -> pd.Timestamp:
    y = 2000 + int(str(ym)[:2])
    m = int(str(ym)[2:])
    days = pd.date_range(f"{y}-{m:02d}-01", periods=31, freq="D")
    return days[days.month == m][-1]


def _years_between(d0: str, d1: str) -> float:
    return (pd.Timestamp(d1) - pd.Timestamp(d0)).days / DAY_COUNT


@dataclass(frozen=True)
class InstrumentSpec:
    id: str
    asset_class: str
    name: str
    db_product: str
    expiry: str
    status: str
    db_priority: Tuple[str, ...]
    reason: str = ""


CARRY_INSTRUMENTS: Dict[str, InstrumentSpec] = {
    "IF": InstrumentSpec("IF", "a_shares", "CSI 300", "IO", "third_friday", "available", ("cffex_vol.sqlite",)),
    "IH": InstrumentSpec("IH", "a_shares", "SSE 50", "HO", "third_friday", "available", ("cffex_vol.sqlite",)),
    "IM": InstrumentSpec("IM", "a_shares", "CSI 1000", "MO", "third_friday", "available", ("cffex_vol.sqlite",)),
    "IC": InstrumentSpec("IC", "a_shares", "CSI 500", "IC", "third_friday", "pending", (), "No IC futures_eod in local sqlite"),
    "HSI": InstrumentSpec("HSI", "hk_equities", "Hang Seng", "HSI", "third_friday", "pending", (), "No HSI futures_eod locally"),
    "HHI": InstrumentSpec("HHI", "hk_equities", "H-shares Index", "HHI", "third_friday", "pending", (), "No HHI futures_eod locally"),
    "ES": InstrumentSpec("ES", "us_equities", "S&P 500 E-mini", "ES", "third_friday", "available", ("overseas_vol.sqlite", "commodity_vol_es.sqlite")),
    "NQ": InstrumentSpec("NQ", "us_equities", "Nasdaq-100 E-mini", "NQ", "third_friday", "pending", (), "No NQ futures_eod locally"),
    "AU": InstrumentSpec("AU", "gold", "SHFE Gold", "AU", "month_end", "available", ("commodity_vol_au.sqlite", "commodity_fut.sqlite")),
    "GC": InstrumentSpec("GC", "gold", "COMEX Gold", "GC", "month_end", "available", ("overseas_vol.sqlite", "commodity_vol_gc.sqlite")),
    "CU": InstrumentSpec("CU", "copper", "SHFE Copper", "CU", "month_end", "available", ("commodity_vol_cu.sqlite", "commodity_fut.sqlite")),
    "HG": InstrumentSpec("HG", "copper", "COMEX Copper", "HG", "month_end", "pending", (), "No HG futures_eod locally"),
    "SC": InstrumentSpec("SC", "energy", "INE Crude", "SC", "month_end", "available", ("commodity_vol_sc.sqlite", "commodity_fut.sqlite")),
    "CL": InstrumentSpec("CL", "energy", "NYMEX WTI", "CL", "month_end", "available", ("overseas_vol.sqlite", "commodity_vol_cl.sqlite")),
}

ASSET_CLASS_LABELS = {
    "a_shares": "A-Shares",
    "hk_equities": "HK Equities",
    "us_equities": "US Equities",
    "gold": "Gold",
    "copper": "Copper",
    "energy": "Energy",
}

# Code constants used by other engines. Not a contract-spec table.
CONTRACT_MULTIPLIERS = {
    "IF": 300.0,
    "IH": 300.0,
    "IM": 200.0,
    "AU": 1000.0,
    "CU": 5.0,
    "SC": 1000.0,
    "GC": 100.0,
    "CL": 1000.0,
    "ES": 50.0,
}

_LISTED_CACHE: Dict[Tuple[str, str, float], Tuple[pd.DataFrame, Path]] = {}


def _resolve_named(name: str) -> Optional[Path]:
    try:
        from data_paths import resolve
        return resolve(name)
    except Exception:
        root = Path(__file__).resolve().parents[2]
        for d in (root / "data", Path("/app/data")):
            p = d / name
            if p.exists() and p.stat().st_size > 0:
                return p
        return None


def resolve_instrument_db(spec: InstrumentSpec) -> Optional[Path]:
    for name in spec.db_priority:
        p = _resolve_named(name)
        if p is not None and p.exists() and p.stat().st_size > 0:
            return p
    return None


def _expiry_fn(kind: str):
    return third_friday if kind == "third_friday" else month_end


def _is_listed_row(wind_code: str, contract_ym: str) -> bool:
    ym = str(contract_ym or "").strip()
    if not _YYMM_RE.match(ym):
        return False
    code = str(wind_code or "")
    base = code.split(".")[0]
    if _CN_LISTED_RE.match(base):
        return base[-4:] == ym
    if _OS_LISTED_RE.match(base):
        return True
    return False


def load_listed_futures(instrument_id: str) -> Tuple[pd.DataFrame, Path]:
    spec = CARRY_INSTRUMENTS.get(str(instrument_id).upper())
    if spec is None:
        raise KeyError(f"Unknown carry instrument: {instrument_id}")
    if spec.status != "available":
        raise FileNotFoundError(spec.reason or f"{spec.id} pending")
    db = resolve_instrument_db(spec)
    if db is None:
        raise FileNotFoundError(f"No sqlite for {spec.id}: {spec.db_priority}")

    cache_key = (spec.id, str(db), float(db.stat().st_mtime))
    cached = _LISTED_CACHE.get(cache_key)
    if cached is not None:
        return cached[0].copy(), cached[1]

    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        df = pd.read_sql(
            """
            SELECT trade_date, wind_code, contract_ym, close
              FROM futures_eod
             WHERE product=? AND close IS NOT NULL AND close > 0
             ORDER BY trade_date, contract_ym
            """,
            con,
            params=(spec.db_product,),
        )
    finally:
        con.close()

    if df.empty:
        raise FileNotFoundError(f"No futures_eod rows for {spec.id} in {db.name}")

    df["trade_date"] = df["trade_date"].astype(str).str[:10]
    df["contract_ym"] = df["contract_ym"].astype(str).str[:4]
    df["wind_code"] = df["wind_code"].astype(str)
    mask = [_is_listed_row(c, ym) for c, ym in zip(df["wind_code"], df["contract_ym"])]
    df = df.loc[mask].copy()
    if df.empty:
        raise FileNotFoundError(f"No listed YYMM contracts for {spec.id} in {db.name}")

    exp_fn = _expiry_fn(spec.expiry)
    df["expiry"] = df["contract_ym"].map(lambda ym: exp_fn(ym).strftime("%Y-%m-%d"))
    df = df[df["close"].astype(float) > 0]
    out = df.reset_index(drop=True)
    _LISTED_CACHE[cache_key] = (out, db)
    return out.copy(), db


def _latest_date(df: pd.DataFrame) -> Optional[str]:
    if df.empty:
        return None
    return str(df["trade_date"].max())


def _universe_stats(spec: InstrumentSpec) -> Dict[str, Any]:
    db = resolve_instrument_db(spec)
    if db is None:
        raise FileNotFoundError(f"No sqlite for {spec.id}: {spec.db_priority}")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            """
            SELECT trade_date, wind_code, contract_ym
              FROM futures_eod
             WHERE product=? AND close IS NOT NULL AND close > 0
            """,
            (spec.db_product,),
        ).fetchall()
    finally:
        con.close()
    listed = [
        (str(td)[:10], str(code))
        for td, code, ym in rows
        if _is_listed_row(str(code), str(ym or "")[:4])
    ]
    if not listed:
        raise FileNotFoundError(f"No listed YYMM contracts for {spec.id} in {db.name}")
    dates = [d for d, _ in listed]
    latest = max(dates)
    n_latest = len({code for d, code in listed if d == latest})
    return {
        "source_db": db.name,
        "latest_date": latest,
        "date_start": min(dates),
        "n_contracts_latest": n_latest,
    }


def universe_payload() -> Dict[str, Any]:
    classes: Dict[str, Dict[str, Any]] = {}
    instruments_out: List[Dict[str, Any]] = []
    for spec in CARRY_INSTRUMENTS.values():
        entry: Dict[str, Any] = {
            "id": spec.id,
            "asset_class": spec.asset_class,
            "asset_class_label": ASSET_CLASS_LABELS.get(spec.asset_class, spec.asset_class),
            "name": spec.name,
            "status": spec.status,
            "reason": spec.reason or None,
            "source_db": None,
            "latest_date": None,
            "date_start": None,
            "n_contracts_latest": None,
            "db_priority": list(spec.db_priority),
            "multiplier": CONTRACT_MULTIPLIERS.get(spec.id),
            "multiplier_source": "code_constant" if spec.id in CONTRACT_MULTIPLIERS else None,
            "expiry_estimated": True,
        }
        if spec.status == "available":
            try:
                entry.update(_universe_stats(spec))
            except Exception as e:
                entry["status"] = "unavailable"
                entry["reason"] = str(e)
        instruments_out.append(entry)
        ac = classes.setdefault(
            spec.asset_class,
            {"id": spec.asset_class, "label": ASSET_CLASS_LABELS.get(spec.asset_class, spec.asset_class), "instruments": []},
        )
        ac["instruments"].append(spec.id)

    return {
        "asset_classes": list(classes.values()),
        "instruments": instruments_out,
        "method": "Listed futures close; IC=ln(F_ref/F_tgt)/ΔT ACT/365.25; carry_mode=vs_anchor|consecutive; continuous/c1 filtered",
    }


def _day_curve(df: pd.DataFrame, as_of: str, *, min_dte: int = DEFAULT_MIN_DTE) -> pd.DataFrame:
    day = df[df["trade_date"] == as_of].copy()
    if day.empty:
        return day
    day = day.sort_values("expiry")
    day = day[day["expiry"] > as_of]
    day = day.drop_duplicates(subset=["expiry"], keep="first")
    day = day.reset_index(drop=True)
    if day.empty:
        return day
    day["cal_dte"] = (pd.to_datetime(day["expiry"]) - pd.Timestamp(as_of)).dt.days
    day["rank"] = np.arange(1, len(day) + 1)
    day["rank_label"] = day["rank"].map(lambda i: f"F{i}")
    return day


def _pick_anchor_idx(day: pd.DataFrame, anchor: str, min_dte: int) -> int:
    a = str(anchor or "F1").upper().strip()
    if a.startswith("F") and a[1:].isdigit():
        want = int(a[1:])
        eligible = day[day["cal_dte"] >= int(min_dte)]
        if eligible.empty:
            eligible = day
        el = eligible.reset_index(drop=True)
        idx_in_el = min(max(want - 1, 0), len(el) - 1)
        exp = el.loc[idx_in_el, "expiry"]
        hits = day.index[day["expiry"] == exp].tolist()
        return int(hits[0]) if hits else 0
    hits = day.index[
        (day["contract_ym"].astype(str) == a) | (day["wind_code"].astype(str).str.upper() == a)
    ].tolist()
    return int(hits[0]) if hits else 0


def annualized_implied(f_ref: float, f_tgt: float, delta_t: float, *, unit: str = "ann") -> Optional[float]:
    if f_ref is None or f_tgt is None or f_ref <= 0 or f_tgt <= 0:
        return None
    if delta_t is None or delta_t <= MIN_DELTA_T:
        return None
    if unit == "basis":
        return float((f_ref - f_tgt) / f_ref)
    return float(math.log(f_ref / f_tgt) / delta_t)


def _pair_for_rank(
    day: pd.DataFrame, rank_i: int, *, carry_mode: str, anchor_idx: int
) -> Tuple[Optional[int], Optional[int], List[str]]:
    flags: List[str] = []
    if rank_i < 0 or rank_i >= len(day):
        return None, None, ["out_of_range"]
    if carry_mode == "consecutive":
        if rank_i == 0:
            return None, rank_i, ["anchor"]
        return rank_i - 1, rank_i, flags
    if rank_i == anchor_idx:
        return None, rank_i, ["anchor"]
    ref_i, tgt_i = anchor_idx, rank_i
    if day.iloc[tgt_i]["expiry"] <= day.iloc[ref_i]["expiry"]:
        return None, rank_i, ["maturity_gap"]
    return ref_i, tgt_i, flags


def _implied_on_day(
    day: pd.DataFrame, *, carry_mode: str, anchor: str, min_dte: int, unit: str
) -> List[Dict[str, Any]]:
    if day.empty:
        return []
    anchor_idx = _pick_anchor_idx(day, anchor, min_dte)
    points: List[Dict[str, Any]] = []
    for i in range(len(day)):
        row = day.iloc[i]
        ref_i, tgt_i, flags = _pair_for_rank(day, i, carry_mode=carry_mode, anchor_idx=anchor_idx)
        point: Dict[str, Any] = {
            "contract": str(row["wind_code"]),
            "contract_ym": str(row["contract_ym"]),
            "expiry": str(row["expiry"]),
            "rank": int(row["rank"]),
            "rank_label": str(row["rank_label"]),
            "F": float(row["close"]),
            "F_ref": None,
            "ref_contract": None,
            "delta_t": None,
            "dte": int(row["cal_dte"]) if "cal_dte" in row and pd.notna(row["cal_dte"]) else None,
            "expiry_estimated": True,
            "implied_carry": None,
            "price_basis": None,
            "realised_carry": None,
            "fixed_pair_relative_return": None,
            "spread": None,
            "mom_3m": None,
            "flags": list(flags) + ["expiry_estimated"],
            "incomplete_forward": False,
        }
        if ref_i is None:
            points.append(point)
            continue
        ref = day.iloc[ref_i]
        f_ref = float(ref["close"])
        f = float(row["close"])
        dt = _years_between(str(ref["expiry"]), str(row["expiry"]))
        if dt <= MIN_DELTA_T:
            point["flags"] = list(set(point["flags"] + ["maturity_gap"]))
            points.append(point)
            continue
        point["F_ref"] = f_ref
        point["ref_contract"] = str(ref["wind_code"])
        point["delta_t"] = float(dt)
        point["implied_carry"] = annualized_implied(f_ref, f, dt, unit=unit)
        point["price_basis"] = annualized_implied(f_ref, f, dt, unit="basis")
        points.append(point)
    return points


def _build_price_maps(df: pd.DataFrame) -> Tuple[List[str], Dict[str, Dict[str, float]]]:
    dates = sorted(df["trade_date"].unique().tolist())
    by: Dict[str, Dict[str, float]] = {}
    for td, g in df.groupby("trade_date"):
        by[str(td)] = {str(r.wind_code): float(r.close) for r in g.itertuples(index=False)}
    return dates, by


def _horizon_calendar_days(horizon: str) -> Optional[int]:
    h = str(horizon or "1M").upper()
    if h in ("1M", "21D"):
        return 30
    if h in ("3M", "63D"):
        return 91
    if h in ("ROLL", "ROLL_TO_EXPIRY", "EXPIRY"):
        return None
    if h.endswith("D") and h[:-1].isdigit():
        return int(h[:-1])
    return 30


def realised_for_pair(
    dates: Sequence[str],
    by_date_code: Dict[str, Dict[str, float]],
    entry_date: str,
    ref_code: str,
    tgt_code: str,
    *,
    horizon: str,
    ref_expiry: str,
    tgt_expiry: str,
    unit: str = "ann",
) -> Tuple[Optional[float], bool, Optional[str]]:
    if entry_date not in by_date_code:
        return None, True, None
    f_ref0 = by_date_code[entry_date].get(ref_code)
    f_tgt0 = by_date_code[entry_date].get(tgt_code)
    if not f_ref0 or not f_tgt0 or f_ref0 <= 0 or f_tgt0 <= 0:
        return None, True, None

    h_days = _horizon_calendar_days(horizon)
    if h_days is None:
        near_exp = min(str(ref_expiry), str(tgt_expiry))
        target_exit = (pd.Timestamp(near_exp) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        target_exit = (pd.Timestamp(entry_date) + pd.Timedelta(days=int(h_days))).strftime("%Y-%m-%d")

    # Last trading session on/before target_exit in this instrument calendar.
    calendar_end: Optional[str] = None
    exit_date: Optional[str] = None
    for d in dates:
        if d <= entry_date:
            continue
        if d > target_exit:
            break
        if d >= str(ref_expiry) or d >= str(tgt_expiry):
            break
        calendar_end = d
        px = by_date_code.get(d, {})
        if ref_code in px and tgt_code in px:
            exit_date = d

    if exit_date is None:
        return None, True, None

    f_ref1 = by_date_code[exit_date].get(ref_code)
    f_tgt1 = by_date_code[exit_date].get(tgt_code)
    if not f_ref1 or not f_tgt1 or f_ref1 <= 0 or f_tgt1 <= 0:
        return None, True, exit_date

    hold_y = _years_between(entry_date, exit_date)
    if hold_y <= MIN_DELTA_T:
        return None, True, exit_date
    r = math.log(f_ref1 / f_ref0) - math.log(f_tgt1 / f_tgt0)
    realised = float(r) if unit == "basis" else float(r / hold_y)
    # Incomplete only if we never reached the last trading day in the horizon
    # window (weekend/holiday gaps alone do not count as incomplete).
    incomplete = bool(calendar_end is not None and exit_date < calendar_end)
    # Also incomplete when the tape itself ends before the requested horizon:
    # i.e. no trading day exists near target_exit because sample ends early.
    if h_days is not None and dates:
        last_tape = dates[-1]
        if last_tape < target_exit and exit_date >= last_tape:
            incomplete = True
    return realised, incomplete, exit_date


def attach_realised_and_spread(
    points: List[Dict[str, Any]],
    day: pd.DataFrame,
    dates: Sequence[str],
    by_date_code: Dict[str, Dict[str, float]],
    as_of: str,
    *,
    carry_mode: str,
    anchor: str,
    min_dte: int,
    horizon: str,
    unit: str,
    spread_sign: str,
) -> List[Dict[str, Any]]:
    if day.empty:
        return points
    anchor_idx = _pick_anchor_idx(day, anchor, min_dte)
    out: List[Dict[str, Any]] = []
    for i, p in enumerate(points):
        q = dict(p)
        ref_i, tgt_i, _ = _pair_for_rank(day, i, carry_mode=carry_mode, anchor_idx=anchor_idx)
        if ref_i is None or tgt_i is None or q.get("implied_carry") is None:
            out.append(q)
            continue
        ref = day.iloc[ref_i]
        tgt = day.iloc[tgt_i]
        rc, incomplete, _exit = realised_for_pair(
            dates, by_date_code, as_of, str(ref["wind_code"]), str(tgt["wind_code"]),
            horizon=horizon, ref_expiry=str(ref["expiry"]), tgt_expiry=str(tgt["expiry"]), unit=unit,
        )
        q["realised_carry"] = rc
        q["fixed_pair_relative_return"] = rc
        q["incomplete_forward"] = bool(incomplete)
        if incomplete:
            q["flags"] = list(set(list(q.get("flags") or []) + ["incomplete_forward"]))
        if rc is not None and q.get("implied_carry") is not None:
            if spread_sign == "implied_minus_realised":
                q["spread"] = float(q["implied_carry"] - rc)
            else:
                q["spread"] = float(rc - q["implied_carry"])
        out.append(q)
    return out


def attach_momentum(
    points: List[Dict[str, Any]], hist_by_rank: Dict[int, Optional[float]]
) -> Tuple[List[Dict[str, Any]], Optional[str], Optional[str]]:
    best_c = worst_c = None
    best_v, worst_v = -1e100, 1e100
    out = []
    for p in points:
        q = dict(p)
        ic = q.get("implied_carry")
        prev = hist_by_rank.get(int(q["rank"]))
        if ic is not None and prev is not None:
            mom = float(ic - prev)
            q["mom_3m"] = mom
            if mom > best_v:
                best_v, best_c = mom, q["contract"]
            if mom < worst_v:
                worst_v, worst_c = mom, q["contract"]
        else:
            q["mom_3m"] = None
        out.append(q)
    return out, best_c, worst_c


def _trading_dates_on_or_before(dates: Sequence[str], as_of: str, n_back: int) -> Optional[str]:
    if as_of not in dates:
        prior = [d for d in dates if d <= as_of]
        if not prior:
            return None
        as_of = prior[-1]
    idx = list(dates).index(as_of)
    j = idx - int(n_back)
    if j < 0:
        return None
    return dates[j]


def build_curve(
    instrument_id: str,
    as_of: str,
    *,
    carry_mode: str = "vs_anchor",
    anchor: str = "F1",
    axis_mode: str = "expiry",
    momentum_lookback: int = DEFAULT_MOM_LOOKBACK,
    horizon: str = "1M",
    unit: str = "ann",
    spread_sign: str = "realised_minus_implied",
    min_dte: int = DEFAULT_MIN_DTE,
    deseasonalize: bool = False,
) -> Dict[str, Any]:
    _ = deseasonalize
    mode = "consecutive" if carry_mode == "consecutive" else "vs_anchor"
    df, db = load_listed_futures(instrument_id)
    dates, by_code = _build_price_maps(df)
    if as_of not in set(dates):
        prior = [d for d in dates if d <= as_of]
        if not prior:
            return {
                "asset": instrument_id.upper(),
                "as_of_date": as_of,
                "status": "empty",
                "points": [],
                "source_db": db.name,
            }
        as_of = prior[-1]

    day = _day_curve(df, as_of, min_dte=min_dte)
    points = _implied_on_day(day, carry_mode=mode, anchor=anchor, min_dte=min_dte, unit=unit)
    points = attach_realised_and_spread(
        points, day, dates, by_code, as_of,
        carry_mode=mode, anchor=anchor, min_dte=min_dte,
        horizon=horizon, unit=unit, spread_sign=spread_sign,
    )

    look_d = _trading_dates_on_or_before(dates, as_of, int(momentum_lookback))
    hist_by_rank: Dict[int, Optional[float]] = {}
    if look_d:
        day_l = _day_curve(df, look_d, min_dte=min_dte)
        pts_l = _implied_on_day(day_l, carry_mode=mode, anchor=anchor, min_dte=min_dte, unit=unit)
        hist_by_rank = {int(p["rank"]): p.get("implied_carry") for p in pts_l}
    points, best_mom, worst_mom = attach_momentum(points, hist_by_rank)

    aidx = _pick_anchor_idx(day, anchor, min_dte) if not day.empty else 0
    for p in points:
        if axis_mode == "rank":
            p["x"] = p["rank_label"]
        elif axis_mode == "tenor" and not day.empty:
            t0 = str(day.iloc[aidx]["expiry"])
            p["x"] = round(_years_between(t0, p["expiry"]) * 12.0, 2)
        else:
            p["x"] = p["expiry"]

    return {
        "asset": instrument_id.upper(),
        "as_of_date": as_of,
        "carry_mode": mode,
        "anchor": anchor,
        "axis_mode": axis_mode,
        "horizon": horizon,
        "unit": unit,
        "spread_sign": spread_sign,
        "momentum_lookback": int(momentum_lookback),
        "deseasonalize": bool(deseasonalize),
        "source_db": db.name,
        "latest_date": _latest_date(df),
        "points": points,
        "best_mom_contract": best_mom,
        "worst_mom_contract": worst_mom,
        "status": "ok",
    }


def build_multi_curve(assets: Sequence[str], as_of: str, **kwargs: Any) -> Dict[str, Any]:
    curves = []
    for a in assets:
        try:
            curves.append(build_curve(a, as_of, **kwargs))
        except KeyError:
            curves.append({"asset": a, "status": "unknown", "points": []})
        except FileNotFoundError as e:
            curves.append({"asset": a, "status": "pending", "reason": str(e), "points": []})
    meta_keys = ("carry_mode", "anchor", "axis_mode", "horizon", "unit", "deseasonalize")
    return {"as_of_date": as_of, "curves": curves, **{k: kwargs.get(k) for k in meta_keys}}


def build_panel(
    instrument_id: str,
    start: str,
    end: str,
    *,
    carry_mode: str = "vs_anchor",
    anchor: str = "F1",
    horizon: str = "1M",
    unit: str = "ann",
    spread_sign: str = "realised_minus_implied",
    tenor_focus: Optional[str] = None,
    min_dte: int = DEFAULT_MIN_DTE,
    momentum_lookback: int = DEFAULT_MOM_LOOKBACK,
    deseasonalize: bool = False,
    max_dates: int = 400,
) -> Dict[str, Any]:
    _ = deseasonalize
    mode = "consecutive" if carry_mode == "consecutive" else "vs_anchor"
    df, db = load_listed_futures(instrument_id)
    dates, by_code = _build_price_maps(df)
    sel = [d for d in dates if start <= d <= end]
    if len(sel) > max_dates:
        idx = np.linspace(0, len(sel) - 1, max_dates).astype(int)
        sel = [sel[i] for i in idx]

    focus = str(tenor_focus or "F2").upper()
    implied_rows: List[Dict[str, Any]] = []
    realised_rows: List[Dict[str, Any]] = []
    spread_rows: List[Dict[str, Any]] = []
    series: List[Dict[str, Any]] = []
    ics: List[float] = []
    rcs: List[float] = []
    sps: List[float] = []
    hits = 0
    n_cmp = 0

    for d in sel:
        day = _day_curve(df, d, min_dte=min_dte)
        pts = _implied_on_day(day, carry_mode=mode, anchor=anchor, min_dte=min_dte, unit=unit)
        pts = attach_realised_and_spread(
            pts, day, dates, by_code, d,
            carry_mode=mode, anchor=anchor, min_dte=min_dte,
            horizon=horizon, unit=unit, spread_sign=spread_sign,
        )
        look_d = _trading_dates_on_or_before(dates, d, int(momentum_lookback))
        hist_by_rank: Dict[int, Optional[float]] = {}
        if look_d:
            day_l = _day_curve(df, look_d, min_dte=min_dte)
            pts_l = _implied_on_day(day_l, carry_mode=mode, anchor=anchor, min_dte=min_dte, unit=unit)
            hist_by_rank = {int(p["rank"]): p.get("implied_carry") for p in pts_l}
        pts, _, _ = attach_momentum(pts, hist_by_rank)

        for p in pts:
            base = {
                "d": d,
                "tenor": p["rank_label"],
                "contract": p["contract"],
                "expiry": p["expiry"],
                "incomplete_forward": p.get("incomplete_forward", False),
                "flags": p.get("flags") or [],
            }
            implied_rows.append({**base, "v": p.get("implied_carry")})
            realised_rows.append({**base, "v": p.get("realised_carry")})
            spread_rows.append({**base, "v": p.get("spread")})

        focus_pt = next((p for p in pts if p["rank_label"] == focus), None)
        if focus_pt is None:
            focus_pt = next((p for p in pts if p.get("implied_carry") is not None), pts[0] if pts else None)
        if focus_pt:
            series.append({
                "d": d,
                "implied": focus_pt.get("implied_carry"),
                "realised": focus_pt.get("realised_carry"),
                "spread": focus_pt.get("spread"),
                "contract": focus_pt.get("contract"),
                "incomplete_forward": focus_pt.get("incomplete_forward", False),
            })
            if (
                not focus_pt.get("incomplete_forward")
                and focus_pt.get("implied_carry") is not None
                and focus_pt.get("realised_carry") is not None
            ):
                ics.append(float(focus_pt["implied_carry"]))
                rcs.append(float(focus_pt["realised_carry"]))
                if focus_pt.get("spread") is not None:
                    sps.append(float(focus_pt["spread"]))
                n_cmp += 1
                if focus_pt["realised_carry"] >= focus_pt["implied_carry"]:
                    hits += 1

    latest_front = None
    best_tenor = None
    if sel:
        last_curve = build_curve(
            instrument_id, sel[-1], carry_mode=mode, anchor=anchor, horizon=horizon,
            unit=unit, spread_sign=spread_sign, min_dte=min_dte,
            momentum_lookback=momentum_lookback, deseasonalize=deseasonalize,
        )
        pts = last_curve.get("points") or []
        for p in pts:
            if p.get("implied_carry") is not None:
                latest_front = p["implied_carry"]
                break
        best = None
        for p in pts:
            ic = p.get("implied_carry")
            if ic is None:
                continue
            if best is None or ic > best[0]:
                best = (ic, p.get("rank_label") or p.get("contract"))
        best_tenor = best[1] if best else None

    return {
        "asset": instrument_id.upper(),
        "start_date": start,
        "end_date": end,
        "carry_mode": mode,
        "anchor": anchor,
        "horizon": horizon,
        "tenor_focus": focus,
        "unit": unit,
        "spread_sign": spread_sign,
        "deseasonalize": bool(deseasonalize),
        "source_db": db.name,
        "latest_date": _latest_date(df),
        "implied_panel": implied_rows,
        "realised_panel": realised_rows,
        "spread_panel": spread_rows,
        "spread_series": series,
        "kpis": {
            "latest_front_carry": latest_front,
            "best_carry_tenor": best_tenor,
            "avg_implied": float(np.mean(ics)) if ics else None,
            "avg_realised": float(np.mean(rcs)) if rcs else None,
            "avg_spread": float(np.mean(sps)) if sps else None,
            "hit_rate": float(hits / n_cmp) if n_cmp else None,
            "n_complete": n_cmp,
        },
        "status": "ok",
    }
