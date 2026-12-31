"""QIS systematic strategy backtests."""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional

import pandas as pd
from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import StreamingResponse

from api.v1 import synth_tenors as st

router = APIRouter(tags=["qis"])

_INITIAL_NAV = 100_000_000.0
_SLIPPAGE = 2e-4  # 2bp
_FEE = 0.0023 / 100.0  # 0.0023%
_COST_RATE = _SLIPPAGE + _FEE
_ANN = 252

_cache: Dict[str, Any] = {"key": None, "payload": None}


def _data_source_key():
    """Stable watermark: prefer max(option_iv.trade_date); mtime only as fallback.

    LIVE/GCS downloads change file mtime on every cold instance and would otherwise
    invalidate the whole QIS READY pool.
    """
    from api.v1 import qis_results_store as qrs
    from data_paths import index_spot
    from storage.cache_key import compute_data_watermark

    db = st._equity_db()
    latest: Optional[str] = None
    try:
        import sqlite3

        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT MAX(trade_date) FROM option_iv").fetchone()
            if row and row[0]:
                latest = str(row[0])[:10]
        finally:
            con.close()
    except Exception:
        latest = None
    if latest:
        return compute_data_watermark(latest_trade_date=latest)
    spot = index_spot()
    if spot is None or not spot.exists():
        spot = next((p for p in st._SPOT_CANDIDATES if p.exists()), None)
    return compute_data_watermark(fallback_source_key=qrs.source_key(db, spot))


def _ensure_hom(
    *,
    strategy_id: str,
    src: str,
    refresh: bool,
    universe: str,
    rebalance: str,
    preset: str,
    inventory_mode: str,
    deferred_tenor: str,
    n_roll: int,
    dte_min: int,
    dte_max: int,
    min_moneyness: Optional[float],
    max_moneyness: Optional[float],
    depth_mode: str,
    sigma_k: Optional[float],
    put_lev_cap: Optional[float],
    stress_cap: Optional[float],
    shock_pct: Optional[float],
    option_fee_pct: float,
    option_slippage_pct: float,
    corridor_preset: Optional[str] = None,
) -> Dict[str, Any]:
    from api.v1 import qis_results_store as qrs
    from engine.hom import (
        CACHE_SIDE,
        CACHE_SPREAD,
        STRATEGY_IDS,
        cache_tenor_for,
        hom_cache_sig,
        normalize_inventory_mode,
        normalize_rebalance,
        normalize_universe,
        run_hom,
    )
    from engine.hom.strategies import resolve_depth_and_risk, resolve_min_mid_tick

    if strategy_id not in STRATEGY_IDS:
        raise HTTPException(404, f"unknown HOM strategy {strategy_id}")
    try:
        uni = normalize_universe(universe)
        rb = normalize_rebalance(rebalance)
        inv = normalize_inventory_mode(inventory_mode, rebalance=rb)
        resolved = resolve_depth_and_risk(
            strategy_id,
            preset,
            min_moneyness=min_moneyness,
            max_moneyness=max_moneyness,
            put_lev_cap=put_lev_cap,
            stress_cap=stress_cap,
            shock_pct=shock_pct,
            corridor_preset=corridor_preset,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    cache_tenor = cache_tenor_for(uni)
    def_tenor = deferred_tenor or str(resolved.get("deferred_tenor") or "2M")
    sig = hom_cache_sig(
        strategy_id,
        universe=uni,
        rebalance=rb,
        preset=str(resolved["preset"]),
        put_lev_cap=float(resolved["put_lev_cap"]),
        stress_cap=float(resolved["stress_cap"]),
        shock_pct=float(resolved["shock_pct"]),
        min_moneyness=float(resolved["min_moneyness"]),
        max_moneyness=float(resolved["max_moneyness"]),
        inventory_mode=inv,
        deferred_tenor=str(def_tenor),
        n_roll=int(n_roll),
        option_fee_pct=float(option_fee_pct),
        option_slippage_pct=float(option_slippage_pct),
        min_mid_tick=resolve_min_mid_tick(uni, strategy_id, preset, None),
    )
    mem_key = (
        strategy_id,
        252,
        src,
        _INITIAL_NAV,
        cache_tenor,
        CACHE_SIDE,
        CACHE_SPREAD,
        sig,
    )
    if not refresh:
        hit = qrs.get_cached(
            strategy_id,
            252,
            _INITIAL_NAV,
            src,
            tenor_pair=cache_tenor,
            side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD,
            signal_mode=sig,
        )
        if hit is not None:
            return hit
        mem = _cache.get("hom_map") or {}
        if mem_key in mem:
            return qrs.attach_cache_meta(
                mem[mem_key],
                hit=True,
                source="memory",
                source_key=src,
                tenor_pair=cache_tenor,
                side_mode=CACHE_SIDE,
                spread_mode=CACHE_SPREAD,
                signal_mode=sig,
            )
    try:
        payload = run_hom(
            strategy_id,
            initial_nav=_INITIAL_NAV,
            universe=uni,
            rebalance=rb,
            preset=preset,
            inventory_mode=inv,
            deferred_tenor=def_tenor,
            n_roll=int(n_roll),
            dte_min=int(dte_min),
            dte_max=int(dte_max),
            min_moneyness=min_moneyness,
            max_moneyness=max_moneyness,
            depth_mode=depth_mode,
            sigma_k=sigma_k,
            put_lev_cap=put_lev_cap,
            stress_cap=stress_cap,
            shock_pct=shock_pct,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            corridor_preset=corridor_preset,
        )
    except FileNotFoundError as e:
        qrs.mark_cache_failed(
            strategy_id, 252, _INITIAL_NAV, src,
            tenor_pair=cache_tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(503, str(e)) from e
    except Exception as e:
        qrs.mark_cache_failed(
            strategy_id, 252, _INITIAL_NAV, src,
            tenor_pair=cache_tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(500, f"{strategy_id} failed: {e}") from e
    qrs.put_cached(
        strategy_id,
        252,
        _INITIAL_NAV,
        src,
        payload,
        tenor_pair=cache_tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )
    clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    mem = _cache.get("hom_map") or {}
    mem[mem_key] = clean
    _cache["hom_map"] = mem
    return qrs.attach_cache_meta(
        payload,
        hit=False,
        source="miss",
        source_key=src,
        persisted=True,
        tenor_pair=cache_tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
        data_watermark=src,
    )



def _attach_call_skew_iv_history(
    payload: Dict[str, Any],
    *,
    universe: str,
    target_otm_delta: float,
) -> Dict[str, Any]:
    """Fill near-month ATM / OTM IV series when a cached Call Skew payload lacks them."""
    hist = payload.get("iv_history") if isinstance(payload, dict) else None
    if (
        isinstance(hist, dict)
        and hist.get("call_skew_atm_iv")
        and hist.get("call_skew_iv_spread")
        and hist.get("call_skew_iv_spread_median")
    ):
        return payload
    if isinstance(hist, dict) and hist.get("call_skew_iv_spread") and not hist.get("call_skew_iv_spread_median"):
        try:
            from engine.call_skew_strategy import call_skew_spread_median_series

            payload = dict(payload)
            merged = dict(hist)
            merged["call_skew_iv_spread_median"] = call_skew_spread_median_series(
                hist.get("call_skew_iv_spread") or []
            )
            meta = dict(merged.get("call_skew_iv_meta") or {})
            meta.setdefault("spread_median_window", 252)
            meta.setdefault("spread_median_min_obs", 20)
            meta.setdefault("spread_median", "prior finite spreads only")
            merged["call_skew_iv_meta"] = meta
            payload["iv_history"] = merged
            if merged.get("call_skew_atm_iv"):
                return payload
            hist = merged
        except Exception:
            pass
    try:
        from engine.call_skew_strategy import CallSkewEngine

        eng = CallSkewEngine(universe=universe, target_otm_delta=target_otm_delta)
        opt, spot, fut = eng._load()
        opt_by_day = {td: g.copy() for td, g in opt.groupby("trade_date")}
        fut_by_day = eng._fut_map(fut)
        existing_dates = hist.get("dates") if isinstance(hist, dict) else None
        if existing_dates:
            dates = [str(d)[:10] for d in existing_dates]
        else:
            dates = sorted(set(opt_by_day) & set(spot.index) & set(fut_by_day))
            params = payload.get("params") or {}
            start = params.get("start_date") or (payload.get("summary") or {}).get("start")
            end = params.get("end_date") or (payload.get("summary") or {}).get("end")
            if start:
                dates = [d for d in dates if d >= str(start)[:10]]
            if end:
                dates = [d for d in dates if d <= str(end)[:10]]
        payload = dict(payload)
        merged = dict(hist) if isinstance(hist, dict) else {}
        if not merged.get("dates"):
            merged["dates"] = dates
        merged.update(eng.build_call_skew_iv_series(dates, opt_by_day))
        payload["iv_history"] = merged
    except Exception:
        pass
    return payload


def _call_skew_series_dates(payload: Dict[str, Any]) -> List[str]:
    hist = payload.get("iv_history") if isinstance(payload, dict) else None
    if isinstance(hist, dict) and hist.get("dates"):
        return [str(d)[:10] for d in hist.get("dates") or []]
    nav = payload.get("nav") if isinstance(payload, dict) else None
    dates: List[str] = []
    if isinstance(nav, list):
        for row in nav:
            if isinstance(row, dict) and row.get("d"):
                dates.append(str(row.get("d"))[:10])
            elif isinstance(row, dict) and row.get("date"):
                dates.append(str(row.get("date"))[:10])
            elif isinstance(row, dict) and row.get("trade_date"):
                dates.append(str(row.get("trade_date"))[:10])
    return dates


def _attach_call_skew_open_daily(
    payload: Dict[str, Any],
    *,
    strategy_id: str,
    src: str,
    cache_tenor: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
) -> Dict[str, Any]:
    """Attach per-day open flags for the stats panel. Does not change the cached default payload.

    Filtered runs already carry engine ``call_skew_open_daily``. Unfiltered cache
    responses omit ``trade_blotter``, so open days are read from that run's stored
    blotter (the engine's actual opens), not recomputed from IV spread.
    """
    if not isinstance(payload, dict):
        return payload
    existing = payload.get("call_skew_open_daily")
    if isinstance(existing, dict) and existing.get("dates") and existing.get("opened"):
        return payload

    from api.v1 import qis_results_store as qrs

    open_dates = set()
    blotter = payload.get("trade_blotter") or []
    if blotter:
        for row in blotter:
            if str(row.get("action_type") or "") != "OPEN_NEW_VINTAGE":
                continue
            day = str(row.get("trade_date") or "")[:10]
            if day:
                open_dates.add(day)
    else:
        open_dates = set(
            qrs.call_skew_open_dates(
                strategy_id,
                252,
                _INITIAL_NAV,
                cache_tenor,
                side_mode,
                spread_mode,
                signal_mode,
                src_key=src,
            )
        )

    dates = _call_skew_series_dates(payload)
    seen = set(dates)
    for day in sorted(open_dates):
        if day not in seen:
            dates.append(day)
            seen.add(day)
    dates = sorted(dates)

    hist = payload.get("iv_history") if isinstance(payload.get("iv_history"), dict) else {}
    spread_by_date = {}
    hist_dates = hist.get("dates") or []
    hist_spread = hist.get("call_skew_iv_spread") or []
    for i, raw in enumerate(hist_dates):
        if i >= len(hist_spread):
            break
        val = hist_spread[i]
        if val is None:
            continue
        try:
            num = float(val)
        except (TypeError, ValueError):
            continue
        if num == num:
            spread_by_date[str(raw)[:10]] = num

    opened = []
    filtered = []
    spread = []
    reason = []
    for day in dates:
        is_open = 1 if day in open_dates else 0
        opened.append(is_open)
        filtered.append(0)
        spread.append(spread_by_date.get(day) if is_open else None)
        reason.append("open" if is_open else None)

    out = dict(payload)
    out["call_skew_open_daily"] = {
        "dates": dates,
        "opened": opened,
        "filtered": filtered,
        "spread": spread,
        "reason": reason,
        "note": "unfiltered open days come from this run's stored OPEN_NEW_VINTAGE blotter",
    }
    return out


def _attach_vol_rv_iv_history(payload: Dict[str, Any], *, universe: str, target_otm_delta: float) -> Dict[str, Any]:
    """Fill iv_history for cached payloads that predate the chart field."""
    hist = payload.get("iv_history") if isinstance(payload, dict) else None
    if isinstance(hist, dict) and hist.get("dates"):
        return payload
    try:
        from engine.csi300_vol_rv_strategy import Csi300VolRvEngine

        eng = Csi300VolRvEngine(universe=universe, target_otm_delta=target_otm_delta)
        opt, spot, fut = eng._load()
        opt_by_day = {td: g.copy() for td, g in opt.groupby("trade_date")}
        fut_by_day = eng._fut_map(fut)
        dates = sorted(set(opt_by_day) & set(spot.index) & set(fut_by_day))
        params = payload.get("params") or {}
        start = params.get("start_date") or (payload.get("summary") or {}).get("start")
        end = params.get("end_date") or (payload.get("summary") or {}).get("end")
        if start:
            dates = [d for d in dates if d >= str(start)[:10]]
        if end:
            dates = [d for d in dates if d <= str(end)[:10]]
        payload = dict(payload)
        payload["iv_history"] = eng._build_iv_history(dates, opt_by_day, spot)
    except Exception:
        # Chart is optional; never fail the NAV payload.
        pass
    return payload


def _ensure_vol_rv(
    *,
    src: str,
    refresh: bool,
    universe: str,
    tilt: str,
    target_otm_delta: float,
    long_delta_threshold: float,
    hedger_mode: str,
    lambda_tilt: Optional[float],
    l_min: Optional[float],
    l_max: Optional[float],
    book_mode: Optional[str],
    short_structure: Optional[str],
    short_strike_mode: Optional[str],
    option_fee_pct: float,
    option_slippage_pct: float,
    futures_fee_pct: float,
    futures_slippage_pct: float,
    ablation: bool,
    fix_tc: float = 0.0,
    use_vol_bump_tc: bool = False,
    catalog_strategy_id: str = "csi300_vol_rv",
) -> Dict[str, Any]:
    from api.v1 import qis_results_store as qrs
    from engine.csi300_vol_rv_strategy import (
        CACHE_SIDE,
        CACHE_SPREAD,
        cache_tenor_for,
        normalize_book_mode,
        normalize_short_strike_mode,
        normalize_short_structure,
        normalize_tilt,
        normalize_universe,
        run_csi300_vol_rv,
        vol_rv_cache_sig,
        vol_rv_cache_strategy_id,
        vol_rv_forced_short_strike_mode,
        vol_rv_leverage_defaults,
    )

    try:
        t = normalize_tilt(tilt)
        uni = normalize_universe(universe)
        bm = normalize_book_mode(book_mode, t)
        ss = normalize_short_structure(short_structure)
        forced = vol_rv_forced_short_strike_mode(catalog_strategy_id)
        sk = normalize_short_strike_mode(forced if forced is not None else short_strike_mode)
        dlam, dlo, dhi = vol_rv_leverage_defaults(t, sk, catalog_strategy_id)
        if lambda_tilt is None:
            lambda_tilt = dlam
        if l_min is None:
            l_min = dlo
        if l_max is None:
            l_max = dhi
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    cache_tenor = cache_tenor_for(uni)
    hm = str(hedger_mode or "eod_close").strip().lower()
    if hm not in ("eod_close", "eod", "close", "intraday_curve", "intraday", "curve"):
        raise HTTPException(400, f"unknown hedger_mode {hedger_mode!r}")
    run_hm = "eod_close"
    sig = vol_rv_cache_sig(
        t,
        target_otm_delta,
        long_delta_threshold,
        hm if hm.startswith("intraday") else run_hm,
        lambda_tilt,
        l_min,
        l_max,
        uni,
        bm,
        ss,
        sk,
        ablation=bool(ablation),
        option_fee_pct=float(option_fee_pct),
        option_slippage_pct=float(option_slippage_pct),
        futures_fee_pct=float(futures_fee_pct),
        futures_slippage_pct=float(futures_slippage_pct),
        fix_tc=float(fix_tc),
        use_vol_bump_tc=bool(use_vol_bump_tc),
    )
    # Unified durable PK so ATM / OTM4 catalog ids share cache rows (separated by sk_*).
    strategy_id = vol_rv_cache_strategy_id(catalog_strategy_id)
    mem_key = (
        strategy_id,
        252,
        src,
        _INITIAL_NAV,
        cache_tenor,
        CACHE_SIDE,
        CACHE_SPREAD,
        sig,
    )
    if not refresh:
        try:
            hit = qrs.get_cached(
                strategy_id,
                252,
                _INITIAL_NAV,
                src,
                tenor_pair=cache_tenor,
                side_mode=CACHE_SIDE,
                spread_mode=CACHE_SPREAD,
                signal_mode=sig,
            )
        except Exception as e:
            # Propagate "still computing" as 503 so clients retry instead of
            # launching a second full Vol RV engine (OTM4 stampede / 600s 504).
            from storage.qis_hot_cache import QisCacheStillRunning

            if isinstance(e, QisCacheStillRunning):
                raise HTTPException(
                    503,
                    "Vol RV backtest still running for these params; retry shortly",
                ) from e
            raise
        if hit is not None:
            return _tag_vol_rv_catalog(
                _attach_vol_rv_iv_history(
                    hit, universe=uni, target_otm_delta=target_otm_delta
                ),
                catalog_strategy_id,
                sk,
            )
        mem = _cache.get("vol_rv_map") or {}
        if mem_key in mem:
            return _tag_vol_rv_catalog(
                _attach_vol_rv_iv_history(
                    qrs.attach_cache_meta(
                        mem[mem_key],
                        hit=True,
                        source="memory",
                        source_key=src,
                        tenor_pair=cache_tenor,
                        side_mode=CACHE_SIDE,
                        spread_mode=CACHE_SPREAD,
                        signal_mode=sig,
                    ),
                    universe=uni,
                    target_otm_delta=target_otm_delta,
                ),
                catalog_strategy_id,
                sk,
            )
    try:
        payload = run_csi300_vol_rv(
            initial_nav=_INITIAL_NAV,
            tilt=t,
            universe=uni,
            target_otm_delta=target_otm_delta,
            long_delta_threshold=long_delta_threshold,
            hedger_mode=run_hm,
            lambda_tilt=lambda_tilt,
            l_min=l_min,
            l_max=l_max,
            book_mode=bm,
            short_structure=ss,
            short_strike_mode=sk,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            run_ablation=bool(ablation),
        )
    except FileNotFoundError as e:
        qrs.mark_cache_failed(
            strategy_id, 252, _INITIAL_NAV, src,
            tenor_pair=cache_tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(503, str(e)) from e
    except Exception as e:
        qrs.mark_cache_failed(
            strategy_id, 252, _INITIAL_NAV, src,
            tenor_pair=cache_tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(500, f"csi300_vol_rv failed: {e}") from e
    qrs.put_cached(
        strategy_id,
        252,
        _INITIAL_NAV,
        src,
        payload,
        tenor_pair=cache_tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )
    clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    mem = _cache.get("vol_rv_map") or {}
    mem[mem_key] = clean
    _cache["vol_rv_map"] = mem
    out = qrs.attach_cache_meta(
        payload,
        hit=False,
        source="miss",
        source_key=src,
        persisted=True,
        tenor_pair=cache_tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )
    return _tag_vol_rv_catalog(out, catalog_strategy_id, sk)


def _call_skew_otm_delta(target_otm_delta: float) -> float:
    """Shared QIS query default is Vol RV 0.15; Call Skew default is 0.30."""
    raw = float(target_otm_delta)
    if abs(raw - 0.15) < 1e-12:
        return 0.30
    return raw


def _ensure_call_skew(
    *,
    src: str,
    refresh: bool,
    universe: str,
    target_otm_delta: float,
    long_delta_threshold: float,
    option_fee_pct: float,
    option_slippage_pct: float,
    futures_fee_pct: float,
    futures_slippage_pct: float,
    fix_tc: float = 0.0,
    use_vol_bump_tc: bool = False,
    vega_hedge_open: bool = False,
    iv_spread_filter_enabled: bool = False,
    iv_spread_max: float = 0.0,
    include_open_daily: bool = False,
) -> Dict[str, Any]:
    from api.v1 import qis_results_store as qrs
    from engine.call_skew_strategy import (
        CACHE_SIDE,
        CACHE_SPREAD,
        STRATEGY_ID,
        call_skew_cache_sig,
        call_skew_cache_tenor,
        run_call_skew,
    )
    from engine.csi300_vol_rv_strategy import normalize_universe

    try:
        uni = normalize_universe(universe)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    otm = _call_skew_otm_delta(target_otm_delta)
    cache_tenor = call_skew_cache_tenor(uni)
    sig = call_skew_cache_sig(
        universe=uni,
        target_otm_delta=otm,
        long_delta_threshold=float(long_delta_threshold),
        option_fee_pct=float(option_fee_pct),
        option_slippage_pct=float(option_slippage_pct),
        futures_fee_pct=float(futures_fee_pct),
        futures_slippage_pct=float(futures_slippage_pct),
        fix_tc=float(fix_tc),
        use_vol_bump_tc=bool(use_vol_bump_tc),
        vega_hedge_open=bool(vega_hedge_open),
        iv_spread_filter_enabled=bool(iv_spread_filter_enabled),
        iv_spread_max=float(iv_spread_max),
    )
    strategy_id = STRATEGY_ID
    mem_key = (
        strategy_id,
        252,
        src,
        _INITIAL_NAV,
        cache_tenor,
        CACHE_SIDE,
        CACHE_SPREAD,
        sig,
    )
    if not refresh:
        try:
            hit = qrs.get_cached(
                strategy_id,
                252,
                _INITIAL_NAV,
                src,
                tenor_pair=cache_tenor,
                side_mode=CACHE_SIDE,
                spread_mode=CACHE_SPREAD,
                signal_mode=sig,
            )
        except Exception as e:
            from storage.qis_hot_cache import QisCacheStillRunning

            if isinstance(e, QisCacheStillRunning):
                raise HTTPException(
                    503,
                    "Call Skew backtest still running for these params; retry shortly",
                ) from e
            raise
        if hit is not None:
            filled = _attach_call_skew_iv_history(
                hit, universe=uni, target_otm_delta=otm
            )
            if filled is not hit and (filled.get("iv_history") or {}).get("call_skew_atm_iv"):
                try:
                    qrs.put_cached(
                        strategy_id, 252, _INITIAL_NAV, src, filled,
                        tenor_pair=cache_tenor, side_mode=CACHE_SIDE,
                        spread_mode=CACHE_SPREAD, signal_mode=sig,
                    )
                except Exception:
                    pass
            if include_open_daily:
                filled = _attach_call_skew_open_daily(
                    filled,
                    strategy_id=strategy_id,
                    src=src,
                    cache_tenor=cache_tenor,
                    side_mode=CACHE_SIDE,
                    spread_mode=CACHE_SPREAD,
                    signal_mode=sig,
                )
            return filled
        mem = _cache.get("call_skew_map") or {}
        if mem_key in mem:
            mem[mem_key] = _attach_call_skew_iv_history(
                mem[mem_key], universe=uni, target_otm_delta=otm
            )
            attached = mem[mem_key]
            if include_open_daily:
                attached = _attach_call_skew_open_daily(
                    attached,
                    strategy_id=strategy_id,
                    src=src,
                    cache_tenor=cache_tenor,
                    side_mode=CACHE_SIDE,
                    spread_mode=CACHE_SPREAD,
                    signal_mode=sig,
                )
            return qrs.attach_cache_meta(
                attached,
                hit=True,
                source="memory",
                source_key=src,
                tenor_pair=cache_tenor,
                side_mode=CACHE_SIDE,
                spread_mode=CACHE_SPREAD,
                signal_mode=sig,
            )
    try:
        payload = run_call_skew(
            initial_nav=_INITIAL_NAV,
            universe=uni,
            target_otm_delta=otm,
            long_delta_threshold=float(long_delta_threshold),
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            vega_hedge_open=bool(vega_hedge_open),
            iv_spread_filter_enabled=bool(iv_spread_filter_enabled) and not bool(vega_hedge_open),
            iv_spread_max=float(iv_spread_max),
        )
    except FileNotFoundError as e:
        qrs.mark_cache_failed(
            strategy_id, 252, _INITIAL_NAV, src,
            tenor_pair=cache_tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(503, str(e)) from e
    except Exception as e:
        qrs.mark_cache_failed(
            strategy_id, 252, _INITIAL_NAV, src,
            tenor_pair=cache_tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(500, f"qis_call_skew failed: {e}") from e
    payload = _attach_call_skew_iv_history(
        payload, universe=uni, target_otm_delta=otm
    )
    qrs.put_cached(
        strategy_id,
        252,
        _INITIAL_NAV,
        src,
        payload,
        tenor_pair=cache_tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )
    clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    mem = _cache.get("call_skew_map") or {}
    mem[mem_key] = clean
    _cache["call_skew_map"] = mem
    response = payload
    if include_open_daily:
        response = _attach_call_skew_open_daily(
            payload,
            strategy_id=strategy_id,
            src=src,
            cache_tenor=cache_tenor,
            side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD,
            signal_mode=sig,
        )
    return qrs.attach_cache_meta(
        response,
        hit=False,
        source="miss",
        source_key=src,
        persisted=True,
        tenor_pair=cache_tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )


def _tag_vol_rv_catalog(
    payload: Dict[str, Any], catalog_strategy_id: str, short_strike_mode: str
) -> Dict[str, Any]:
    """Expose catalog strategy id/name while durable cache stays on csi300_vol_rv."""
    from engine.csi300_vol_rv_strategy import STRATEGY_ID_OTM4

    out = dict(payload)
    if catalog_strategy_id == STRATEGY_ID_OTM4:
        out["strategy_id"] = STRATEGY_ID_OTM4
        base = str(out.get("strategy_name") or "Vol RV")
        if "OTM4" not in base:
            out["strategy_name"] = f"{base} · OTM4 calls"
    params = dict(out.get("params") or {})
    params["short_strike_mode"] = short_strike_mode
    params["catalog_strategy_id"] = catalog_strategy_id
    out["params"] = params
    return out


def run_cross_calendar_carry(
    initial_nav: float = _INITIAL_NAV,
    slippage: float = _SLIPPAGE,
    fee: float = _FEE,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Listed overlapping IM/IH calendar vintages (Vol-RV style). See engine module."""
    from engine.cross_calendar_carry_strategy import (
        run_cross_calendar_carry as _run_listed,
    )

    try:
        return _run_listed(initial_nav=initial_nav, slippage=slippage, fee=fee, **kwargs)
    except FileNotFoundError as e:
        raise HTTPException(503, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e


def _ensure_tengbo_huiying(
    *,
    src: str,
    refresh: bool,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from api.v1 import qis_results_store as qrs
    from engine.tengbo_huiying_strategy import (
        CACHE_SIDE,
        CACHE_SPREAD,
        STRATEGY_IDS,
        run_tengbo,
        tengbo_cache_sig,
    )

    sid = STRATEGY_IDS[0]
    p = dict(params or {})
    sig = tengbo_cache_sig(p)
    tenor = str(p.get("variant") or "300_1000")
    mem_key = (sid, 252, src, _INITIAL_NAV, tenor, CACHE_SIDE, CACHE_SPREAD, sig)
    if not refresh:
        hit = qrs.get_cached(
            sid,
            252,
            _INITIAL_NAV,
            src,
            tenor_pair=tenor,
            side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD,
            signal_mode=sig,
        )
        if hit is not None:
            return hit
        mem = _cache.get("tengbo_map") or {}
        if mem_key in mem:
            return qrs.attach_cache_meta(
                mem[mem_key],
                hit=True,
                source="memory",
                source_key=src,
                tenor_pair=tenor,
                side_mode=CACHE_SIDE,
                spread_mode=CACHE_SPREAD,
                signal_mode=sig,
            )
    try:
        payload = run_tengbo(p)
    except FileNotFoundError as e:
        qrs.mark_cache_failed(
            sid, 252, _INITIAL_NAV, src,
            tenor_pair=tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(503, str(e)) from e
    except ValueError as e:
        qrs.mark_cache_failed(
            sid, 252, _INITIAL_NAV, src,
            tenor_pair=tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        qrs.mark_cache_failed(
            sid, 252, _INITIAL_NAV, src,
            tenor_pair=tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(500, f"tengbo_huiying failed: {e}") from e

    qrs.put_cached(
        sid,
        252,
        _INITIAL_NAV,
        src,
        payload,
        tenor_pair=tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )
    clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    mem = _cache.get("tengbo_map") or {}
    mem[mem_key] = clean
    _cache["tengbo_map"] = mem
    return qrs.attach_cache_meta(
        payload,
        hit=False,
        source="miss",
        source_key=src,
        persisted=True,
        tenor_pair=tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )


def _ensure_autocall_snowball(
    *,
    strategy_type: str,
    market: str,
    universe: str,
    src: str,
    refresh: bool,
    start: Optional[str] = None,
    end: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from api.v1 import qis_results_store as qrs
    from engine.autocall_snowball_strategy import (
        CACHE_SIDE,
        CACHE_SPREAD,
        autocall_cache_sig,
        cache_tenor_for,
        run_autocall_snowball,
        strategy_id_for,
    )

    sid = strategy_id_for(strategy_type)
    mkt = (market or "CN").upper()
    uni = universe or ("" if mkt == "CN" else "ES")
    p = dict(params or {})
    if start:
        p.setdefault("_start", start)
    if end:
        p.setdefault("_end", end)
    sig = autocall_cache_sig(strategy_type, mkt, uni, p)
    tenor = cache_tenor_for(mkt, uni)
    mem_key = (sid, 252, src, _INITIAL_NAV, tenor, CACHE_SIDE, CACHE_SPREAD, sig)
    if not refresh:
        hit = qrs.get_cached(
            sid,
            252,
            _INITIAL_NAV,
            src,
            tenor_pair=tenor,
            side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD,
            signal_mode=sig,
        )
        if hit is not None:
            return hit
        mem = _cache.get("autocall_map") or {}
        if mem_key in mem:
            return qrs.attach_cache_meta(
                mem[mem_key],
                hit=True,
                source="memory",
                source_key=src,
                tenor_pair=tenor,
                side_mode=CACHE_SIDE,
                spread_mode=CACHE_SPREAD,
                signal_mode=sig,
            )
    try:
        payload = run_autocall_snowball(
            strategy_type=strategy_type,
            market=mkt,
            universe=uni,
            start=start,
            end=end,
            params=params,
        )
    except FileNotFoundError as e:
        qrs.mark_cache_failed(
            sid, 252, _INITIAL_NAV, src,
            tenor_pair=tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(503, str(e)) from e
    except ValueError as e:
        qrs.mark_cache_failed(
            sid, 252, _INITIAL_NAV, src,
            tenor_pair=tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        qrs.mark_cache_failed(
            sid, 252, _INITIAL_NAV, src,
            tenor_pair=tenor, side_mode=CACHE_SIDE,
            spread_mode=CACHE_SPREAD, signal_mode=sig,
        )
        raise HTTPException(500, f"autocall_snowball failed: {e}") from e

    qrs.put_cached(
        sid,
        252,
        _INITIAL_NAV,
        src,
        payload,
        tenor_pair=tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )
    clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    mem = _cache.get("autocall_map") or {}
    mem[mem_key] = clean
    _cache["autocall_map"] = mem
    return qrs.attach_cache_meta(
        payload,
        hit=False,
        source="miss",
        source_key=src,
        persisted=True,
        tenor_pair=tenor,
        side_mode=CACHE_SIDE,
        spread_mode=CACHE_SPREAD,
        signal_mode=sig,
    )


@router.get("/strategies")
def list_strategies():
    from engine.calendar_vol_strategy import (
        SIDE_MODES,
        SIGNAL_MODES,
        SPREAD_MODES,
        TENOR_PAIRS,
        UNIVERSES,
    )

    cal = [
        {
            "id": u["strategy_id"],
            "name": u["strategy_name"],
            "status": "live",
            "blurb": (
                f"{u['index_name']} Calendar Vol ATM CT-IV; tenor 3M−6M | 1M−3M; "
                f"side both | long_only | short_only; spread iv | iv2; "
                f"signal quantile | garch_z | regime | regime_momentum | regime_fade | regime2; "
                f"t−1 signal / t close; {u['product']} straddles + {u['fut_root']} hedge"
            ),
            "family": "calendar_vol",
            "universe": key,
            "tenor_pairs": list(TENOR_PAIRS.keys()),
            "side_modes": list(SIDE_MODES),
            "spread_modes": list(SPREAD_MODES),
            "signal_modes": list(SIGNAL_MODES),
        }
        for key, u in UNIVERSES.items()
    ]
    from engine.csi300_vol_rv_strategy import STYLE_PRESETS, VOL_RV_UNIVERSES
    from engine.hom import (
        HOM_UNIVERSES,
        KURT_PRESETS,
        SHOCK_CHOICES,
        STRATEGY_IDS,
        STRATEGY_NAMES,
    )
    from engine.qis_basket import (
        BASKET_SIGNAL_CHOICES,
        BASKET_SIGNAL_LABELS,
        CARRY_MEMBER_ID,
        METHODS,
        vrv4_member_id,
        vrv_member_id,
    )

    hom_universes = [
        {
            "key": u["key"],
            "label": u["label"],
            "product": u["product"],
            "fut_root": u["fut_root"],
        }
        for u in HOM_UNIVERSES.values()
    ]
    hom_defaults = {
        "universe": "300",
        "rebalance": "daily",
        "n_roll": 1,
        "dte_min": 10,
        "dte_max": 38,
        "depth_mode": "moneyness",
        "min_moneyness": 0.85,
        "max_moneyness": 1.15,
        "put_lev_cap": 15.0,
        "stress_cap": 5.0,
        "shock_pct": 0.20,
        "inventory_mode": "overlapping",
        "deferred_tenor": "2M",
    }
    hom_rebalances = ["daily", "weekly", "biweekly", "monthly"]
    hom_catalog = [
        {
            "id": "qis_long_skew",
            "name": STRATEGY_NAMES["qis_long_skew"],
            "status": "live",
            "blurb": (
                "Front-month moderate-depth long synthetic skewness strip; "
                "daily overlapping vintages (Vol RV-style); no delta hedge; two-tier risk caps"
            ),
            "family": "qis_long_skew",
            "universes": hom_universes,
            "rebalances": hom_rebalances,
            "inventory_modes": ["overlapping", "periodic"],
            "defaults": {**hom_defaults, "preset": "default", "target_skew_units": 0.05},
        },
        {
            "id": "qis_short_kurtosis",
            "name": STRATEGY_NAMES["qis_short_kurtosis"],
            "status": "live",
            "blurb": (
                "Front-month short synthetic kurtosis; daily overlapping vintages; "
                "presets S1/S2/S3 (depth + put leverage / stress caps)"
            ),
            "family": "qis_short_kurtosis",
            "universes": hom_universes,
            "presets": [
                {"key": k, "label": v["label"], **{kk: v[kk] for kk in (
                    "min_moneyness", "max_moneyness", "put_lev_cap", "stress_cap"
                )}}
                for k, v in KURT_PRESETS.items()
            ],
            "rebalances": hom_rebalances,
            "inventory_modes": ["overlapping", "periodic"],
            "defaults": {**hom_defaults, "preset": "S1", "target_kurt_units": 0.005},
        },
        {
            "id": "qis_kurt_corr_var_rv",
            "name": STRATEGY_NAMES["qis_kurt_corr_var_rv"],
            "status": "live",
            "blurb": (
                "Short kurtosis funded premium-neutral long corridor variance; "
                "daily overlapping vintages; corridors 97.5-102.5 or 95-100"
            ),
            "family": "qis_kurt_corr_var_rv",
            "universes": hom_universes,
            "presets": [
                {"key": "sym", "label": "97.5-102.5"},
                {"key": "down", "label": "95-100"},
            ],
            "rebalances": hom_rebalances,
            "inventory_modes": ["overlapping", "periodic"],
            "defaults": {
                **hom_defaults,
                "preset": "sym",
                "min_moneyness": 0.85,
                "max_moneyness": 1.15,
            },
        },
        {
            "id": "qis_kurt_term_structure",
            "name": STRATEGY_NAMES["qis_kurt_term_structure"],
            "status": "live",
            "blurb": (
                "Short front-month kurtosis vs long deferred (2M/3M); "
                "daily overlapping paired vintages (or ladder / periodic)"
            ),
            "family": "qis_kurt_term_structure",
            "universes": hom_universes,
            "presets": [{"key": "2M", "label": "1M vs 2M"}, {"key": "3M", "label": "1M vs 3M"}],
            "inventory_modes": ["overlapping", "periodic", "ladder"],
            "rebalances": hom_rebalances,
            "defaults": {**hom_defaults, "preset": "2M", "inventory_mode": "overlapping"},
        },
    ]

    return {
        "strategies": [
            {
                "id": "cross_calendar_carry",
                "name": "Cross Calendar Carry",
                "status": "live",
                "blurb": (
                    "Daily overlapping listed vintages: +IM_near −IM_deferred −IH_near +IH_deferred; "
                    "exit n_roll sessions before short expiry (no constant-maturity lerp)"
                ),
                "family": "futures_carry",
            },
            *cal,
            {
                "id": "csi300_vol_rv",
                "name": "Vol RV",
                "status": "live",
                "blurb": (
                    "Balanced: near short ATM + deferred long OTM. "
                    "Carry default: near short only. Defensive default: deferred long only. "
                    "Book mode and leverage knobs are overridable. "
                    f"universes={list(VOL_RV_UNIVERSES)}; tilts={list(STYLE_PRESETS)}"
                ),
                "family": "csi300_vol_rv",
                "tilts": list(STYLE_PRESETS.keys()),
                "book_modes": ["both", "short_only", "long_only"],
                "short_structures": ["strangle", "call", "put"],
                "short_strike_modes": ["atm", "otm4"],
                "otm4_call_deltas": [0.20, 0.25, 0.30, 0.35],
                "style_presets": {
                    k: {
                        "lambda_tilt": float(v["lambda_tilt"]),
                        "l_min": float(v["l_min"]),
                        "l_max": float(v["l_max"]),
                        "book_mode": str(v["book_mode"]),
                    }
                    for k, v in STYLE_PRESETS.items()
                },
                "universes": [
                    {
                        "key": u["key"],
                        "label": u["label"],
                        "product": u["product"],
                        "fut_root": u["fut_root"],
                    }
                    for u in VOL_RV_UNIVERSES.values()
                ],
                "defaults": {
                    "universe": "300",
                    "tilt": "balanced",
                    "target_otm_delta": 0.15,
                    "long_delta_threshold": 0.0,
                    "hedger_mode": "eod_close",
                    "book_mode": STYLE_PRESETS["balanced"]["book_mode"],
                    "short_structure": "strangle",
                    "short_strike_mode": "atm",
                    "lambda_tilt": STYLE_PRESETS["balanced"]["lambda_tilt"],
                    "l_min": STYLE_PRESETS["balanced"]["l_min"],
                    "l_max": STYLE_PRESETS["balanced"]["l_max"],
                },
            },
            {
                "id": "csi300_vol_rv_otm4",
                "name": "Vol RV OTM4 Calls",
                "status": "live",
                "blurb": (
                    "Same Vol RV engine with near short forced to four OTM calls "
                    "(δ=0.20/0.25/0.30/0.35, equal N/4). Use as a standalone book "
                    "or Basket member vrv4:<universe>:<tilt>."
                ),
                "family": "csi300_vol_rv_otm4",
                "tilts": list(STYLE_PRESETS.keys()),
                "book_modes": ["both", "short_only", "long_only"],
                "short_structures": ["strangle", "call", "put"],
                "short_strike_modes": ["otm4"],
                "otm4_call_deltas": [0.20, 0.25, 0.30, 0.35],
                "style_presets": {
                    k: {
                        "lambda_tilt": float(v["lambda_tilt"]),
                        "l_min": float(v["l_min"]),
                        "l_max": float(v["l_max"]),
                        "book_mode": str(v["book_mode"]),
                    }
                    for k, v in STYLE_PRESETS.items()
                },
                "universes": [
                    {
                        "key": u["key"],
                        "label": u["label"],
                        "product": u["product"],
                        "fut_root": u["fut_root"],
                    }
                    for u in VOL_RV_UNIVERSES.values()
                ],
                "defaults": {
                    "universe": "300",
                    "tilt": "balanced",
                    "target_otm_delta": 0.15,
                    "long_delta_threshold": 0.0,
                    "hedger_mode": "eod_close",
                    "book_mode": STYLE_PRESETS["balanced"]["book_mode"],
                    "short_structure": "strangle",
                    "short_strike_mode": "otm4",
                    "lambda_tilt": 0.3,
                    "l_min": 0.1,
                    "l_max": 0.4,
                },
            },
            {
                "id": "qis_call_skew",
                "name": "Call Skew",
                "status": "live",
                "blurb": (
                    "Near-month 1M vega-neutral call spread: long ATM call / short OTM call (20Δ or 30Δ), "
                    "daily overlapping vintages and EOD Dollar-Δ futures hedge. "
                    f"universes={list(VOL_RV_UNIVERSES)}"
                ),
                "family": "qis_call_skew",
                "universes": [
                    {
                        "key": u["key"],
                        "label": u["label"],
                        "product": u["product"],
                        "fut_root": u["fut_root"],
                    }
                    for u in VOL_RV_UNIVERSES.values()
                ],
                "defaults": {
                    "universe": "300",
                    "target_otm_delta": 0.20,
                    "vega_hedge_open": False,
                    "daily_budget_frac": 0.0025,
                    "n_roll": 1,
                    "short_min_dte": 5,
                    "long_delta_threshold": 0.0,
                    "hedger_mode": "eod_close",
                },
            },
            *hom_catalog,
            {
                "id": "qis_basket",
                "name": "QIS Basket",
                "status": "live",
                "blurb": (
                    "Risk parity / CVaR risk parity over Calendar Vol sub-indices, "
                    "Vol RV assets (each universe = one sub-index), and Cross Carry; "
                    "selectable target vol"
                ),
                "family": "qis_basket",
                "methods": list(METHODS),
                "signals": [
                    {"key": s, "label": BASKET_SIGNAL_LABELS[s]} for s in BASKET_SIGNAL_CHOICES
                ],
                "vol_rv_assets": [
                    {
                        "key": u["key"],
                        "label": u["label"],
                        "member_id": vrv_member_id(u["key"]),
                    }
                    for u in VOL_RV_UNIVERSES.values()
                ],
                "vol_rv_otm4_assets": [
                    {
                        "key": u["key"],
                        "label": u["label"],
                        "member_id": vrv4_member_id(u["key"]),
                    }
                    for u in VOL_RV_UNIVERSES.values()
                ],
                "other_strategies": [
                    {"key": "carry", "label": "Cross Calendar Carry", "member_id": CARRY_MEMBER_ID}
                ],
                "defaults": {
                    "method": "vol_rp",
                    "target_vol": 0.10,
                    "cvar_alpha": 0.05,
                    "lookback": 63,
                    "rebalance": 21,
                    "universe": "300",
                    "signals": [],
                    "vol_rv_assets": ["AU", "SC"],
                    "vol_rv_otm4_assets": ["300", "1000"],
                    "include_carry": False,
                },
            },
            {
                "id": "autocall_snowball_citic",
                "name": "Autocallable Snowball — CITIC",
                "status": "live",
                "blurb": (
                    "CITIC 波动生息: N=10 tranche BS-delta futures replication; "
                    "±10% daily rebalance cap; presets 1~5; CN IF/IC + US ES/NQ"
                ),
                "family": "autocallable_snowball",
                "strategy_type": "citic",
                "markets": ["CN", "US"],
                "universes": ["CN-300", "CN-500", "US-ES", "US-NQ"],
                "defaults": {"market": "CN", "universe": "CN-300", "preset": 1},
            },
            {
                "id": "autocall_snowball_merqube",
                "name": "Autocallable Snowball — MerQube/CAIE",
                "status": "live",
                "blurb": (
                    "MerQube Vol Advantage + weekly laddered Phoenix autocalls + CAIE TRS book; "
                    "6% daily decrement; CN/US"
                ),
                "family": "autocallable_snowball",
                "strategy_type": "merqube_caie",
                "markets": ["CN", "US"],
                "universes": ["CN-300", "CN-500", "US-ES", "US-NQ"],
                "defaults": {
                    "market": "US",
                    "universe": "US-ES",
                    "vol_target": 0.35,
                    "deduction_pa": 0.06,
                },
            },
            {
                "id": "tengbo_huiying",
                "name": "腾波慧盈",
                "status": "live",
                "blurb": (
                    "IF+IM 分批建仓次月合约多头 + MO 虚值认沽动量叠加；"
                    "货基闲置资金、管理费与年化止盈（产品模拟 notebook 复现）"
                ),
                "family": "tengbo_huiying",
                "variants": ["300_1000"],
                "defaults": {
                    "mode": "cohort",
                    "variant": "300_1000",
                    "enable_option": True,
                    "enable_take_profit": True,
                    "take_profit_pa": 0.06,
                    "fee_pa": 0.01,
                    "mmf_rate": 0.02,
                    "book_max_cohorts": 8,
                    "book_launch_step": 63,
                },
            },
        ],
        "tenor_pairs": list(TENOR_PAIRS.keys()),
        "side_modes": list(SIDE_MODES),
        "spread_modes": list(SPREAD_MODES),
        "signal_modes": list(SIGNAL_MODES),
        "vol_rv_tilts": list(STYLE_PRESETS.keys()),
        "vol_rv_book_modes": ["both", "short_only", "long_only"],
        "vol_rv_short_structures": ["strangle", "call", "put"],
        "vol_rv_short_strike_modes": ["atm", "otm4"],
        "vol_rv_otm4_call_deltas": [0.20, 0.25, 0.30, 0.35],
        "vol_rv_style_presets": {
            k: {
                "lambda_tilt": float(v["lambda_tilt"]),
                "l_min": float(v["l_min"]),
                "l_max": float(v["l_max"]),
                "book_mode": str(v["book_mode"]),
            }
            for k, v in STYLE_PRESETS.items()
        },
        "vol_rv_universes": list(VOL_RV_UNIVERSES.keys()),
        "hom_strategy_ids": list(STRATEGY_IDS),
        "hom_universes": list(HOM_UNIVERSES.keys()),
        "hom_kurt_presets": list(KURT_PRESETS.keys()),
        "hom_corridor_presets": ["sym", "down"],
        "hom_shock_choices": list(SHOCK_CHOICES),
        "hom_rebalances": ["daily", "weekly", "biweekly", "monthly"],
        "basket_methods": list(METHODS),
        "basket_signals": list(BASKET_SIGNAL_CHOICES),
        "basket_vol_rv_assets": list(VOL_RV_UNIVERSES.keys()),
    }


def _ensure_qis_basket(
    *,
    refresh: bool,
    z_window: int,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    basket_method: str,
    target_vol: float,
    cvar_alpha: float,
    basket_lookback: int,
    basket_rebalance: int,
    basket_members: Optional[str],
    basket_specs: Optional[str],
    basket_signals: Optional[str],
    basket_universe: str,
) -> Dict[str, Any]:
    """Return the full basket payload, including the sub-strategy ledger."""
    from api.v1 import qis_results_store as qrs
    from engine.calendar_vol_strategy import (
        normalize_side_mode,
        normalize_spread_mode,
        normalize_tenor_pair,
    )
    from engine.qis_basket import (
        BASKET_SIGNAL_CHOICES,
        DEFAULT_MEMBERS,
        basket_cache_sig,
        normalize_method,
        parse_member_specs,
        run_qis_basket,
    )

    src = _data_source_key()
    try:
        method = normalize_method(basket_method)
        tp = normalize_tenor_pair(tenor_pair)
        sm = normalize_side_mode(side_mode)
        spm = normalize_spread_mode(spread_mode)
        if basket_specs:
            specs = parse_member_specs(basket_specs)
        elif basket_members:
            specs = parse_member_specs(members=basket_members)
        elif basket_signals:
            sigs = [x.strip() for x in basket_signals.replace(";", ",").split(",") if x.strip()]
            bad = [s for s in sigs if s not in BASKET_SIGNAL_CHOICES]
            if bad:
                raise ValueError(f"unknown basket signals {bad}; choose {list(BASKET_SIGNAL_CHOICES)}")
            specs = parse_member_specs(members=[f"cal:{basket_universe}:{s}" for s in sigs])
        else:
            specs = parse_member_specs(members=list(DEFAULT_MEMBERS))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    mems = [str(s["key"]) for s in specs]
    sig = basket_cache_sig(
        method,
        target_vol,
        cvar_alpha,
        basket_lookback,
        basket_rebalance,
        mems,
        tp,
        sm,
        spm,
        specs=specs,
        z_window=int(z_window),
    )
    cache_tenor = "basket"
    cache_side = "n/a"
    cache_spread = "n/a"
    mem_key = (
        "qis_basket",
        int(z_window),
        src,
        _INITIAL_NAV,
        cache_tenor,
        cache_side,
        cache_spread,
        sig,
    )
    if not refresh:
        hit = qrs.get_cached(
            "qis_basket",
            int(z_window),
            _INITIAL_NAV,
            src,
            tenor_pair=cache_tenor,
            side_mode=cache_side,
            spread_mode=cache_spread,
            signal_mode=sig,
        )
        if hit is not None and hit.get("basket_ledger"):
            return hit
        mem = _cache.get("basket_map") or {}
        cached_mem = mem.get(mem_key)
        if cached_mem is not None and cached_mem.get("basket_ledger"):
            return qrs.attach_cache_meta(
                cached_mem,
                hit=True,
                source="memory",
                source_key=src,
                tenor_pair=cache_tenor,
                side_mode=cache_side,
                spread_mode=cache_spread,
                signal_mode=sig,
            )

    try:
        payload = run_qis_basket(
            initial_nav=_INITIAL_NAV,
            method=method,
            target_vol=target_vol,
            cvar_alpha=cvar_alpha,
            lookback=basket_lookback,
            rebalance=basket_rebalance,
            member_specs=specs,
            universe=basket_universe,
            tenor_pair=tp,
            side_mode=sm,
            spread_mode=spm,
            z_window=int(z_window),
            source_key=src,
            refresh=bool(refresh),
        )
    except FileNotFoundError as e:
        qrs.mark_cache_failed(
            "qis_basket", z_window, _INITIAL_NAV, src,
            tenor_pair="basket", side_mode="n/a",
            spread_mode="n/a", signal_mode=sig,
        )
        raise HTTPException(503, str(e)) from e
    except ValueError as e:
        qrs.mark_cache_failed(
            "qis_basket", z_window, _INITIAL_NAV, src,
            tenor_pair="basket", side_mode="n/a",
            spread_mode="n/a", signal_mode=sig,
        )
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        qrs.mark_cache_failed(
            "qis_basket", z_window, _INITIAL_NAV, src,
            tenor_pair="basket", side_mode="n/a",
            spread_mode="n/a", signal_mode=sig,
        )
        raise HTTPException(500, f"qis_basket failed: {e}") from e

    import sqlite3
    import time

    last_lock: Optional[Exception] = None
    for attempt in range(6):
        try:
            qrs.put_cached(
                "qis_basket",
                int(z_window),
                _INITIAL_NAV,
                src,
                payload,
                tenor_pair=cache_tenor,
                side_mode=cache_side,
                spread_mode=cache_spread,
                signal_mode=sig,
            )
            last_lock = None
            break
        except sqlite3.OperationalError as e:
            if "locked" not in str(e).lower():
                raise
            last_lock = e
            time.sleep(0.4 * (attempt + 1))
    if last_lock is not None:
        raise HTTPException(503, f"qis_basket cache write locked: {last_lock}") from last_lock
    clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    mem = _cache.get("basket_map") or {}
    mem[mem_key] = clean
    _cache["basket_map"] = mem
    return qrs.attach_cache_meta(
        payload,
        hit=False,
        source="miss",
        source_key=src,
        persisted=True,
        tenor_pair=cache_tenor,
        side_mode=cache_side,
        spread_mode=cache_spread,
        signal_mode=sig,
    )


@router.get("/backtest/{strategy_id}")
def backtest(
    strategy_id: str,
    refresh: bool = Query(False),
    z_window: int = Query(
        252,
        ge=20,
        le=756,
        description="Rolling quantile window in trading days (default 252=1Y; prior data only)",
    ),
    tenor_pair: str = Query(
        "3M-6M",
        description="Calendar tenor pair: 3M-6M (default) or 1M-3M",
    ),
    side_mode: str = Query(
        "both",
        description="Position side: both | long_only | short_only",
    ),
    spread_mode: str = Query(
        "iv",
        description="Spread construction: iv (IV_near−IV_far) | iv2 (IV_near²−IV_far²)",
    ),
    signal_mode: str = Query(
        "quantile",
        description="Signal: quantile | garch_z | regime | regime_momentum | regime_fade | regime2",
    ),
    stop_loss: bool = Query(
        False,
        description="Quantile/regime2 only: flatten after entry-NAV drawdown, then wait for a spread retrace",
    ),
    max_drawdown_target: float = Query(
        0.10,
        gt=0,
        lt=1,
        description="Stop when NAV is this fraction below the entry-day NAV",
    ),
    rebound_ratio: float = Query(
        0.90,
        gt=0,
        le=1,
        description="Leave the stop once the spread has retraced this fraction of its adverse move",
    ),
    tilt: str = Query("balanced", description="Vol RV style: balanced | carry | defensive"),
    universe: str = Query(
        "300",
        description="Vol RV universe: 300|50|1000|AU|SC|GC|CL|ES|CU|M|I|RB|HC|J|JM|NQ|TU|FV|TY|LCO (overseas hedge=matching futures)",
    ),
    target_otm_delta: float = Query(0.15, gt=0.01, lt=0.5, description="OTM long target |delta|"),
    long_delta_threshold: float = Query(
        0.0,
        ge=0.0,
        le=1.0,
        description="Long-book hedge band; 0=always flatten long delta (default)",
    ),
    lambda_tilt: Optional[float] = Query(None, description="Override tilt λ; default from STYLE_PRESETS"),
    l_min: Optional[float] = Query(None, description="Override leverage floor"),
    l_max: Optional[float] = Query(None, description="Override leverage cap"),
    book_mode: Optional[str] = Query(
        None,
        description="Vol RV book: both | short_only | long_only; default from STYLE_PRESETS[tilt]",
    ),
    short_structure: Optional[str] = Query(
        None,
        description="Vol RV short_only ATM shape: strangle | call | put; default strangle",
    ),
    short_strike_mode: Optional[str] = Query(
        None,
        description="Vol RV short strikes: atm (legacy) | otm4 (four OTM calls δ=0.2/0.25/0.3/0.35, equal N/4)",
    ),
    hedger_mode: str = Query("eod_close", description="eod_close | intraday_curve (stub)"),
    option_fee_pct: float = Query(0.0, ge=0.0, le=0.05),
    option_slippage_pct: float = Query(0.0, ge=0.0, le=0.05),
    futures_fee_pct: float = Query(0.0, ge=0.0, le=0.05),
    futures_slippage_pct: float = Query(0.0, ge=0.0, le=0.05),
    fix_tc: float = Query(
        0.0,
        ge=0.0,
        le=50.0,
        description="Vol RV option fixed TC in quote points (× multiplier → CNY); default 0",
    ),
    use_vol_bump_tc: bool = Query(
        False,
        description="Vol RV: B76(IV±vol_bump) vs level + fix_tc (default off, VST-167)",
    ),
    vega_hedge_open: bool = Query(
        False,
        description="Call Skew: tilt the daily open to offset live-book cash vega",
    ),
    iv_spread_filter_enabled: bool = Query(
        False,
        description="Call Skew fixed mode: skip the daily open when ATM IV − OTM IV >= iv_spread_max",
    ),
    iv_spread_max: float = Query(
        0.0,
        ge=-1.0,
        le=1.0,
        description="Call Skew IV-spread open threshold in absolute vol; default 0",
    ),
    include_call_skew_open_daily: bool = Query(
        False,
        description="Call Skew stats: attach per-day open flags. Default response stays unchanged.",
    ),
    ablation: bool = Query(True, description="Return step1/2/3 ablation NAV paths"),
    # QIS Basket
    basket_method: str = Query(
        "vol_rp",
        description="Basket method: vol_rp (inverse-vol RP) | cvar_rp (inverse-CVaR RP)",
    ),
    target_vol: float = Query(
        0.10,
        gt=0.01,
        le=0.5,
        description="Basket target annualized vol (also scales CVaR-RP leverage)",
    ),
    cvar_alpha: float = Query(
        0.05,
        gt=0.01,
        le=0.25,
        description="Historical CVaR tail probability (e.g. 0.05 = 95% CVaR)",
    ),
    basket_lookback: int = Query(63, ge=20, le=504, description="Trailing days for risk estimate"),
    basket_rebalance: int = Query(21, ge=1, le=126, description="Rebalance every N trading days"),
    basket_members: Optional[str] = Query(
        None,
        description="Comma-separated members cal:<uni>:<signal>; default quantile+garch_z+regime2",
    ),
    basket_specs: Optional[str] = Query(
        None,
        description='JSON list of {id, params} sub-strategy specs; overrides basket_members when set',
    ),
    basket_signals: Optional[str] = Query(
        None,
        description="Comma-separated signals (quantile,garch_z,regime2) under basket_universe",
    ),
    basket_universe: str = Query("300", description="Universe for basket_signals shortcut"),
    carry_open_every_n: int = Query(
        1, ge=1, le=63, description="Cross Carry: open a new vintage every N sessions (1=daily)"
    ),
    carry_n_roll: int = Query(
        2, ge=0, le=20, description="Cross Carry: exit this many sessions before short expiry"
    ),
    carry_budget_frac: float = Query(
        1.0 / 21.0,
        gt=0.005,
        le=1.0,
        description="Cross Carry: NAV fraction of gross point notional per vintage",
    ),
    carry_short_min_dte: int = Query(
        5, ge=1, le=60, description="Cross Carry: skip short months with fewer calendar days to expiry"
    ),
    # Higher-order moment (HOM) pillars
    hom_rebalance: str = Query(
        "daily", description="HOM rebalance: daily | weekly | biweekly | monthly"
    ),
    hom_preset: str = Query(
        "S1",
        description="HOM preset: S1/S2/S3 (kurt), sym/down (corridor), 2M/3M (term structure)",
    ),
    hom_inventory_mode: str = Query(
        "overlapping",
        description="HOM inventory: overlapping (Vol RV-style) | periodic | ladder",
    ),
    hom_deferred_tenor: str = Query("2M", description="Kurt TS deferred tenor: 2M | 3M"),
    hom_n_roll: int = Query(1, ge=1, le=10, description="HOM sessions before expiry to roll"),
    hom_dte_min: int = Query(10, ge=1, le=60, description="HOM front-month min trading DTE"),
    hom_dte_max: int = Query(38, ge=5, le=120, description="HOM front-month max trading DTE"),
    hom_min_moneyness: Optional[float] = Query(None, description="HOM wing low moneyness"),
    hom_max_moneyness: Optional[float] = Query(None, description="HOM wing high moneyness"),
    hom_depth_mode: str = Query("moneyness", description="moneyness | sigma"),
    hom_sigma_k: Optional[float] = Query(None, description="HOM sigma-band k"),
    hom_put_lev_cap: Optional[float] = Query(None, description="HOM downside put leverage cap"),
    hom_stress_cap: Optional[float] = Query(None, description="HOM stress-loss multiple cap"),
    hom_shock_pct: Optional[float] = Query(
        None, description="HOM downside shock fraction (0.2) or percent (20)"
    ),
    hom_corridor_preset: Optional[str] = Query(
        None, description="Corridor preset override: sym | down"
    ),
):
    from api.v1 import qis_results_store as qrs

    src = _data_source_key()

    from engine.hom import STRATEGY_IDS as _HOM_IDS

    if strategy_id in _HOM_IDS:
        return _ensure_hom(
            strategy_id=strategy_id,
            src=src,
            refresh=bool(refresh),
            universe=universe,
            rebalance=hom_rebalance,
            preset=hom_preset,
            inventory_mode=hom_inventory_mode,
            deferred_tenor=hom_deferred_tenor,
            n_roll=int(hom_n_roll),
            dte_min=int(hom_dte_min),
            dte_max=int(hom_dte_max),
            min_moneyness=hom_min_moneyness,
            max_moneyness=hom_max_moneyness,
            depth_mode=hom_depth_mode,
            sigma_k=hom_sigma_k,
            put_lev_cap=hom_put_lev_cap,
            stress_cap=hom_stress_cap,
            shock_pct=hom_shock_pct,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            corridor_preset=hom_corridor_preset,
        )

    if strategy_id == "qis_basket":
        from engine.qis_basket import public_basket_payload

        payload = _ensure_qis_basket(
            refresh=bool(refresh),
            z_window=int(z_window),
            tenor_pair=tenor_pair,
            side_mode=side_mode,
            spread_mode=spread_mode,
            basket_method=basket_method,
            target_vol=target_vol,
            cvar_alpha=cvar_alpha,
            basket_lookback=basket_lookback,
            basket_rebalance=basket_rebalance,
            basket_members=basket_members,
            basket_specs=basket_specs,
            basket_signals=basket_signals,
            basket_universe=basket_universe,
        )
        return public_basket_payload(payload)

    from engine.call_skew_strategy import is_call_skew_strategy_id as _is_call_skew
    from engine.csi300_vol_rv_strategy import is_vol_rv_strategy_id as _is_vol_rv

    if _is_call_skew(strategy_id):
        return _ensure_call_skew(
            src=src,
            refresh=bool(refresh),
            universe=universe,
            target_otm_delta=target_otm_delta,
            long_delta_threshold=long_delta_threshold,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            vega_hedge_open=vega_hedge_open,
            iv_spread_filter_enabled=iv_spread_filter_enabled,
            iv_spread_max=iv_spread_max,
            include_open_daily=bool(include_call_skew_open_daily),
        )

    if _is_vol_rv(strategy_id):
        return _ensure_vol_rv(
            src=src,
            refresh=bool(refresh),
            universe=universe,
            tilt=tilt,
            target_otm_delta=target_otm_delta,
            long_delta_threshold=long_delta_threshold,
            hedger_mode=hedger_mode,
            lambda_tilt=lambda_tilt,
            l_min=l_min,
            l_max=l_max,
            book_mode=book_mode,
            short_structure=short_structure,
            short_strike_mode=short_strike_mode,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            ablation=bool(ablation),
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            catalog_strategy_id=strategy_id,
        )

    if strategy_id == "cross_calendar_carry":
        # Persist under sentinel PK; knobs live in signal_mode so caches do not collide.
        cs = qrs.cost_sig(
            _SLIPPAGE,
            _FEE,
            open_every_n=int(carry_open_every_n),
            n_roll=int(carry_n_roll),
            budget_frac=float(carry_budget_frac),
            short_min_dte=int(carry_short_min_dte),
        )
        mem_key = (
            strategy_id,
            qrs.CROSS_Z_WINDOW,
            src,
            _INITIAL_NAV,
            qrs.CROSS_TENOR,
            qrs.CROSS_SIDE,
            qrs.CROSS_SPREAD,
            cs,
        )
        if not refresh:
            hit = qrs.get_cached(
                strategy_id,
                qrs.CROSS_Z_WINDOW,
                _INITIAL_NAV,
                src,
                tenor_pair=qrs.CROSS_TENOR,
                side_mode=qrs.CROSS_SIDE,
                spread_mode=qrs.CROSS_SPREAD,
                signal_mode=cs,
            )
            if hit is not None:
                return hit
            mem = _cache.get("carry_map") or {}
            if mem_key in mem:
                return qrs.attach_cache_meta(
                    mem[mem_key],
                    hit=True,
                    source="memory",
                    source_key=src,
                    tenor_pair=qrs.CROSS_TENOR,
                    side_mode=qrs.CROSS_SIDE,
                    spread_mode=qrs.CROSS_SPREAD,
                    signal_mode=cs,
                )

        try:
            payload = run_cross_calendar_carry(
                open_every_n=int(carry_open_every_n),
                n_roll=int(carry_n_roll),
                daily_budget_frac=float(carry_budget_frac),
                short_min_dte=int(carry_short_min_dte),
            )
        except FileNotFoundError as e:
            qrs.mark_cache_failed(
                strategy_id,
                qrs.CROSS_Z_WINDOW,
                _INITIAL_NAV,
                src,
                tenor_pair=qrs.CROSS_TENOR,
                side_mode=qrs.CROSS_SIDE,
                spread_mode=qrs.CROSS_SPREAD,
                signal_mode=cs,
            )
            raise HTTPException(503, str(e)) from e
        except (RuntimeError, ValueError) as e:
            qrs.mark_cache_failed(
                strategy_id,
                qrs.CROSS_Z_WINDOW,
                _INITIAL_NAV,
                src,
                tenor_pair=qrs.CROSS_TENOR,
                side_mode=qrs.CROSS_SIDE,
                spread_mode=qrs.CROSS_SPREAD,
                signal_mode=cs,
            )
            raise HTTPException(400, str(e)) from e
        qrs.put_cached(
            strategy_id,
            qrs.CROSS_Z_WINDOW,
            _INITIAL_NAV,
            src,
            payload,
            tenor_pair=qrs.CROSS_TENOR,
            side_mode=qrs.CROSS_SIDE,
            spread_mode=qrs.CROSS_SPREAD,
            signal_mode=cs,
        )
        mem = _cache.get("carry_map") or {}
        mem[mem_key] = {k: v for k, v in payload.items() if not str(k).startswith("_")}
        _cache["carry_map"] = mem
        _cache["key"] = mem_key
        _cache["payload"] = mem[mem_key]
        return qrs.attach_cache_meta(
            payload,
            hit=False,
            source="miss",
            source_key=src,
            persisted=True,
            tenor_pair=qrs.CROSS_TENOR,
            side_mode=qrs.CROSS_SIDE,
            spread_mode=qrs.CROSS_SPREAD,
            signal_mode=cs,
        )

    from engine.calendar_vol_strategy import (
        STRATEGY_BY_ID,
        normalize_side_mode,
        normalize_signal_mode,
        normalize_spread_mode,
        normalize_tenor_pair,
        run_by_strategy_id,
    )

    if strategy_id in STRATEGY_BY_ID:
        try:
            tp = normalize_tenor_pair(tenor_pair)
            sm = normalize_side_mode(side_mode)
            spm = normalize_spread_mode(spread_mode)
            sig = normalize_signal_mode(signal_mode)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        use_stop = bool(stop_loss) and sig in ("quantile", "regime2")
        if not use_stop and not refresh:
            hit = qrs.get_cached(
                strategy_id,
                z_window,
                _INITIAL_NAV,
                src,
                tenor_pair=tp,
                side_mode=sm,
                spread_mode=spm,
                signal_mode=sig,
            )
            if hit is not None:
                return hit
        # in-process short cache
        mem_key = (
            strategy_id,
            z_window,
            src,
            _INITIAL_NAV,
            tp,
            sm,
            spm,
            sig,
            use_stop,
            round(float(max_drawdown_target), 4) if use_stop else None,
            round(float(rebound_ratio), 4) if use_stop else None,
        )
        mem = _cache.get("cal_vol_map") or {}
        if not refresh and mem_key in mem:
            return qrs.attach_cache_meta(
                mem[mem_key],
                hit=True,
                source="memory",
                source_key=src,
                tenor_pair=tp,
                side_mode=sm,
                spread_mode=spm,
                signal_mode=sig,
            )

        try:
            payload = run_by_strategy_id(
                strategy_id,
                _INITIAL_NAV,
                z_window=z_window,
                tenor_pair=tp,
                side_mode=sm,
                spread_mode=spm,
                signal_mode=sig,
                stop_loss=use_stop,
                max_drawdown_target=max_drawdown_target,
                rebound_ratio=rebound_ratio,
            )
        except Exception:
            if not use_stop:
                qrs.mark_cache_failed(
                    strategy_id,
                    z_window,
                    _INITIAL_NAV,
                    src,
                    tenor_pair=tp,
                    side_mode=sm,
                    spread_mode=spm,
                    signal_mode=sig,
                )
            raise
        if not use_stop:
            qrs.put_cached(
                strategy_id,
                z_window,
                _INITIAL_NAV,
                src,
                payload,
                tenor_pair=tp,
                side_mode=sm,
                spread_mode=spm,
                signal_mode=sig,
            )
        clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
        mem[mem_key] = clean
        _cache["cal_vol_map"] = mem
        return qrs.attach_cache_meta(
            payload,
            hit=False,
            source="miss",
            source_key=src,
            persisted=not use_stop,
            tenor_pair=tp,
            side_mode=sm,
            spread_mode=spm,
            signal_mode=sig,
        )

    if strategy_id in ("autocall_snowball_citic", "autocall_snowball_merqube"):
        stype = "citic" if strategy_id.endswith("citic") else "merqube_caie"
        # Prefer dedicated universe keys (CN-300 / US-ES); fall back to market defaults.
        uni_raw = str(universe or "").strip()
        if uni_raw.upper() in ("CN", "US"):
            mkt, uni_key = uni_raw.upper(), ""
        elif uni_raw.startswith("CN") or uni_raw.startswith("US"):
            mkt = "CN" if uni_raw.startswith("CN") else "US"
            uni_key = uni_raw
        else:
            mkt = "CN" if stype == "citic" else "US"
            uni_key = uni_raw
        return _ensure_autocall_snowball(
            strategy_type=stype,
            market=mkt,
            universe=uni_key,
            src=src,
            refresh=bool(refresh),
            params={"preset": 1, "compare_presets": True} if stype == "citic" else {"n_paths_coupon": 200},
        )

    if strategy_id == "tengbo_huiying":
        return _ensure_tengbo_huiying(
            src=src,
            refresh=bool(refresh),
            params={
                "mode": "cohort",
                "variant": "300_1000",
                "enable_option": True,
                "enable_take_profit": True,
                "book_max_cohorts": 8,
                "book_launch_step": 63,
            },
        )

    raise HTTPException(404, f"Unknown strategy: {strategy_id}")


@router.post("/tengbo-huiying/run")
def tengbo_huiying_run(body: Dict[str, Any] = Body(default_factory=dict)):
    """Run 腾波慧盈 product simulation QIS backtest."""
    src = _data_source_key()
    body = body or {}
    refresh = bool(body.get("refresh") or False)
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    for k in (
        "mode",
        "variant",
        "enable_option",
        "enable_take_profit",
        "take_profit_pa",
        "fee_pa",
        "mmf_rate",
        "start",
        "end",
        "tenure_days",
        "book_launch_step",
        "book_max_cohorts",
        "begin_cash",
        "early_entry_bar",
        "opt_otm",
        "roll_early_days",
    ):
        if k in body and body[k] is not None and k not in params:
            params[k] = body[k]
    return _ensure_tengbo_huiying(src=src, refresh=refresh, params=params)


@router.post("/autocall-snowball/run")
def autocall_snowball_run(body: Dict[str, Any] = Body(default_factory=dict)):
    """Run CITIC or MerQube/CAIE autocallable snowball QIS backtest."""
    src = _data_source_key()
    body = body or {}
    strategy_type = str(body.get("strategy_type") or "citic")
    market = str(body.get("market") or "CN")
    universe = str(body.get("universe") or "")
    start = body.get("start")
    end = body.get("end")
    refresh = bool(body.get("refresh") or False)
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    # Flatten top-level overrides into params
    for k in (
        "preset",
        "compare_presets",
        "max_weight",
        "lock_threshold",
        "upper_cap",
        "lower_floor",
        "vol_target",
        "max_exposure",
        "deduction_pa",
        "coupon_barrier",
        "ki_barrier",
        "ko_barrier",
        "obs_freq",
        "n_paths_coupon",
    ):
        if k in body and body[k] is not None and k not in params:
            params[k] = body[k]
    return _ensure_autocall_snowball(
        strategy_type=strategy_type,
        market=market,
        universe=universe,
        src=src,
        refresh=refresh,
        start=str(start) if start else None,
        end=str(end) if end else None,
        params=params,
    )


@router.get("/autocall-snowball/inspect-date")
def autocall_snowball_inspect_date(
    date: str = Query(..., description="Trade date YYYY-MM-DD"),
    strategy_type: str = Query("citic"),
    market: str = Query("CN"),
    universe: str = Query(""),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    preset: int = Query(1, ge=1, le=5),
    vol_target: Optional[float] = Query(None),
    deduction_pa: Optional[float] = Query(None),
    coupon_barrier: Optional[float] = Query(None),
):
    from engine.autocall_snowball_strategy import inspect_autocall_date

    params: Dict[str, Any] = {"preset": int(preset), "compare_presets": False}
    if vol_target is not None:
        params["vol_target"] = float(vol_target)
    if deduction_pa is not None:
        params["deduction_pa"] = float(deduction_pa)
    if coupon_barrier is not None:
        params["coupon_barrier"] = float(coupon_barrier)
    try:
        return inspect_autocall_date(
            strategy_type=strategy_type,
            market=market,
            universe=universe or None,
            date=date,
            start=start,
            end=end,
            params=params,
        )
    except FileNotFoundError as e:
        raise HTTPException(503, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(500, f"inspect failed: {e}") from e


@router.get("/cache")
def cache_status():
    from api.v1 import qis_results_store as qrs

    # Postgres owns the cache; resolving the SQLite path would pull ~424MB from GCS.
    db = "postgresql" if qrs._postgres_enabled() else str(qrs.results_db_path(create_parent=False))
    return {"db": db, "entries": qrs.list_cached()}


@router.get("/benchmarks/csvc300c")
def csvc300c_benchmark(
    align_start: Optional[str] = Query(
        None, description="Optional YYYY-MM-DD: clip series before metrics (e.g. strategy start)"
    ),
    align_end: Optional[str] = Query(
        None, description="Optional YYYY-MM-DD: clip series before metrics (e.g. strategy end)"
    ),
):
    """Wind CSVC300C.WI (沪深300股指期权波动率策略C型) close → unit NAV (÷ first close).

    Always includes metrics / yearly_metrics (same formulas as Vol RV). When align_*
    are set, metrics are computed on the clipped window (rebased to 1 at align start).
    """
    from data_paths import csvc300c_wi
    from engine.nav_perf_metrics import pack_nav_metrics

    path = csvc300c_wi()
    if path is None or not path.exists():
        raise HTTPException(404, "csvc300c_wi.parquet not found")
    try:
        import pandas as pd

        df = pd.read_parquet(path)
    except Exception as e:
        raise HTTPException(500, f"failed to read csvc300c_wi: {e}") from e
    if df.empty or "trade_date" not in df.columns or "close" not in df.columns:
        raise HTTPException(500, "csvc300c_wi.parquet missing trade_date/close")
    work = df.dropna(subset=["trade_date", "close"]).copy()
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    work["close"] = pd.to_numeric(work["close"], errors="coerce")
    work = work.dropna(subset=["close"]).sort_values("trade_date")
    if work.empty:
        raise HTTPException(500, "csvc300c_wi empty after clean")
    base = float(work["close"].iloc[0])
    if not (base == base) or base <= 0:
        raise HTTPException(500, "csvc300c_wi invalid base close")
    dates = work["trade_date"].tolist()
    nav = [round(float(c) / base, 8) for c in work["close"].tolist()]
    name = None
    if "name" in work.columns and len(work):
        try:
            name = str(work["name"].iloc[0])
        except Exception:
            name = None
    a0 = str(align_start)[:10] if align_start else None
    a1 = str(align_end)[:10] if align_end else None
    perf = pack_nav_metrics(dates, nav, align_start=a0, align_end=a1)
    return {
        "code": "CSVC300C.WI",
        "name": name or "沪深300股指期权波动率策略C型",
        "source": "Wind",
        "base_date": dates[0],
        "base_close": base,
        "dates": dates,
        "nav": nav,
        "n_days": len(dates),
        "metrics": perf["metrics"],
        "yearly_metrics": perf["yearly_metrics"],
        "metrics_align_start": perf.get("align_start"),
        "metrics_align_end": perf.get("align_end"),
        "metrics_series_start": perf.get("series_start"),
        "metrics_series_end": perf.get("series_end"),
    }


_LEDGER_DROP = {
    "strategy_id",
    "z_window",
    "initial_nav",
    "tenor_pair",
    "side_mode",
    "spread_mode",
    "signal_mode",
    "seq",
}


def _public_ledger_row(rec: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for k, v in rec.items():
        if k in _LEDGER_DROP:
            continue
        if isinstance(v, float) and v != v:
            out[k] = None
        else:
            out[k] = v
    # Dollar Δ = n·δ·m·F (no ÷100). Rebuild from hedge-pt × F so cached ledgers match.
    try:
        ht = float(out.get("eod_hedge_pt_delta"))
        fwd = float(out.get("forward"))
        if ht == ht and fwd == fwd and fwd > 0:
            out["eod_delta"] = ht * fwd
    except (TypeError, ValueError):
        pass
    return out


def _sum_field(rows: List[Dict[str, Any]], key: str) -> float:
    total = 0.0
    for r in rows:
        try:
            v = float(r.get(key) or 0.0)
        except (TypeError, ValueError):
            continue
        if v == v:
            total += v
    return total


@router.get("/backtest/{strategy_id}/ledger")
def download_ledger(
    strategy_id: str,
    trade_date: Optional[str] = Query(None, description="YYYY-MM-DD; default latest"),
    view: str = Query("day", description="day | aggregate"),
    refresh: bool = Query(False),
    universe: str = Query("300"),
    tilt: str = Query("balanced"),
    target_otm_delta: float = Query(0.15, gt=0.01, lt=0.5),
    long_delta_threshold: float = Query(0.0, ge=0.0, le=1.0),
    lambda_tilt: Optional[float] = Query(None),
    l_min: Optional[float] = Query(None),
    l_max: Optional[float] = Query(None),
    book_mode: Optional[str] = Query(None),
    short_structure: Optional[str] = Query(None),
    short_strike_mode: Optional[str] = Query(None),
    hedger_mode: str = Query("eod_close"),
    option_fee_pct: float = Query(0.0, ge=0.0, le=0.05),
    option_slippage_pct: float = Query(0.0, ge=0.0, le=0.05),
    futures_fee_pct: float = Query(0.0, ge=0.0, le=0.05),
    futures_slippage_pct: float = Query(0.0, ge=0.0, le=0.05),
    fix_tc: float = Query(0.0, ge=0.0, le=50.0),
    use_vol_bump_tc: bool = Query(False),
    vega_hedge_open: bool = Query(False),
    iv_spread_filter_enabled: bool = Query(False),
    iv_spread_max: float = Query(0.0, ge=-1.0, le=1.0),
    hom_rebalance: str = Query("daily"),
    hom_preset: str = Query("S1"),
    hom_inventory_mode: str = Query("overlapping"),
    hom_deferred_tenor: str = Query("2M"),
    hom_n_roll: int = Query(1, ge=1, le=10),
    hom_dte_min: int = Query(10, ge=1, le=60),
    hom_dte_max: int = Query(38, ge=5, le=120),
    hom_min_moneyness: Optional[float] = Query(None),
    hom_max_moneyness: Optional[float] = Query(None),
    hom_depth_mode: str = Query("moneyness"),
    hom_sigma_k: Optional[float] = Query(None),
    hom_put_lev_cap: Optional[float] = Query(None),
    hom_stress_cap: Optional[float] = Query(None),
    hom_shock_pct: Optional[float] = Query(None),
    hom_corridor_preset: Optional[str] = Query(None),
    basket_method: str = Query("vol_rp"),
    target_vol: float = Query(0.10, gt=0.01, le=0.5),
    cvar_alpha: float = Query(0.05, gt=0.01, le=0.25),
    basket_lookback: int = Query(63, ge=20, le=504),
    basket_rebalance: int = Query(21, ge=1, le=126),
    basket_members: Optional[str] = Query(None),
    basket_specs: Optional[str] = Query(None),
    basket_signals: Optional[str] = Query(None),
    basket_universe: str = Query("300"),
    z_window: int = Query(252, ge=20, le=756),
    tenor_pair: str = Query("3M-6M"),
    side_mode: str = Query("both"),
    spread_mode: str = Query("iv"),
):
    """Position & P&L ledger for Vol RV, HOM, and QIS basket. Day view or full-sample aggregate."""
    from engine.hom import STRATEGY_IDS as _HOM_IDS

    from engine.call_skew_strategy import is_call_skew_strategy_id as _is_call_skew_led
    from engine.csi300_vol_rv_strategy import is_vol_rv_strategy_id as _is_vol_rv_led

    if strategy_id == "qis_basket":
        if view not in ("day", "aggregate"):
            raise HTTPException(400, "view must be day or aggregate")
        from engine.qis_basket import slice_basket_ledger

        payload = _ensure_qis_basket(
            refresh=bool(refresh),
            z_window=int(z_window),
            tenor_pair=tenor_pair,
            side_mode=side_mode,
            spread_mode=spread_mode,
            basket_method=basket_method,
            target_vol=target_vol,
            cvar_alpha=cvar_alpha,
            basket_lookback=basket_lookback,
            basket_rebalance=basket_rebalance,
            basket_members=basket_members,
            basket_specs=basket_specs,
            basket_signals=basket_signals,
            basket_universe=basket_universe,
        )
        ledger = payload.get("basket_ledger") or {}
        try:
            pack = slice_basket_ledger(ledger, view=view, trade_date=trade_date)
        except KeyError:
            raise HTTPException(404, f"no ledger rows on {trade_date}") from None
        rows = pack["rows"]
        blotter = pack["blotter"]
        summary = {
            "holding_pnl": _sum_field(rows, "holding_pnl"),
            "trading_pnl": _sum_field(rows, "trading_pnl"),
            "total_pnl": _sum_field(rows, "total_pnl"),
            "n_trades": int(_sum_field(rows, "trade_days")) if view == "aggregate" else len(blotter),
            "eod_hedge_pt_delta": None,
            "eod_delta": None,
            "eod_gamma": None,
            "eod_vega": None,
            "eod_theta": None,
            "option_short_margin": None,
            "futures_margin": None,
            "total_margin_required": None,
            "margin_to_nav_ratio": None,
            "margin_note": "Basket 台账按子策略记账，不做希腊值与保证金分解",
            "fee": 0.0,
        }
        return {
            "strategy_id": strategy_id,
            "view": pack["view"],
            "trade_date": pack["trade_date"],
            "dates": pack["dates"],
            "rows": rows,
            "blotter": blotter,
            "summary": summary,
            "greeks_series": [],
            "ledger": {"greek_decomposition": False, "unit": "levered_weight"},
        }

    if (
        not _is_vol_rv_led(strategy_id)
        and not _is_call_skew_led(strategy_id)
        and strategy_id not in _HOM_IDS
    ):
        raise HTTPException(
            404,
            f"Ledger export only for Vol RV / Call Skew / HOM / QIS basket; got {strategy_id}",
        )
    if view not in ("day", "aggregate"):
        raise HTTPException(400, "view must be day or aggregate")
    from api.v1 import qis_results_store as qrs
    from engine.margin_estimator import estimate_margin

    src = _data_source_key()
    if strategy_id in _HOM_IDS:
        payload = _ensure_hom(
            strategy_id=strategy_id,
            src=src,
            refresh=bool(refresh),
            universe=universe,
            rebalance=hom_rebalance,
            preset=hom_preset,
            inventory_mode=hom_inventory_mode,
            deferred_tenor=hom_deferred_tenor,
            n_roll=int(hom_n_roll),
            dte_min=int(hom_dte_min),
            dte_max=int(hom_dte_max),
            min_moneyness=hom_min_moneyness,
            max_moneyness=hom_max_moneyness,
            depth_mode=hom_depth_mode,
            sigma_k=hom_sigma_k,
            put_lev_cap=hom_put_lev_cap,
            stress_cap=hom_stress_cap,
            shock_pct=hom_shock_pct,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            corridor_preset=hom_corridor_preset,
        )
    elif _is_call_skew_led(strategy_id):
        payload = _ensure_call_skew(
            src=src,
            refresh=bool(refresh),
            universe=universe,
            target_otm_delta=target_otm_delta,
            long_delta_threshold=long_delta_threshold,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            vega_hedge_open=vega_hedge_open,
            iv_spread_filter_enabled=iv_spread_filter_enabled,
            iv_spread_max=iv_spread_max,
        )
    else:
        # Match the default backtest cache (ablation on). Step3 is the only book that records the ledger.
        payload = _ensure_vol_rv(
            src=src,
            refresh=bool(refresh),
            universe=universe,
            tilt=tilt,
            target_otm_delta=target_otm_delta,
            long_delta_threshold=long_delta_threshold,
            hedger_mode=hedger_mode,
            lambda_tilt=lambda_tilt,
            l_min=l_min,
            l_max=l_max,
            book_mode=book_mode,
            short_structure=short_structure,
            short_strike_mode=short_strike_mode,
            option_fee_pct=option_fee_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            ablation=True,
            catalog_strategy_id=strategy_id,
        )
    meta = payload.get("_cache") or {}
    sig = str(meta.get("signal_mode") or "")
    tenor = str(meta.get("tenor_pair") or "")
    side = str(meta.get("side_mode") or "both")
    spread = str(meta.get("spread_mode") or "iv")
    from engine.csi300_vol_rv_strategy import vol_rv_cache_strategy_id as _vrv_cache_sid

    ledger_sid = _vrv_cache_sid(strategy_id) if _is_vol_rv_led(strategy_id) else strategy_id
    # Call Skew keeps its own durable PK; do not remap onto csi300_vol_rv.
    dates = qrs.ledger_dates(
        ledger_sid, 252, _INITIAL_NAV, tenor, side, spread, sig, src_key=src
    )
    chosen = str(trade_date)[:10] if trade_date else (dates[-1] if dates else None)
    if chosen and dates and chosen not in dates:
        raise HTTPException(404, f"no ledger rows on {chosen}")

    def _margin_for(day_rows: List[Dict[str, Any]], day: Optional[str]) -> Dict[str, Any]:
        if not day_rows or not day:
            return {
                "option_short_margin": None,
                "futures_margin": None,
                "total_margin_required": None,
                "margin_to_nav_ratio": None,
                "margin_note": None,
            }
        frame = pd.DataFrame(day_rows)
        nav_map = {}
        base = float((payload.get("params") or {}).get("initial_nav") or _INITIAL_NAV)
        for rec in payload.get("nav_daily") or []:
            try:
                nav_map[str(rec["d"])[:10]] = float(rec["nav"]) * base
            except (KeyError, TypeError, ValueError):
                continue
        nav_s = pd.Series(nav_map) if nav_map else None
        est = estimate_margin(frame, nav=nav_s)
        if est.empty:
            return {
                "option_short_margin": None,
                "futures_margin": None,
                "total_margin_required": None,
                "margin_to_nav_ratio": None,
                "margin_note": None,
            }
        hit = est[est["trade_date"] == day]
        row = (hit.iloc[0] if not hit.empty else est.iloc[-1]).to_dict()
        return {k: _public_ledger_row({k: row.get(k)}).get(k) for k in (
            "option_short_margin",
            "futures_margin",
            "total_margin_required",
            "margin_to_nav_ratio",
            "margin_note",
        )}

    if view == "aggregate":
        rows = [_public_ledger_row(r) for r in qrs.ledger_aggregate(
            ledger_sid, 252, _INITIAL_NAV, tenor, side, spread, sig, src_key=src
        )]
        last = dates[-1] if dates else None
        day_pack = (
            qrs.ledger_day(
                ledger_sid, 252, _INITIAL_NAV, tenor, side, spread, sig, last, src_key=src
            )
            if last
            else {"rows": [], "blotter": []}
        )
        margin = _margin_for(day_pack["rows"], last)
        summary = {
            "holding_pnl": _sum_field(rows, "holding_pnl"),
            "trading_pnl": _sum_field(rows, "trading_pnl"),
            "total_pnl": _sum_field(rows, "total_pnl"),
            "n_trades": int(_sum_field(rows, "trade_days")),
            "eod_hedge_pt_delta": None,
            "eod_delta": None,
            "eod_gamma": None,
            "eod_vega": None,
            "eod_theta": None,
            "fee": 0.0,
            **margin,
        }
        greeks_series = qrs.ledger_greeks_series(
            ledger_sid, 252, _INITIAL_NAV, tenor, side, spread, sig, src_key=src
        )
        return {
            "strategy_id": strategy_id,
            "view": "aggregate",
            "trade_date": last,
            "dates": dates,
            "rows": rows,
            "blotter": [],
            "summary": summary,
            "greeks_series": greeks_series,
            "ledger": payload.get("ledger") or {},
        }

    pack = (
        qrs.ledger_day(
            ledger_sid, 252, _INITIAL_NAV, tenor, side, spread, sig, chosen, src_key=src
        )
        if chosen
        else {"rows": [], "blotter": []}
    )
    rows = [_public_ledger_row(r) for r in pack["rows"]]
    blotter = [_public_ledger_row(r) for r in pack["blotter"]]
    margin = _margin_for(pack["rows"], chosen)
    summary = {
        "holding_pnl": _sum_field(rows, "holding_pnl"),
        "trading_pnl": _sum_field(rows, "trading_pnl"),
        "total_pnl": _sum_field(rows, "total_pnl"),
        "n_trades": len(blotter),
        "eod_hedge_pt_delta": _sum_field(rows, "eod_hedge_pt_delta"),
        "eod_delta": _sum_field(rows, "eod_delta"),
        "eod_gamma": _sum_field(rows, "eod_gamma"),
        "eod_vega": _sum_field(rows, "eod_vega"),
        "eod_theta": _sum_field(rows, "eod_theta"),
        "fee": 0.0,
        **margin,
    }
    greeks_series = qrs.ledger_greeks_series(
        ledger_sid, 252, _INITIAL_NAV, tenor, side, spread, sig, src_key=src
    )
    return {
        "strategy_id": strategy_id,
        "view": "day",
        "trade_date": chosen,
        "dates": dates,
        "rows": rows,
        "blotter": blotter,
        "summary": summary,
        "greeks_series": greeks_series,
        "ledger": payload.get("ledger") or {},
    }


@router.get("/backtest/{strategy_id}/holdings.xlsx")
def download_holdings(
    strategy_id: str,
    z_window: int = Query(252, ge=20, le=756),
    tenor_pair: str = Query("3M-6M", description="Calendar tenor pair: 3M-6M or 1M-3M"),
    side_mode: str = Query(
        "both", description="Position side: both | long_only | short_only"
    ),
    spread_mode: str = Query(
        "iv", description="Spread: iv (IV_near−IV_far) | iv2 (IV_near²−IV_far²)"
    ),
    signal_mode: str = Query(
        "quantile",
        description="Signal: quantile | garch_z | regime | regime_momentum | regime_fade | regime2",
    ),
    stop_loss: bool = Query(False),
    max_drawdown_target: float = Query(0.10, gt=0, lt=1),
    rebound_ratio: float = Query(0.90, gt=0, le=1),
    persist: bool = Query(
        True,
        description="Also write Excel under data/exports/ on the server/local disk",
    ),
    universe: str = Query("300", description="Vol RV universe"),
    tilt: str = Query("balanced", description="Vol RV tilt"),
    target_otm_delta: float = Query(0.15, gt=0.01, lt=0.5),
    long_delta_threshold: float = Query(0.0, ge=0.0, le=1.0),
    lambda_tilt: Optional[float] = Query(None),
    l_min: Optional[float] = Query(None),
    l_max: Optional[float] = Query(None),
    book_mode: Optional[str] = Query(None),
    short_structure: Optional[str] = Query(None),
    short_strike_mode: Optional[str] = Query(None),
    hedger_mode: str = Query("eod_close"),
    option_fee_pct: float = Query(0.0, ge=0.0, le=0.05),
    option_slippage_pct: float = Query(0.0, ge=0.0, le=0.05),
    futures_fee_pct: float = Query(0.0, ge=0.0, le=0.05),
    futures_slippage_pct: float = Query(0.0, ge=0.0, le=0.05),
    fix_tc: float = Query(0.0, ge=0.0, le=50.0),
    use_vol_bump_tc: bool = Query(False),
    vega_hedge_open: bool = Query(False),
    iv_spread_filter_enabled: bool = Query(False),
    iv_spread_max: float = Query(0.0, ge=-1.0, le=1.0),
):
    """Concrete holdings ledger (date/contract/dir/qty/price) for calendar-vol or Vol RV."""
    from engine.csi300_vol_rv_strategy import (
        is_vol_rv_strategy_id as _is_vol_rv_hold,
        vol_rv_forced_short_strike_mode,
        vol_rv_leverage_defaults,
        normalize_short_strike_mode,
    )

    from engine.call_skew_strategy import CallSkewEngine, is_call_skew_strategy_id as _is_call_skew_hold

    if _is_call_skew_hold(strategy_id):
        otm = _call_skew_otm_delta(target_otm_delta)
        eng = CallSkewEngine(
            initial_nav=_INITIAL_NAV,
            universe=universe,
            target_otm_delta=otm,
            long_delta_threshold=long_delta_threshold,
            hedger_mode=hedger_mode,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            vega_hedge_open=vega_hedge_open,
            iv_spread_filter_enabled=bool(iv_spread_filter_enabled) and not bool(vega_hedge_open),
            iv_spread_max=float(iv_spread_max),
        )
        try:
            eng.run()
        except FileNotFoundError as e:
            raise HTTPException(503, str(e)) from e
        except (RuntimeError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        disk = None
        if persist:
            from pathlib import Path

            root = Path(__file__).resolve().parents[3]
            disk = eng.write_holdings_excel(
                root / "data" / "exports" / f"call_skew_{universe}_holdings.xlsx"
            )
        buf = io.BytesIO()
        df = eng.holdings_dataframe()
        with pd.ExcelWriter(buf, engine="openpyxl") as xl:
            df.to_excel(xl, sheet_name="holdings", index=False)
            meta = pd.DataFrame(
                [
                    {"key": "strategy_id", "value": strategy_id},
                    {"key": "universe", "value": universe},
                    {"key": "target_otm_delta", "value": otm},
                    {"key": "long_delta_threshold", "value": long_delta_threshold},
                    {"key": "hedger_mode", "value": hedger_mode},
                    {"key": "price", "value": "option close (mid_price) / futures close"},
                    {"key": "n_rows", "value": len(df)},
                    {"key": "persisted_path", "value": str(disk) if disk else ""},
                ]
            )
            meta.to_excel(xl, sheet_name="meta", index=False)
        buf.seek(0)
        filename = f"qis_call_skew_{universe}_holdings.xlsx"
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        if disk is not None:
            headers["X-Holdings-Path"] = str(disk)
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=headers,
        )

    if _is_vol_rv_hold(strategy_id):
        from engine.csi300_vol_rv_strategy import Csi300VolRvEngine

        forced_sk = vol_rv_forced_short_strike_mode(strategy_id)
        sk_hold = normalize_short_strike_mode(
            forced_sk if forced_sk is not None else short_strike_mode
        )
        dlam, dlo, dhi = vol_rv_leverage_defaults(tilt, sk_hold, strategy_id)
        if lambda_tilt is None:
            lambda_tilt = dlam
        if l_min is None:
            l_min = dlo
        if l_max is None:
            l_max = dhi
        eng = Csi300VolRvEngine(
            initial_nav=_INITIAL_NAV,
            universe=universe,
            tilt=tilt,
            target_otm_delta=target_otm_delta,
            long_delta_threshold=long_delta_threshold,
            lambda_tilt=lambda_tilt,
            l_min=l_min,
            l_max=l_max,
            book_mode=book_mode,
            short_structure=short_structure,
            short_strike_mode=forced_sk if forced_sk is not None else short_strike_mode,
            hedger_mode=hedger_mode,
            option_fee_pct=option_fee_pct,
            option_slippage_pct=option_slippage_pct,
            futures_fee_pct=futures_fee_pct,
            futures_slippage_pct=futures_slippage_pct,
            fix_tc=fix_tc,
            use_vol_bump_tc=use_vol_bump_tc,
            run_ablation=False,
        )
        try:
            eng.run()
        except FileNotFoundError as e:
            raise HTTPException(503, str(e)) from e
        except (RuntimeError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        disk = None
        if persist:
            from pathlib import Path

            root = Path(__file__).resolve().parents[3]
            disk = eng.write_holdings_excel(
                root / "data" / "exports" / f"vol_rv_{universe}_{tilt}_holdings.xlsx"
            )
        buf = io.BytesIO()
        df = eng.holdings_dataframe()
        with pd.ExcelWriter(buf, engine="openpyxl") as xl:
            df.to_excel(xl, sheet_name="holdings", index=False)
            meta = pd.DataFrame(
                [
                    {"key": "strategy_id", "value": strategy_id},
                    {"key": "universe", "value": universe},
                    {"key": "tilt", "value": tilt},
                    {"key": "book_mode", "value": eng.book_mode},
                    {"key": "short_structure", "value": eng.short_structure},
                    {"key": "short_strike_mode", "value": eng.short_strike_mode},
                    {"key": "lambda_tilt", "value": eng.lambda_tilt},
                    {"key": "l_min", "value": eng.l_min},
                    {"key": "l_max", "value": eng.l_max},
                    {"key": "target_otm_delta", "value": target_otm_delta},
                    {"key": "long_delta_threshold", "value": long_delta_threshold},
                    {"key": "hedger_mode", "value": hedger_mode},
                    {"key": "price", "value": "option close (mid_price) / futures close"},
                    {"key": "n_rows", "value": len(df)},
                    {"key": "persisted_path", "value": str(disk) if disk else ""},
                ]
            )
            meta.to_excel(xl, sheet_name="meta", index=False)
        buf.seek(0)
        filename = f"csi300_vol_rv_{universe}_{tilt}_holdings.xlsx"
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        if disk is not None:
            headers["X-Holdings-Path"] = str(disk)
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=headers,
        )

    from engine.calendar_vol_strategy import (
        STRATEGY_BY_ID,
        CalendarVolBacktestEngine,
        default_holdings_export_path,
        normalize_side_mode,
        normalize_signal_mode,
        normalize_spread_mode,
        normalize_tenor_pair,
    )

    if strategy_id not in STRATEGY_BY_ID:
        raise HTTPException(
            404,
            f"Holdings export only for calendar-vol or Vol RV; got {strategy_id}",
        )
    try:
        tp = normalize_tenor_pair(tenor_pair)
        sm = normalize_side_mode(side_mode)
        spm = normalize_spread_mode(spread_mode)
        sig = normalize_signal_mode(signal_mode)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    universe = STRATEGY_BY_ID[strategy_id]
    eng = CalendarVolBacktestEngine(
        universe=universe,
        initial_nav=_INITIAL_NAV,
        z_window=z_window,
        tenor_pair=tp,
        side_mode=sm,
        spread_mode=spm,
        signal_mode=sig,
        stop_loss=bool(stop_loss) and sig in ("quantile", "regime2"),
        max_drawdown_target=max_drawdown_target,
        rebound_ratio=rebound_ratio,
    )
    eng.run()
    if persist:
        disk = eng.write_holdings_excel(
            default_holdings_export_path(universe, tp, sm, spm, sig)
        )
    else:
        disk = None

    buf = io.BytesIO()
    df = eng.holdings_dataframe()
    with pd.ExcelWriter(buf, engine="openpyxl") as xl:
        df.to_excel(xl, sheet_name="holdings", index=False)
        meta = pd.DataFrame(
            [
                {"key": "strategy_id", "value": strategy_id},
                {"key": "universe", "value": universe},
                {"key": "tenor_pair", "value": tp},
                {"key": "side_mode", "value": sm},
                {"key": "spread_mode", "value": spm},
                {"key": "signal_mode", "value": sig},
                {"key": "signal_lag", "value": "t-1 signal → t close execution"},
                {"key": "price", "value": "option/futures close (no settle)"},
                {"key": "n_rows", "value": len(df)},
                {"key": "persisted_path", "value": str(disk) if disk else ""},
            ]
        )
        meta.to_excel(xl, sheet_name="meta", index=False)
    buf.seek(0)
    slug_parts = []
    if tp != "3M-6M":
        slug_parts.append(tp.lower().replace("-", ""))
    if sm != "both":
        slug_parts.append(sm)
    if spm != "iv":
        slug_parts.append(spm)
    if sig != "quantile":
        slug_parts.append(sig)
    slug = ("_" + "_".join(slug_parts)) if slug_parts else ""
    filename = f"{strategy_id}{slug}_holdings.xlsx"
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
    }
    if disk is not None:
        headers["X-Holdings-Path"] = str(disk)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )
