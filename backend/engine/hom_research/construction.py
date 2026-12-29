"""Vintage construction: expiry, contract selection, weights and sizing."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from engine.hom_research import moments, pricing
from engine.hom_research.config import BUCKET_SIDE, BUCKETS
from engine.hom_research.data import Q_BELOW_INTRINSIC, Q_GREEKS, Q_IV_RANGE, Q_NO_IV, Q_NO_QUOTE, Q_REPRICE

MONTH_SESSIONS = 21


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    name: str
    short_name: str
    order: int
    long_signs: Dict[str, float]
    weight_methods: Tuple[str, ...]


def get_spec(strategy_id: str) -> StrategySpec:
    from engine.hom_research.kurtosis_strategy import SPEC as KURT
    from engine.hom_research.skewness_strategy import SPEC as SKEW

    return {SKEW.strategy_id: SKEW, KURT.strategy_id: KURT}[strategy_id]


@dataclass
class Proposal:
    expiry: str
    rows: np.ndarray
    lots: np.ndarray
    buckets: List[str]
    raw: np.ndarray
    moment_exposure: float = 0.0
    coverage: float = 0.0


def strip_screen(cfg: Dict[str, Any]) -> Tuple[float, float]:
    m = cfg["moments"]
    return (float(m["strip_min_delta"]), float(m["strip_min_price_ticks"]) * float(cfg["costs"]["tick"]))


def side_sign(spec: StrategySpec, cfg: Dict[str, Any], side: str) -> float:
    direction = 1.0 if cfg["direction"] == "long" else -1.0
    if side == "atm":
        mode = cfg["construction"]["atm_direction"]
        if mode == "long":
            return 1.0
        if mode == "short":
            return -1.0
    return spec.long_signs[side] * direction


def build_tradable_mask(mkt, cfg: Dict[str, Any]) -> Tuple[np.ndarray, Dict[str, int]]:
    """Row-level tradability using only information known on that row's date."""
    f = cfg["filters"]
    q = mkt.quality
    reasons: Dict[str, np.ndarray] = {
        "missing_quote": (q & Q_NO_QUOTE) != 0,
        "missing_iv": (q & Q_NO_IV) != 0,
        "abnormal_greeks": ((q & (Q_GREEKS | Q_IV_RANGE)) != 0) | (mkt.vega <= 1e-6),
        "expired": mkt.days <= 0,
    }
    if f["enabled"]:
        tick = cfg["costs"]["tick"]
        with np.errstate(invalid="ignore"):
            reasons["abnormal_iv"] = ~((mkt.iv_raw >= f["iv_min"]) & (mkt.iv_raw <= f["iv_max"]))
            reasons["low_price"] = ~(mkt.px >= f["min_price_ticks"] * tick - 1e-9)
        if f["exclude_stale_iv"]:
            reasons["stale_iv"] = (q & (Q_BELOW_INTRINSIC | Q_REPRICE)) != 0
        if mkt.has_liquidity:
            vol = np.nan_to_num(mkt.volume)
            oi = np.nan_to_num(mkt.oi)
            avg = mkt.avg_volume(f["liquidity_window"])
            reasons["zero_volume"] = vol <= 0
            reasons["low_volume"] = (vol < f["min_volume"]) | (avg < f["min_avg_volume"])
            reasons["low_oi"] = oi < f["min_oi"]
    bad = np.zeros(mkt.n_rows, dtype=bool)
    stats = {}
    for k, v in reasons.items():
        bad |= v
        stats[k] = int(v.sum())
    return ~bad, stats


def expiry_bands(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    lc = cfg["lifecycle"]
    if lc["dte_bands"]:
        tot = sum(b["share"] for b in lc["dte_bands"])
        return [
            {"min": b["min_dte"], "max": b["max_dte"], "share": b["share"] / tot, "auto": False}
            for b in lc["dte_bands"]
        ]
    return [{"min": lc["min_dte"], "max": lc["min_dte"] + MONTH_SESSIONS - 1, "share": 1.0, "auto": True}]


def expected_vintages(cfg: Dict[str, Any], band: Dict[str, Any]) -> float:
    fixed = cfg["budget"]["expected_vintages"]
    if fixed:
        return float(fixed)
    lc = cfg["lifecycle"]
    # The nearest eligible expiry in a band sits within one monthly cycle of its floor.
    span = min(band["max"] - band["min"], MONTH_SESSIONS - 1)
    mean_dte = band["min"] + span / 2.0
    hold = max(mean_dte - lc["n_roll"], 1.0)
    return max(hold / lc["open_every_n_days"], 1.0)


def pick_expiry(mkt, d: int, cal, cfg: Dict[str, Any], band: Dict[str, Any]) -> Optional[Tuple[str, int]]:
    today = mkt.dates[d]
    exps = list(mkt.chains[d])
    if not exps:
        return None
    exp = cal.select_expiry(exps, today, band["min"])
    if exp is None:
        return None
    dte = cal.dte(today, exp)
    if cfg["compat"]["call_skew_mode"]:
        return exp, dte
    # The shared helper falls back to the last listing; HOM does not open below min DTE.
    if dte < band["min"] or dte <= cfg["lifecycle"]["n_roll"]:
        return None
    if not band["auto"] and dte > band["max"]:
        return None
    return exp, dte


def _target_error(cfg, mkt, rows, b, forward):
    c = cfg["construction"]
    if c["selection_mode"] == "delta":
        return np.abs(np.abs(mkt.delta[rows]) - b["delta"]), c["delta_tolerance"]
    return np.abs(mkt.K[rows] / forward - b["moneyness"]), c["moneyness_tolerance"]


def _target_strike(cfg, mkt, cand, b, ch) -> float:
    if cfg["construction"]["selection_mode"] == "moneyness":
        return float(b["moneyness"] * ch.forward)
    dl = np.abs(mkt.delta[cand])
    o = np.argsort(dl)
    return float(np.interp(b["delta"], dl[o], mkt.K[cand][o]))


def select_legs(mkt, ch, cfg, tradable: np.ndarray, log: List[Dict[str, Any]], date: str) -> List[Tuple[int, str, float]]:
    """Return (row, bucket, share) for each selected contract."""
    c = cfg["construction"]
    all_rows = np.arange(ch.lo, ch.hi)
    K = mkt.K[all_rows]
    C = mkt.is_call[all_rows]
    F = ch.forward
    chosen: Dict[int, Tuple[str, float]] = {}
    mode = c["selection_mode"]

    for name in BUCKETS:
        b = c["buckets"][name]
        if not b["enabled"] or b["share"] <= 0:
            continue
        side = BUCKET_SIDE[name]
        if side == "put":
            groups = [all_rows[(~C) & (K < F)]]
        elif side == "call":
            groups = [all_rows[C & (K > F)]]
        else:
            cp = c["atm_cp"]
            if cp == "both":
                groups = [all_rows[C], all_rows[~C]]
            elif cp == "otm":
                groups = [all_rows[np.where(C, K >= F, K < F)]]
            else:
                groups = [all_rows[C if cp == "C" else ~C]]
        per_group = b["share"] / len(groups)
        for cand in groups:
            entry = {
                "date": date, "expiry": ch.expiry, "bucket": name,
                "target": b["delta"] if mode == "delta" else b["moneyness"],
                "selection_mode": mode,
            }
            if cand.size == 0:
                log.append({**entry, "status": "skipped", "reason": "no_listed_contract"})
                continue
            err, tol = _target_error(cfg, mkt, cand, b, F)
            order = np.argsort(err, kind="stable")
            cand, err = cand[order], err[order]
            n_want = b["n_contracts"]
            target_k = _target_strike(cfg, mkt, cand, b, ch)
            ideal = cand[:n_want]
            ideal_ok = (err[:n_want] <= tol) & tradable[ideal]
            picked: List[Tuple[int, float]] = []
            if ideal_ok.size == n_want and ideal_ok.all():
                picked = [(int(r), float(e)) for r, e in zip(ideal, err[:n_want])]
                status = "matched"
            elif c["missing_strike_mode"] == "skip":
                reason = _skip_reason(mkt, ideal, err[:n_want], tol, tradable, n_want)
                log.append({**entry, "status": "skipped", "reason": reason, "target_strike": target_k,
                            "nearest_strike": float(mkt.K[cand[0]]),
                            "nearest_delta": float(mkt.delta[cand[0]])})
                continue
            else:
                ok = np.flatnonzero((err <= tol) & tradable[cand])[:n_want]
                picked = [(int(cand[i]), float(err[i])) for i in ok]
                status = "substituted"
                if not picked:
                    log.append({**entry, "status": "skipped", "reason": "none_within_tolerance",
                                "target_strike": target_k, "nearest_strike": float(mkt.K[cand[0]]),
                                "nearest_delta": float(mkt.delta[cand[0]])})
                    continue
            each = per_group / len(picked)
            for j, (r, e) in enumerate(picked):
                ideal_r = int(ideal[min(j, ideal.size - 1)])
                st = status
                if status == "substituted" and r == ideal_r and tradable[ideal_r] and e <= tol:
                    st = "matched"
                actual = abs(float(mkt.delta[r])) if mode == "delta" else float(mkt.K[r] / F)
                log.append({
                    **entry, "status": st,
                    "reason": "ok" if st == "matched" else "nearest_tradable_within_tolerance",
                    "target_strike": target_k, "actual_strike": float(mkt.K[r]),
                    "actual": actual, "actual_delta": float(mkt.delta[r]),
                    "error": e, "contract": str(mkt.codes[mkt.cid[r]]),
                    "merged": r in chosen,
                })
                if r in chosen:
                    prev_b, prev_s = chosen[r]
                    chosen[r] = (prev_b if prev_s >= each else name, prev_s + each)
                else:
                    chosen[r] = (name, each)
    return [(r, bn, s) for r, (bn, s) in chosen.items()]


def _skip_reason(mkt, ideal, err, tol, tradable, n_want) -> str:
    if ideal.size < n_want:
        return "insufficient_strikes"
    if np.any(err > tol):
        return "outside_tolerance"
    bad = ideal[~tradable[ideal]]
    if bad.size and (mkt.quality[bad] & Q_NO_QUOTE).any():
        return "missing_quote"
    return "not_tradable"


def side_shares(cfg) -> Dict[str, float]:
    """Configured relative budget of the put wing, call wing and ATM."""
    c = cfg["construction"]
    out = {"put": 0.0, "call": 0.0, "atm": 0.0}
    for name in BUCKETS:
        b = c["buckets"][name]
        if b["enabled"] and b["share"] > 0:
            out[BUCKET_SIDE[name]] += b["share"]
    for s in out:
        out[s] *= c[f"{s}_weight"]
    tot = sum(out.values()) or 1.0
    return {s: v / tot for s, v in out.items()}


def aggregate_kernel(mkt, ch, cfg, spec, rows: np.ndarray, sides: Sequence[str]) -> np.ndarray:
    """Pool the theoretical strip onto the nearest selected strike of each side.

    Returns the unit-moment lots represented by each selected row (long orientation).
    """
    s = moments.strip(mkt, ch, strip_screen(cfg))
    Q = np.zeros(len(rows))
    q = s[f"q{spec.order}"]
    srows = s["rows"]
    if srows.size == 0:
        return Q
    is_c = mkt.is_call[srows]
    sides_arr = np.array(sides)
    for side, mask in (("put", ~is_c), ("call", is_c)):
        legs = np.flatnonzero(sides_arr == side)
        if legs.size == 0 or not mask.any():
            continue
        lk = mkt.K[rows[legs]]
        sk = s["K"][mask]
        owner = np.argmin(np.abs(sk[:, None] - lk[None, :]), axis=1)
        np.add.at(Q, legs, np.bincount(owner, weights=q[mask], minlength=legs.size))
    return Q


def moment_exposure(mkt, ch, cfg, spec, rows, sides, lots) -> Tuple[float, float]:
    """Least-squares projection of held lots onto the pooled theoretical strip.

    The result is CNY per unit of the standardised moment. Coverage is the share
    of the full strip's absolute weight represented by the selected sides.
    """
    s = moments.strip(mkt, ch, strip_screen(cfg))
    q = s[f"q{spec.order}"]
    tot = float(np.abs(q).sum())
    if tot <= 0:
        return 0.0, 0.0
    Q = aggregate_kernel(mkt, ch, cfg, spec, rows, sides)
    covered = float(np.abs(Q).sum())
    den = float((Q * Q).sum())
    if den <= 0:
        return 0.0, 0.0
    expo = float((np.asarray(lots) * Q).sum() / den)
    # Wing legs only: a missing side leaves its part unrepresented.
    return expo * (covered / tot), covered / tot


def _stress_per_lot(mkt, rows, sides) -> np.ndarray:
    F, K, d, iv, r, C = mkt.F[rows], mkt.K[rows], mkt.days[rows], mkt.iv[rows], mkt.r[rows], mkt.is_call[rows]
    p0 = pricing.price(F, K, d, iv, r, C)
    dn = np.abs(pricing.price(F * 0.90, K, d, iv + 0.10, r, C) - p0)
    up = np.abs(pricing.price(F * 1.10, K, d, iv + 0.05, r, C) - p0)
    sa = np.array(sides)
    risk = np.where(sa == "put", dn, np.where(sa == "call", up, np.maximum(dn, up)))
    return np.maximum(risk, 0.2) * mkt.row_mult[rows]


def raw_weights(mkt, ch, cfg, spec, rows: np.ndarray, sides: List[str], shares: np.ndarray) -> np.ndarray:
    """Signed relative lots before sizing."""
    c = cfg["construction"]
    method = c["weight_method"]
    sa = np.array(sides)
    mult = mkt.row_mult[rows]
    F = mkt.F[rows]
    v = np.maximum(mkt.vega[rows] / 100.0 * mult, 1e-9)
    N = mult * F
    adl = np.maximum(np.abs(mkt.delta[rows]), 0.02)

    # Normalise each side's selected shares back to its configured side budget.
    ss = side_shares(cfg)
    a = np.zeros(len(rows))
    for side in ("put", "call", "atm"):
        m = sa == side
        if m.any():
            if c["no_missing_reallocation"]:
                cfg_tot = sum(b["share"] for n, b in c["buckets"].items()
                              if BUCKET_SIDE[n] == side and b["enabled"] and b["share"] > 0)
                a[m] = shares[m] / cfg_tot * ss[side]
            else:
                a[m] = shares[m] / shares[m].sum() * ss[side]

    if method == "theoretical_moment":
        Q = aggregate_kernel(mkt, ch, cfg, spec, rows, sides)
        wing_w = np.where(sa == "put", c["put_weight"], c["call_weight"])
        mag = np.abs(Q) * wing_w
        wing = sa != "atm"
        gross_v = float((mag[wing] * v[wing]).sum())
        am = sa == "atm"
        if am.any():
            wing_share = ss["put"] + ss["call"]
            atm_v = gross_v * ss["atm"] / max(wing_share, 1e-9)
            mag[am] = atm_v * shares[am] / shares[am].sum() / v[am]
    elif method == "vega_normalized":
        mag = a / v
    elif method == "dollar_notional":
        mag = a / N
    elif method == "delta_moneyness":
        if c["selection_mode"] == "delta":
            mag = a / (adl * N)
        else:
            sd = max(ch.atm_iv if np.isfinite(ch.atm_iv) else 0.2, 1e-3) * math.sqrt(max(ch.days, 1) / 252.0)
            z = np.maximum(np.abs(np.log(mkt.K[rows] / F)) / sd, 0.25)
            mag = a / (z * N)
    elif method == "liquidity_adjusted":
        L = np.ones(len(rows))
        if mkt.has_liquidity:
            avg = mkt.avg_volume(cfg["filters"]["liquidity_window"])[rows]
            liq = np.sqrt((np.maximum(avg, 0) + 1.0) * (np.maximum(np.nan_to_num(mkt.oi[rows]), 0) + 1.0))
            for side in ("put", "call", "atm"):
                m = sa == side
                if m.any():
                    geo = np.exp(np.log(liq[m]).mean())
                    L[m] = np.clip((liq[m] / geo) ** c["liquidity_power"], 0.25, 4.0)
                    w = a[m] * L[m]
                    a[m] = w / w.sum() * a[m].sum()
        mag = a / v
    elif method == "tail_delta":
        mag = a * adl ** (-c["tail_power"]) / N
        # Keep put and call tails on their own budgets in vega terms.
        for side in ("put", "call", "atm"):
            m = sa == side
            if m.any() and a[m].sum() > 0:
                mag[m] *= a[m].sum() / float((mag[m] * v[m]).sum())
    elif method == "tail_risk_budget":
        mag = a / _stress_per_lot(mkt, rows, sides)
    else:
        raise ValueError(method)
    signs = np.array([side_sign(spec, cfg, s) for s in sides])
    return signs * mag


def scale_to_budget(mkt, ch, cfg, spec, rows, sides, raw, budget_frac: float, nav_base: float,
                    buckets: Optional[Sequence[str]] = None) -> np.ndarray:
    """Scale raw weights onto one vintage's share of the portfolio budget."""
    c = cfg["construction"]
    mode = c["sizing_mode"]
    b = cfg["budget"]
    mult = mkt.row_mult[rows]
    if mode == "gross_vega":
        v = mkt.vega[rows] / 100.0 * mult
        g = float((np.abs(raw) * v).sum())
        target = b["vega_budget_frac"] * nav_base * budget_frac
        return raw * (target / g) if g > 0 else raw * 0
    if mode == "bucket_risk":
        # Each of the five buckets independently receives its configured share of
        # the stress-risk budget; a missing bucket's share stays unused.
        rb = _stress_per_lot(mkt, rows, sides)
        target = b["bucket_risk_budget_frac"] * nav_base * budget_frac
        names = np.array(list(buckets) if buckets is not None else list(sides))
        share = {n: (c["buckets"][n]["share"] * c[f"{BUCKET_SIDE[n]}_weight"] if c["buckets"][n]["enabled"] else 0.0)
                 for n in BUCKETS}
        tot = sum(share.values()) or 1.0
        out = np.zeros_like(raw)
        for n in BUCKETS:
            m = names == n
            if m.any():
                g = float((np.abs(raw[m]) * rb[m]).sum())
                if g > 0:
                    out[m] = raw[m] * target * share[n] / tot / g
        return out
    if mode == "dollar_notional":
        g = float((np.abs(raw) * mult * mkt.F[rows]).sum())
        target = b["notional_budget_frac"] * nav_base * budget_frac
        return raw * (target / g) if g > 0 else raw * 0
    if mode == "moment":
        expo, _ = moment_exposure(mkt, ch, cfg, spec, rows, sides, raw)
        target = b["moment_budget_frac"] * nav_base * budget_frac
        return raw * (target / abs(expo)) if abs(expo) > 0 else raw * 0
    raise ValueError(mode)


def classify_bucket(mkt, rows: np.ndarray) -> List[str]:
    adl = np.abs(mkt.delta[rows])
    out = []
    for c, d in zip(mkt.is_call[rows].tolist(), adl.tolist()):
        if d >= 0.40:
            out.append("atm")
        elif c:
            out.append("otm_call" if d >= 0.20 else "deep_otm_call")
        else:
            out.append("otm_put" if d >= 0.20 else "deep_otm_put")
    return out


def theoretical_proposal(mkt, ch, cfg, spec, budget_frac: float, nav_base: float) -> Optional[Proposal]:
    s = moments.strip(mkt, ch, strip_screen(cfg))
    rows = s["rows"]
    if rows.size < 4 or s["total_var"] <= 0:
        return None
    q = s[f"q{spec.order}"]
    keep = np.abs(q) > 0
    rows, q = rows[keep], q[keep]
    if rows.size < 2:
        return None
    direction = 1.0 if cfg["direction"] == "long" else -1.0
    raw = direction * q
    sides = ["call" if c else "put" for c in mkt.is_call[rows].tolist()]
    if cfg["construction"]["sizing_mode"] == "bucket_risk":
        tmp = {**cfg, "construction": {**cfg["construction"], "sizing_mode": "gross_vega"}}
    else:
        tmp = cfg
    lots = scale_to_budget(mkt, ch, tmp, spec, rows, sides, raw, budget_frac, nav_base)
    if not np.any(lots):
        return None
    expo, _ = moment_exposure(mkt, ch, cfg, spec, rows, sides, lots)
    return Proposal(ch.expiry, rows, lots, classify_bucket(mkt, rows), raw,
                    moment_exposure=expo, coverage=1.0)


def actual_proposal(mkt, ch, cfg, spec, tradable, budget_frac: float, nav_base: float,
                    log: List[Dict[str, Any]], date: str) -> Optional[Proposal]:
    c = cfg["construction"]
    legs = select_legs(mkt, ch, cfg, tradable, log, date)
    if not legs:
        return None
    if len(legs) > c["max_legs"]:
        ranked = sorted(legs, key=lambda t: -t[2])
        for r, bn, _ in ranked[c["max_legs"]:]:
            log.append({"date": date, "expiry": ch.expiry, "bucket": bn, "status": "capped",
                        "reason": "max_legs", "actual_strike": float(mkt.K[r]),
                        "contract": str(mkt.codes[mkt.cid[r]])})
        legs = ranked[: c["max_legs"]]
    legs.sort(key=lambda t: (mkt.K[t[0]], mkt.is_call[t[0]]))
    rows = np.array([t[0] for t in legs], dtype=np.int64)
    buckets = [t[1] for t in legs]
    sides = [BUCKET_SIDE[b] for b in buckets]
    shares = np.array([t[2] for t in legs])
    if c["require_both_sides"]:
        ss = side_shares(cfg)
        for s in ("put", "call"):
            if ss[s] > 0 and s not in sides:
                log.append({"date": date, "expiry": ch.expiry, "bucket": s, "status": "vintage_skipped",
                            "reason": f"missing_{s}_side"})
                return None
    raw = raw_weights(mkt, ch, cfg, spec, rows, sides, shares)
    lots = scale_to_budget(mkt, ch, cfg, spec, rows, sides, raw, budget_frac, nav_base, buckets)
    keep = np.isfinite(lots) & (np.abs(lots) > 1e-12)
    if not keep.any():
        return None
    rows, lots, raw = rows[keep], lots[keep], raw[keep]
    buckets = [b for b, k in zip(buckets, keep) if k]
    sides = [s for s, k in zip(sides, keep) if k]
    expo, cov = moment_exposure(mkt, ch, cfg, spec, rows, sides, lots)
    return Proposal(ch.expiry, rows, lots, buckets, raw, moment_exposure=expo, coverage=cov)


def round_lots(lots: np.ndarray, cfg) -> np.ndarray:
    c = cfg["construction"]
    if not c["round_lots"]:
        return lots
    out = np.sign(lots) * np.floor(np.abs(lots) + 0.5)
    if c["min_lots"] > 0:
        small = (np.abs(out) < c["min_lots"]) & (np.abs(lots) > 0)
        out = np.where(small, np.sign(lots) * float(c["min_lots"]), out)
    return out


def leg_sides(buckets: Sequence[str]) -> List[str]:
    return [BUCKET_SIDE.get(b, "atm") for b in buckets]
