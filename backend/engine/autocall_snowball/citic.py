"""CITIC 波动生息 — dynamic delta-hedge replication via listed index futures."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from engine.autocall_snowball.market_adapter import MarketSeries, load_market
from engine.autocall_snowball.metrics_util import downsample_nav, pack_metrics, yearly_metrics
from engine.autocall_snowball.presets import ANN, merge_citic_params, resolve_universe
from engine.autocall_snowball.pricing import apply_position_filters, citic_tranche_weight


@dataclass
class Tranche:
    idx: int
    start_i: int
    S0: float
    status: str = "active"  # active | cooling | pending
    cooldown_left: int = 0
    end_i: Optional[int] = None


@dataclass
class CiticDaySnap:
    date: str
    fut_code: str
    action: str
    w_target: float
    w_exec: float
    dw: float
    sigma: float
    repo_q: float
    rate: float
    spot: float
    front_settle: float
    tranches: List[Dict[str, Any]] = field(default_factory=list)


def _clip_sigma(v: float, lo: float, hi: float) -> float:
    return float(np.clip(v, lo, hi))


def _clip_q(v: float, lo: float, hi: float) -> float:
    return float(np.clip(v, lo, hi))


def run_citic_single(
    ms: MarketSeries,
    params: Dict[str, Any],
) -> Tuple[pd.Series, pd.Series, Dict[str, Any], Dict[str, CiticDaySnap]]:
    """Run one CITIC preset path. Returns nav, ret, diagnostics, day snaps."""
    n_tranches = int(params.get("n_tranches", 10))
    launch_gap = int(params.get("launch_gap_days", 2))
    tenor_years = float(params.get("tenor_years", 2.0))
    cooldown = int(params.get("cooldown_days", 2))
    tenor_days = int(round(tenor_years * ANN))
    upper = float(params["upper_cap"])
    lower = float(params["lower_floor"])
    sigma_min = float(params["sigma_min"])
    sigma_max = float(params["sigma_max"])
    q_min = float(params["q_min"])
    q_max = float(params["q_max"])
    lock_thr = float(params["lock_threshold"])
    daily_cap = float(params["daily_rebalance_cap"])
    max_w = float(params["max_weight"])
    margin = float(params.get("margin_rate", 0.20))
    fee = float(params.get("futures_fee_pct", 0.0005))
    mgmt = float(params.get("mgmt_fee_pa", 0.01))

    dates = ms.dates
    n = len(dates)
    if n < 30:
        raise ValueError("insufficient history for CITIC backtest")

    # Staggered launch calendar
    tranches: List[Tranche] = []
    for k in range(n_tranches):
        si = min(k * launch_gap, n - 1)
        S0 = float(ms.spot.iloc[si])
        tranches.append(Tranche(idx=k, start_i=si, S0=S0, status="active" if si == 0 or k == 0 else "pending"))
    # Mark pending until start_i
    for t in tranches:
        if t.start_i > 0:
            t.status = "pending"

    nav = np.ones(n, dtype=float)
    w_exec = 0.0
    weights = np.zeros(n)
    targets = np.zeros(n)
    dws = np.zeros(n)
    actions: List[str] = []
    # Factor attribution (simple additive, report-style, ignore compounding)
    fac_vol = np.zeros(n)
    fac_basis = np.zeros(n)
    fac_rate = np.zeros(n)
    snaps: Dict[str, CiticDaySnap] = {}
    blotter: List[Dict[str, Any]] = []

    for i in range(n):
        d = dates[i]
        S = float(ms.spot.iloc[i])
        F = float(ms.front_settle.iloc[i])
        # Same-contract prior settle (avoids roll-day basis jump in fut_ret)
        if i > 0:
            F_prev = float(ms.front_prev_settle.iloc[i])
            if not np.isfinite(F_prev) or F_prev <= 0:
                F_prev = float(ms.front_settle.iloc[i - 1])
        else:
            F_prev = F
        S_prev = float(ms.spot.iloc[i - 1]) if i > 0 else S
        sigma = _clip_sigma(float(ms.sigma_rv.iloc[i]), sigma_min, sigma_max)
        q = _clip_q(float(ms.repo_q.iloc[i]), q_min, q_max)
        r = float(ms.rate.iloc[i])
        code = str(ms.front_code.iloc[i])

        # Update tranche lifecycle
        w_list = []
        tranche_rows = []
        for tr in tranches:
            if tr.status == "pending":
                if i >= tr.start_i:
                    tr.status = "active"
                    tr.S0 = S
                else:
                    tranche_rows.append(
                        {
                            "id": tr.idx,
                            "status": "pending",
                            "start_date": dates[tr.start_i],
                            "S0": None,
                            "ratio": None,
                            "tau": None,
                            "delta": 0.0,
                        }
                    )
                    w_list.append(0.0)
                    continue
            if tr.status == "cooling":
                tr.cooldown_left -= 1
                if tr.cooldown_left <= 0:
                    tr.status = "active"
                    tr.start_i = i
                    tr.S0 = S
                    tr.end_i = None
                else:
                    tranche_rows.append(
                        {
                            "id": tr.idx,
                            "status": "cooling",
                            "start_date": dates[tr.start_i],
                            "S0": tr.S0,
                            "ratio": S / tr.S0 if tr.S0 else None,
                            "tau": 0.0,
                            "delta": 0.0,
                        }
                    )
                    w_list.append(0.0)
                    continue

            # active
            age = i - tr.start_i
            ratio = S / tr.S0 if tr.S0 > 0 else 1.0
            knocked = ratio >= upper
            expired = age >= tenor_days
            if knocked or expired:
                tr.status = "cooling"
                tr.cooldown_left = cooldown
                tr.end_i = i
                tranche_rows.append(
                    {
                        "id": tr.idx,
                        "status": "knockout" if knocked else "expired",
                        "start_date": dates[tr.start_i],
                        "S0": round(tr.S0, 4),
                        "ratio": round(ratio, 6),
                        "tau": 0.0,
                        "delta": 0.0,
                    }
                )
                w_list.append(0.0)
                continue

            tau = max(0.0, (tenor_days - age) / ANN)
            wi = citic_tranche_weight(
                S,
                tr.S0,
                tau,
                sigma,
                r,
                q,
                upper_cap=upper,
                lower_floor=lower,
                max_weight=max_w,
            )
            w_list.append(wi)
            tranche_rows.append(
                {
                    "id": tr.idx,
                    "status": "active",
                    "start_date": dates[tr.start_i],
                    "S0": round(tr.S0, 4),
                    "ratio": round(ratio, 6),
                    "tau": round(tau, 4),
                    "delta": round(wi, 6),
                }
            )

        w_target = float(np.mean(w_list)) if w_list else 0.0
        w_new, action = apply_position_filters(
            w_target,
            w_exec,
            lock_threshold=lock_thr,
            daily_cap=daily_cap,
            max_weight=max_w,
        )
        dw = w_new - w_exec

        # PnL for day i (mark-to-market on futures settle + cash interest)
        if i == 0:
            day_ret = 0.0
            vol_pnl = basis_pnl = rate_pnl = 0.0
        else:
            spot_ret = S / S_prev - 1.0
            fut_ret = F / F_prev - 1.0
            # Equity / vol factor ≈ spot move on executed weight
            vol_pnl = w_exec * spot_ret
            # Basis ≈ futures vs spot differential on weight
            basis_pnl = w_exec * (fut_ret - spot_ret)
            # Idle cash earns rate (capital not in margin)
            cash_frac = max(0.0, 1.0 - abs(w_exec) * margin)
            rate_pnl = cash_frac * (r / ANN)
            trade_cost = abs(dw) * fee
            mgmt_drag = mgmt / ANN
            day_ret = vol_pnl + basis_pnl + rate_pnl - trade_cost - mgmt_drag
            nav[i] = nav[i - 1] * (1.0 + day_ret)

        fac_vol[i] = vol_pnl if i else 0.0
        fac_basis[i] = basis_pnl if i else 0.0
        fac_rate[i] = rate_pnl if i else 0.0

        w_exec = w_new
        weights[i] = w_exec
        targets[i] = w_target
        dws[i] = dw
        actions.append(action)

        snap = CiticDaySnap(
            date=d,
            fut_code=code,
            action=action,
            w_target=round(w_target, 6),
            w_exec=round(w_exec, 6),
            dw=round(dw, 6),
            sigma=round(sigma, 6),
            repo_q=round(q, 6),
            rate=round(r, 6),
            spot=round(S, 4),
            front_settle=round(F, 4),
            tranches=tranche_rows,
        )
        snaps[d] = snap
        if abs(dw) > 1e-8:
            blotter.append(
                {
                    "d": d,
                    "code": code,
                    "action": action,
                    "dw": round(dw, 6),
                    "w_exec": round(w_exec, 6),
                    "w_target": round(w_target, 6),
                }
            )

    nav_s = pd.Series(nav, index=dates, name="nav")
    ret_s = nav_s.pct_change().fillna(0.0)
    # Cumulative factor curves (additive)
    cum_vol = np.cumsum(fac_vol)
    cum_basis = np.cumsum(fac_basis)
    cum_rate = np.cumsum(fac_rate)

    # Rebalance quantiles
    qs = [0.0, 0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.99, 1.0]
    labels = ["min", "p1", "p5", "p10", "p25", "p50", "p75", "p90", "p99", "max"]
    qvals = np.quantile(dws, qs) if len(dws) else np.zeros(len(qs))
    rebalance_quantiles = {lab: round(float(v), 6) for lab, v in zip(labels, qvals)}

    # Yearly factor table
    idx = pd.to_datetime(dates)
    yearly_attr = []
    for year in sorted({int(y) for y in idx.year}):
        mask = np.array([int(pd.Timestamp(d).year) == year for d in dates])
        yearly_attr.append(
            {
                "year": year,
                "vol_pnl": round(float(fac_vol[mask].sum()) * 100.0, 4),
                "basis_pnl": round(float(fac_basis[mask].sum()) * 100.0, 4),
                "rate_pnl": round(float(fac_rate[mask].sum()) * 100.0, 4),
            }
        )
    yearly_attr.append(
        {
            "year": "total",
            "vol_pnl": round(float(fac_vol.sum()) * 100.0, 4),
            "basis_pnl": round(float(fac_basis.sum()) * 100.0, 4),
            "rate_pnl": round(float(fac_rate.sum()) * 100.0, 4),
        }
    )

    diag = {
        "weight_series": [
            {"d": d, "w": round(float(weights[i]), 6), "w_target": round(float(targets[i]), 6), "nav": round(float(nav[i]), 6)}
            for i, d in enumerate(dates)
            if i % max(1, len(dates) // 1200) == 0 or i == len(dates) - 1
        ],
        "rebalance_quantiles": rebalance_quantiles,
        "factor_attribution": {
            "curves": [
                {
                    "d": d,
                    "vol": round(float(cum_vol[i]) * 100.0, 4),
                    "basis": round(float(cum_basis[i]) * 100.0, 4),
                    "rate": round(float(cum_rate[i]) * 100.0, 4),
                    "nav": round(float(nav[i]), 6),
                }
                for i, d in enumerate(dates)
                if i % max(1, len(dates) // 1200) == 0 or i == len(dates) - 1
            ],
            "yearly": yearly_attr,
        },
        "blotter_sample": blotter[-200:],
        "params": params,
    }
    return nav_s, ret_s, diag, snaps


def run_citic(
    *,
    market: str = "CN",
    universe: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    uni = resolve_universe(market, universe)
    p = merge_citic_params(params, market=uni["market"])
    ms = load_market(uni["market"], uni["key"], start=start, end=end, rv_window=int(p.get("rv_window", 126)))

    compare = bool(p.get("compare_presets", True))
    preset_navs: Dict[str, List[Dict[str, Any]]] = {}
    preset_metrics: Dict[str, Any] = {}
    primary_snaps: Dict[str, CiticDaySnap] = {}
    primary_diag: Dict[str, Any] = {}
    primary_nav: Optional[pd.Series] = None
    primary_ret: Optional[pd.Series] = None

    preset_ids = list(range(1, 6)) if compare else [int(p["preset"])]
    for pid in preset_ids:
        pp = merge_citic_params({**p, "preset": pid, "compare_presets": False}, market=uni["market"])
        # Apply this preset's risk knobs from CITIC_PRESETS (merge already does)
        nav, ret, diag, snaps = run_citic_single(ms, pp)
        key = f"preset_{pid}"
        base = float(nav.iloc[0]) or 1.0
        nav_m = nav / base
        preset_navs[key] = downsample_nav(nav_m)
        preset_metrics[key] = pack_metrics(nav_m, ret)
        if pid == int(p["preset"]):
            primary_nav, primary_ret, primary_diag, primary_snaps = nav_m, ret, diag, snaps

    assert primary_nav is not None and primary_ret is not None

    # Benchmark = spot multiple
    spot = ms.spot.reindex(primary_nav.index).astype(float)
    spot_m = spot / float(spot.iloc[0])
    spot_ret = spot_m.pct_change().fillna(0.0)

    # Inspect index: light per-day pointers
    inspect_index = {
        d: {
            "fut_code": s.fut_code,
            "action": s.action,
            "w_exec": s.w_exec,
            "w_target": s.w_target,
            "dw": s.dw,
        }
        for d, s in primary_snaps.items()
    }

    payload = {
        "strategy_id": "autocall_snowball_citic",
        "strategy_name": f"CITIC Vol Yield ({uni['label']})",
        "description": "场内期货动态 Delta 对冲复制 · 多子策略滚动波动生息",
        "legs": [
            {"id": "fut", "weight": 1.0, "product": uni["fut_root"], "tenor": "quarter"},
            {"id": "cash", "weight": 0.0, "product": "MMF", "tenor": "ON"},
        ],
        "params": {
            **p,
            "market": uni["market"],
            "universe": uni["key"],
            "label": uni["label"],
        },
        "nav": downsample_nav(primary_nav),
        "nav_daily": [{"d": str(d), "nav": round(float(v), 8)} for d, v in primary_nav.items()],
        "metrics": pack_metrics(primary_nav, primary_ret),
        "yearly_metrics": yearly_metrics(primary_nav, primary_ret),
        "summary": {
            "start": str(primary_nav.index[0]),
            "end": str(primary_nav.index[-1]),
            "n_days": int(len(primary_nav)),
            "final_nav": round(float(primary_nav.iloc[-1]), 6),
            "final_nav_multiple": round(float(primary_nav.iloc[-1]), 6),
            "total_cost": 0.0,
            "benchmark_multiple": round(float(spot_m.iloc[-1]), 6),
        },
        "citic": {
            "preset_navs": {
                **preset_navs,
                "benchmark": downsample_nav(spot_m),
            },
            "preset_metrics": {
                **preset_metrics,
                "benchmark": pack_metrics(spot_m, spot_ret),
            },
            "weight_series": primary_diag.get("weight_series", []),
            "rebalance_quantiles": primary_diag.get("rebalance_quantiles", {}),
            "factor_attribution": primary_diag.get("factor_attribution", {}),
            "inspect_index": inspect_index,
            "blotter_sample": primary_diag.get("blotter_sample", []),
        },
        "_snaps": primary_snaps,  # stripped before cache
    }
    return payload


def inspect_citic_date(
    *,
    market: str,
    universe: Optional[str],
    date: str,
    params: Optional[Dict[str, Any]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> Dict[str, Any]:
    uni = resolve_universe(market, universe)
    p = merge_citic_params(params, market=uni["market"])
    ms = load_market(uni["market"], uni["key"], start=start, end=end, rv_window=int(p.get("rv_window", 126)))
    _nav, _ret, _diag, snaps = run_citic_single(ms, p)
    d = str(date)[:10]
    # nearest date
    if d not in snaps:
        keys = sorted(snaps.keys())
        prev = [k for k in keys if k <= d]
        d = prev[-1] if prev else keys[0]
    snap = snaps[d]
    return {
        "date": d,
        "strategy_type": "citic",
        "market": uni["market"],
        "universe": uni["key"],
        "fut_code": snap.fut_code,
        "action": snap.action,
        "w_target": snap.w_target,
        "w_exec": snap.w_exec,
        "dw": snap.dw,
        "sigma_6m": snap.sigma,
        "repo_q": snap.repo_q,
        "rate": snap.rate,
        "spot": snap.spot,
        "front_settle": snap.front_settle,
        "tranches": snap.tranches,
    }
