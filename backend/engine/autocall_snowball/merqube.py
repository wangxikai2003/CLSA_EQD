"""MerQube Vol Advantage + CAIE laddered autocallable / TRS stack."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple  # Tuple used by coupon cache key

import numpy as np
import pandas as pd

from engine.autocall_snowball.market_adapter import MarketSeries, load_market
from engine.autocall_snowball.metrics_util import downsample_nav, pack_metrics, yearly_metrics
from engine.autocall_snowball.presets import ANN, merge_merqube_params, resolve_universe
from engine.autocall_snowball.pricing import phoenix_batch_mtm, solve_zero_npv_coupon


@dataclass
class SnowballBatch:
    batch_id: int
    start_i: int
    S0: float
    coupon_pa: float
    status: str = "lock"  # lock | safe | pause | called | matured
    called_i: Optional[int] = None
    accrued_coupon: float = 0.0
    mtm: float = 1.0


def _is_week_end(dates: List[str], i: int) -> bool:
    d = pd.Timestamp(dates[i])
    if i == len(dates) - 1:
        return True
    nxt = pd.Timestamp(dates[i + 1])
    return nxt.isocalendar()[1] != d.isocalendar()[1] or nxt.year != d.year


def _roll_weights(
    dates: List[str],
    front_ym: pd.Series,
    *,
    roll_start_dtd: int = 6,
    roll_days: int = 5,
    roll_fraction: float = 0.20,
) -> Tuple[np.ndarray, np.ndarray]:
    """Return (w_front, w_next) with 5-day 20% roll starting 6 DTD before month change."""
    n = len(dates)
    w_front = np.ones(n)
    w_next = np.zeros(n)
    # Approximate DTD: days until front_ym changes
    yms = [str(front_ym.iloc[i]) for i in range(n)]
    for i in range(n):
        # find next change
        change = None
        for j in range(i + 1, n):
            if yms[j] != yms[i]:
                change = j
                break
        if change is None:
            w_front[i], w_next[i] = 1.0, 0.0
            continue
        dtd = change - i
        # roll window: dtd in [roll_start_dtd, roll_start_dtd - roll_days + 1]
        if dtd > roll_start_dtd:
            w_front[i], w_next[i] = 1.0, 0.0
        elif dtd > roll_start_dtd - roll_days:
            # day 0 of roll when dtd == roll_start_dtd → still mostly front
            step = roll_start_dtd - dtd  # 0..roll_days-1
            moved = min(1.0, (step + 1) * roll_fraction)
            w_front[i] = max(0.0, 1.0 - moved)
            w_next[i] = min(1.0, moved)
        else:
            w_front[i], w_next[i] = 0.0, 1.0
    return w_front, w_next


def run_layer1(ms: MarketSeries, params: Dict[str, Any]) -> Dict[str, Any]:
    dates = ms.dates
    n = len(dates)
    vol_target = float(params["vol_target"])
    max_exp = float(params["max_exposure"])
    deduction = float(params["deduction_pa"])
    roll_start = int(params.get("roll_start_dtd", 6))
    roll_days = int(params.get("roll_days", 5))
    roll_frac = float(params.get("roll_fraction", 0.20))

    # Front ym from codes
    front_ym = ms.front_code.map(lambda c: "".join(ch for ch in str(c) if ch.isdigit())[-4:] if any(ch.isdigit() for ch in str(c)) else "0000")
    w_f, w_n = _roll_weights(dates, front_ym, roll_start_dtd=roll_start, roll_days=roll_days, roll_fraction=roll_frac)

    und = np.ones(n)
    for i in range(1, n):
        # Prefer same-contract prior settle on the front leg (roll-safe)
        f1 = float(ms.front_settle.iloc[i])
        f0 = float(ms.front_prev_settle.iloc[i]) if hasattr(ms, "front_prev_settle") else float(ms.front_settle.iloc[i - 1])
        if not np.isfinite(f0) or f0 <= 0:
            f0 = float(ms.front_settle.iloc[i - 1])
        n0, n1 = float(ms.next_settle.iloc[i - 1]), float(ms.next_settle.iloc[i])
        r_f = f1 / f0 - 1.0 if f0 else 0.0
        r_n = n1 / n0 - 1.0 if n0 else 0.0
        # use previous day roll weights
        und[i] = und[i - 1] * (1.0 + w_f[i - 1] * r_f + w_n[i - 1] * r_n)

    leverage = np.ones(n)
    for i in range(n):
        if i == 0 or _is_week_end(dates, i):
            sig = max(float(ms.sigma_fv.iloc[i]), 1e-6)
            leverage[i] = min(max_exp, vol_target / sig)
        else:
            leverage[i] = leverage[i - 1]

    index = np.ones(n)
    decrement_drag = np.zeros(n)
    cum_dec = 0.0
    for i in range(1, n):
        d0 = pd.Timestamp(dates[i - 1])
        d1 = pd.Timestamp(dates[i])
        cal_days = max(1, (d1 - d0).days)
        und_ret = und[i] / und[i - 1] - 1.0
        dec = deduction * cal_days / 360.0
        cum_dec += dec
        decrement_drag[i] = cum_dec
        index[i] = index[i - 1] * (1.0 + leverage[i - 1] * und_ret) - dec * index[i - 1]
        # equivalent: index grows with leveraged und then subtract deduction * level
        # rewritten stably:
        # index[i] = index[i-1] * (1 + L * und_ret - dec)

    # rebuild stably
    index = np.ones(n)
    for i in range(1, n):
        d0 = pd.Timestamp(dates[i - 1])
        d1 = pd.Timestamp(dates[i])
        cal_days = max(1, (d1 - d0).days)
        und_ret = und[i] / und[i - 1] - 1.0
        dec = deduction * cal_days / 360.0
        index[i] = index[i - 1] * (1.0 + leverage[i - 1] * und_ret - dec)

    spot0 = float(ms.spot.iloc[0]) or 1.0
    spot_m = (ms.spot.astype(float) / spot0).to_numpy()

    return {
        "dates": dates,
        "index": index,
        "underlying": und,
        "leverage": leverage,
        "decrement_drag": decrement_drag,
        "w_front": w_f,
        "w_next": w_n,
        "spot_multiple": spot_m,
    }


def _mtm_batch(
    batch: SnowballBatch,
    idx_level: float,
    i: int,
    dates: List[str],
    params: Dict[str, Any],
    r: float,
    sigma: float,
) -> None:
    """Update batch status + semi-analytic Phoenix/JPM MTM."""
    tenor = float(params["tenor_years"])
    lockup = float(params["lockup_years"])
    ko = float(params["ko_barrier"])
    cpn_b = float(params["coupon_barrier"])
    ki = float(params["ki_barrier"])
    obs_freq = str(params.get("obs_freq") or "monthly")
    deduction = float(params.get("deduction_pa", 0.06))
    age_years = (i - batch.start_i) / ANN
    rem = max(0.0, tenor - age_years)
    lockup_remaining = max(0.0, lockup - age_years)
    ratio = idx_level / batch.S0 if batch.S0 else 1.0

    if batch.status in ("called", "matured"):
        return

    if age_years < lockup:
        batch.status = "lock"
    elif ratio < cpn_b:
        batch.status = "pause"
    else:
        batch.status = "safe"

    # Autocall observation after lockup
    steps_per_year = 12 if obs_freq != "annual" else 1
    if age_years >= lockup and ratio >= ko:
        d = pd.Timestamp(dates[i])
        obs_hit = d.day <= 5 or abs((i - batch.start_i) % max(1, int(ANN / steps_per_year))) < 2
        if obs_freq == "annual":
            # Annual review ≈ anniversary window
            obs_hit = abs((i - batch.start_i) % max(1, int(ANN))) < 3
        if obs_hit:
            batch.status = "called"
            batch.called_i = i
            if obs_freq == "annual":
                # JPM: lump-sum notional + accrued coupon_pa * t
                batch.mtm = 1.0 + batch.coupon_pa * age_years
            else:
                # Phoenix: notional only — coupons accrued externally via cpn_ret
                batch.mtm = 1.0
            return

    if rem <= 1e-8:
        batch.status = "matured"
        batch.mtm = 1.0 if ratio >= ki else float(ratio)
        return

    batch.mtm = phoenix_batch_mtm(
        ratio=ratio,
        rem=rem,
        coupon_pa=batch.coupon_pa,
        r=r,
        sigma=sigma,
        deduction=deduction,
        ko=ko,
        cpn_barrier=cpn_b,
        ki=ki,
        status=batch.status,
        obs_freq=obs_freq,
        lockup_remaining=lockup_remaining,
    )
    if batch.status != "pause":
        batch.accrued_coupon += batch.coupon_pa / ANN


def _active_batches(batches: List[SnowballBatch], i: int) -> List[SnowballBatch]:
    active: List[SnowballBatch] = []
    for b in batches:
        if b.start_i > i:
            continue
        if b.status in ("called", "matured"):
            # keep on the settlement day only
            if b.called_i is None or b.called_i < i:
                continue
        active.append(b)
    return active


def run_layers_2_3(
    ms: MarketSeries,
    layer1: Dict[str, Any],
    params: Dict[str, Any],
) -> Dict[str, Any]:
    dates = layer1["dates"]
    index = layer1["index"]
    n = len(dates)
    batches: List[SnowballBatch] = []
    coupon_path: List[Dict[str, Any]] = []
    next_id = 0
    coupon_cache: Dict[Tuple[float, float, float, float, str], float] = {}
    n_paths = int(params.get("n_paths_coupon", 1000))
    n_paths = int(max(200, min(n_paths, 2000)))
    deduction = float(params["deduction_pa"])
    obs_freq = str(params.get("obs_freq") or "monthly")

    for i in range(n):
        if i == 0 or _is_week_end(dates, i):
            sig = float(ms.sigma_fv.iloc[i])
            r = float(ms.rate.iloc[i])
            q = max(0.0, float(ms.repo_q.iloc[i]))
            key = (round(r, 3), round(sig, 2), round(deduction, 3), round(q, 3), obs_freq)
            if key in coupon_cache:
                c = coupon_cache[key]
            else:
                c = solve_zero_npv_coupon(
                    r=r,
                    sigma=sig,
                    q=q,
                    deduction=deduction,
                    tenor_years=float(params["tenor_years"]),
                    lockup_years=float(params["lockup_years"]),
                    ko=float(params["ko_barrier"]),
                    cpn_barrier=float(params["coupon_barrier"]),
                    ki=float(params["ki_barrier"]),
                    obs_freq=obs_freq,
                    n_paths=n_paths,
                    seed=20261020 + (hash(key) % 10_000),
                )
                coupon_cache[key] = float(c)
            batches.append(
                SnowballBatch(
                    batch_id=next_id,
                    start_i=i,
                    S0=float(index[i]),
                    coupon_pa=float(c),
                    status="lock",
                )
            )
            coupon_path.append({"d": dates[i], "coupon_pa": round(float(c), 6), "batch_id": next_id})
            next_id += 1

        r = float(ms.rate.iloc[i])
        sig = float(ms.sigma_fv.iloc[i])
        for b in batches:
            if b.status in ("called", "matured"):
                continue
            _mtm_batch(b, float(index[i]), i, dates, params, r, sig)

    # MQAUTOCL / CAIE: coupon accrual + unclipped ΔMTM (real tail discount)
    mq = np.ones(n)
    caie = np.ones(n)
    receive = np.ones(n)
    net_mtm = np.zeros(n)
    trs_spread = float(params.get("trs_spread_bps", 10.0)) / 10000.0
    etf_fee = float(params.get("etf_fee_pa", 0.0074))
    prev_avg_mtm = 1.0

    for i in range(n):
        active = _active_batches(batches, i)
        if not active and batches:
            # fallback: most recent 52 starts still "alive" for display continuity
            active = [b for b in batches if b.start_i <= i][-52:]
        avg_mtm = float(np.mean([b.mtm for b in active])) if active else 1.0
        paying = [b for b in active if b.status in ("lock", "safe", "called")]
        avg_cpn = float(np.mean([b.coupon_pa for b in paying])) if paying else 0.0
        # fraction of ladder currently accruing coupons (Phoenix monthly)
        pay_frac = (len(paying) / len(active)) if active else 0.0
        r = float(ms.rate.iloc[i])
        net_mtm[i] = avg_mtm - 1.0
        if i == 0:
            mq[i] = 1.0
            caie[i] = 1.0
            receive[i] = 1.0
            prev_avg_mtm = avg_mtm
            continue
        mtm_ret = (avg_mtm / prev_avg_mtm - 1.0) if prev_avg_mtm > 1e-8 else 0.0
        if not math.isfinite(mtm_ret):
            mtm_ret = 0.0
        cpn_ret = (avg_cpn / ANN) * pay_frac if obs_freq != "annual" else 0.0
        mq_ret = mtm_ret + cpn_ret
        mq[i] = max(1e-8, mq[i - 1] * (1.0 + mq_ret))
        # CAIE: receive MQAUTOCL TR + collateral r, pay r+10bps, minus ETF fee
        caie_ret = mq_ret + r / ANN - (r + trs_spread) / ANN - etf_fee / ANN
        caie[i] = max(1e-8, caie[i - 1] * (1.0 + caie_ret))
        receive[i] = mq[i]
        prev_avg_mtm = avg_mtm

    # Final scatter snapshot + lineage
    last_i = n - 1
    live_final = []
    lineage_called = 0
    lineage_coupons_ok = 0
    lineage_obs = 0
    lineage_ki_hit = 0
    tenures: List[float] = []
    for b in batches:
        if b.start_i > last_i:
            continue
        if b.status == "called" and b.called_i is not None:
            lineage_called += 1
            tenures.append((b.called_i - b.start_i) / ANN)
        if b.status == "matured":
            tenures.append((last_i - b.start_i) / ANN)
            if b.mtm < 0.999:
                lineage_ki_hit += 1
        age = (last_i - b.start_i) / ANN
        rem = max(0.0, float(params["tenor_years"]) - age)
        if b.status not in ("called", "matured") or (b.called_i == last_i):
            live_final.append(
                {
                    "batch_id": int(b.batch_id),
                    "remaining_years": round(float(rem), 3),
                    "mtm_pct": round(float((b.mtm - 1.0) * 100.0), 3),
                    "status": str(b.status),
                    "coupon_pa": round(float(b.coupon_pa), 4),
                    "start": dates[b.start_i],
                }
            )
        lineage_obs += 1
        if b.status != "pause":
            lineage_coupons_ok += 1

    avg_coupon = float(np.mean([b.coupon_pa for b in batches])) if batches else 0.0
    avg_tenure = float(np.mean(tenures)) if tenures else 1.5
    cpn_success = float(lineage_coupons_ok / max(1, lineage_obs))
    ki_rate = float(lineage_ki_hit / max(1, len(batches)))
    preserve_rate = float(1.0 - ki_rate)

    mq_s = pd.Series(mq, index=dates)
    roll = mq_s.pct_change(252).dropna()
    hist_bins = list(np.linspace(-0.6, 0.6, 25))
    counts, edges = np.histogram(roll.to_numpy(), bins=hist_bins)
    roll_hist = [
        {
            "x0": round(float(edges[i]), 4),
            "x1": round(float(edges[i + 1]), 4),
            "n": int(counts[i]),
            "tail": bool(edges[i + 1] <= -0.40),
        }
        for i in range(len(counts))
    ]

    return {
        "mqautocl": mq,
        "caie": caie,
        "coupon_path": coupon_path,
        "scatter": live_final,
        "trs": {
            "receive_leg": round(float(receive[-1]), 6),
            "pay_leg": 1.0,
            "net_mtm_pct": round(float(net_mtm[-1]) * 100.0, 4),
            "series": [
                {
                    "d": dates[i],
                    "receive": round(float(mq[i]), 6),
                    "pay": 1.0,
                    "net_mtm_pct": round(float(net_mtm[i]) * 100.0, 4),
                }
                for i in range(0, n, max(1, n // 800))
            ],
        },
        "lineage_kpis": {
            "avg_coupon_pa": round(avg_coupon, 4),
            "avg_tenure_years": round(avg_tenure, 3),
            "coupon_success_rate": round(cpn_success, 4),
            "principal_preserve_rate": round(preserve_rate, 4),
            "ki_breach_rate": round(ki_rate, 4),
            "n_batches": int(len(batches)),
            "n_live": int(len(live_final)),
        },
        "roll_12m_hist": roll_hist,
        "batches": batches,
        "net_mtm": net_mtm,
    }


def run_merqube(
    *,
    market: str = "US",
    universe: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    uni = resolve_universe(market, universe)
    p = merge_merqube_params(params, uni)
    p["n_paths_coupon"] = int(max(200, min(int(p.get("n_paths_coupon", 1000)), 2000)))
    ms = load_market(uni["market"], uni["key"], start=start, end=end)

    l1 = run_layer1(ms, p)
    l23 = run_layers_2_3(ms, l1, p)

    dates = l1["dates"]
    caie = pd.Series(l23["caie"], index=dates)
    base = float(caie.iloc[0]) or 1.0
    nav = caie / base
    ret = nav.pct_change().fillna(0.0)
    mq = pd.Series(l23["mqautocl"], index=dates) / (float(l23["mqautocl"][0]) or 1.0)
    l1_nav = pd.Series(l1["index"], index=dates)
    l1_nav = l1_nav / (float(l1_nav.iloc[0]) or 1.0)
    spot_m = pd.Series(l1["spot_multiple"], index=dates)

    # Payoff schematic for Layer 2
    payoff_schema = {
        "tenor_years": p["tenor_years"],
        "lockup_years": p["lockup_years"],
        "ko_barrier": p["ko_barrier"],
        "coupon_barrier": p["coupon_barrier"],
        "ki_barrier": p["ki_barrier"],
        "obs_freq": p.get("obs_freq", "monthly"),
        "points": [
            {"x": 0.0, "y": 0.0, "label": "KI loss"},
            {"x": p["ki_barrier"], "y": 1.0, "label": "KI barrier"},
            {"x": p["coupon_barrier"], "y": 1.0, "label": "coupon barrier"},
            {"x": p["ko_barrier"], "y": 1.0 + float(l23["coupon_path"][0]["coupon_pa"] if l23["coupon_path"] else 0.12), "label": "KO"},
            {"x": 1.3, "y": 1.0 + float(l23["coupon_path"][0]["coupon_pa"] if l23["coupon_path"] else 0.12), "label": "above KO"},
        ],
    }

    step = max(1, len(dates) // 1200)
    layer1_view = {
        "nav": [
            {
                "d": dates[i],
                "mquslva": round(float(l1_nav.iloc[i]), 6),
                "spot": round(float(spot_m.iloc[i]), 6),
                "leverage": round(float(l1["leverage"][i]), 4),
                "decrement_drag": round(float(l1["decrement_drag"][i]), 6),
            }
            for i in range(0, len(dates), step)
        ],
    }

    payload = {
        "strategy_id": "autocall_snowball_merqube",
        "strategy_name": f"MerQube / CAIE ({uni['label']})",
        "description": "Vol Advantage 指数 + 周度阶梯雪球 + ETF/TRS 资金账本",
        "legs": [
            {"id": "l1", "weight": 1.0, "product": uni["fut_root"], "tenor": "vol-target"},
            {"id": "l3", "weight": 1.0, "product": "MQAUTOCL", "tenor": "ladder"},
        ],
        "params": {**p, "market": uni["market"], "universe": uni["key"], "label": uni["label"]},
        "nav": downsample_nav(nav),
        "nav_daily": [{"d": str(d), "nav": round(float(v), 8)} for d, v in nav.items()],
        "metrics": pack_metrics(nav, ret),
        "yearly_metrics": yearly_metrics(nav, ret),
        "summary": {
            "start": str(nav.index[0]),
            "end": str(nav.index[-1]),
            "n_days": int(len(nav)),
            "final_nav": round(float(nav.iloc[-1]), 6),
            "final_nav_multiple": round(float(nav.iloc[-1]), 6),
            "total_cost": 0.0,
            "mqautocl_multiple": round(float(mq.iloc[-1]), 6),
            "l1_multiple": round(float(l1_nav.iloc[-1]), 6),
        },
        "merqube": {
            "layer1": layer1_view,
            "layer2": {
                "coupon_path": l23["coupon_path"],
                "payoff_schema": payoff_schema,
            },
            "layer3": {
                "scatter": l23["scatter"],
                "trs": l23["trs"],
            },
            "lineage_kpis": l23["lineage_kpis"],
            "roll_12m_hist": l23["roll_12m_hist"],
            "compare_nav": [
                {
                    "d": dates[i],
                    "caie": round(float(nav.iloc[i]), 6),
                    "mqautocl": round(float(mq.iloc[i]), 6),
                    "spot": round(float(spot_m.iloc[i]), 6),
                    "l1": round(float(l1_nav.iloc[i]), 6),
                }
                for i in range(0, len(dates), step)
            ],
        },
        "_batches": l23["batches"],
        "_l1": l1,
    }
    return payload


def inspect_merqube_date(
    *,
    market: str,
    universe: Optional[str],
    date: str,
    params: Optional[Dict[str, Any]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> Dict[str, Any]:
    uni = resolve_universe(market, universe)
    p = merge_merqube_params(params, uni)
    p["n_paths_coupon"] = int(max(200, min(int(p.get("n_paths_coupon", 1000)), 2000)))
    ms = load_market(uni["market"], uni["key"], start=start, end=end)
    l1 = run_layer1(ms, p)
    l23 = run_layers_2_3(ms, l1, p)
    dates = l1["dates"]
    d = str(date)[:10]
    if d not in dates:
        prev = [x for x in dates if x <= d]
        d = prev[-1] if prev else dates[0]
    i = dates.index(d)
    # rebuild scatter as-of date
    scatter = []
    for b in l23["batches"]:
        if b.start_i > i:
            continue
        if b.status == "called" and b.called_i is not None and b.called_i < i:
            continue
        age = (i - b.start_i) / ANN
        rem = max(0.0, float(p["tenor_years"]) - age)
        scatter.append(
            {
                "batch_id": b.batch_id,
                "remaining_years": round(rem, 3),
                "mtm_pct": round((b.mtm - 1.0) * 100.0, 3),
                "status": b.status,
                "coupon_pa": round(b.coupon_pa, 4),
                "start": dates[b.start_i],
            }
        )
    return {
        "date": d,
        "strategy_type": "merqube_caie",
        "market": uni["market"],
        "universe": uni["key"],
        "layer1": {
            "index": round(float(l1["index"][i]), 6),
            "leverage": round(float(l1["leverage"][i]), 4),
            "w_front": round(float(l1["w_front"][i]), 4),
            "w_next": round(float(l1["w_next"][i]), 4),
        },
        "scatter": scatter,
        "trs": {
            "receive_leg": round(float(l23["mqautocl"][i]), 6),
            "pay_leg": 1.0,
            "net_mtm_pct": round(float(l23["net_mtm"][i]) * 100.0, 4),
        },
        "n_live": len(scatter),
    }


# Expose roll helper for tests
roll_front_next_weights = _roll_weights
