"""Option TC (vol bump + fix_tc) and dual-calendar Black-76 IV (VST-165).

Pricing convention
------------------
Black-76 on forward ``F`` with split year bases:

- ``T_vol = calendar_days / 252`` — used in ``d1`` / ``d2`` / vega
- ``T_disc = calendar_days / 365`` — used in ``e^{-r T}`` discounting

IV solver
---------
Newton-style updates from ``iv0=0.3``, max 1000 iters, stop at ``|diff|<1e-4``
or ``|Δσ|<1e-4``. Step: ``σ ← σ + clip(diff / max(vega, 0.2), ±0.2)``.

If discounted intrinsic exceeds ``level`` (call: ``(F-K)_+ e^{-rT}``), return
the last non-null prior IV instead of inverting.

Transaction cost (per option, quote points)
-------------------------------------------
``vol_bump = max(0.5%, IV * 3%)``

- buy:  ``B76(IV+bump) - level + fix_tc``
- sell: ``level - B76(IV-bump) + fix_tc``

``fix_tc`` default ``0.15`` points; CNY = points × |n| × multiplier.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union

import pandas as pd

DateLike = Union[str, date, datetime, pd.Timestamp]

# Spec example uses 0.15 pts; engine / API default is 0 (VST-167) until desk re-enables TC.
SPEC_FIX_TC = 0.15
DEFAULT_FIX_TC = 0.0
DEFAULT_IV0 = 0.3
DEFAULT_VEGA_FLOOR = 0.2
DEFAULT_STEP_CAP = 0.2
DEFAULT_IV_TOL = 1e-4
DEFAULT_MAX_ITERS = 1000
MIN_VOL_BUMP = 0.005  # 0.5%
VOL_BUMP_FRAC = 0.03  # IV * 3%


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _as_date(x: DateLike) -> date:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date) and not isinstance(x, datetime):
        return x
    ts = pd.Timestamp(x)
    return ts.date()


def calendar_days(trade_date: DateLike, expiry: DateLike) -> int:
    """Inclusive-exclusive calendar day count (expiry - trade_date).days."""
    return max(int((_as_date(expiry) - _as_date(trade_date)).days), 0)


def year_fractions(days: int) -> Tuple[float, float]:
    """Return ``(T_vol_252, T_disc_365)`` from calendar day count."""
    d = max(int(days), 0)
    t_vol = d / 252.0
    t_disc = d / 365.0
    return t_vol, t_disc


def year_fractions_from_dates(trade_date: DateLike, expiry: DateLike) -> Tuple[float, float]:
    return year_fractions(calendar_days(trade_date, expiry))


def black76_price_dual(
    F: float,
    K: float,
    days: int,
    sigma: float,
    r: float,
    cp: str,
) -> float:
    """Discounted Black-76 price in option points (dual calendar)."""
    F = float(F)
    K = float(K)
    sigma = float(sigma)
    r = float(r or 0.0)
    cp_u = (cp or "C").upper()[:1]
    t_vol, t_disc = year_fractions(days)
    df = math.exp(-r * max(t_disc, 0.0))

    if days <= 0 or sigma <= 0 or F <= 0 or K <= 0:
        intrinsic = max(F - K, 0.0) if cp_u == "C" else max(K - F, 0.0)
        return df * intrinsic

    vol_sqrt = sigma * math.sqrt(t_vol)
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * t_vol) / vol_sqrt
    d2 = d1 - vol_sqrt
    if cp_u == "C":
        undisc = F * _norm_cdf(d1) - K * _norm_cdf(d2)
    else:
        undisc = K * _norm_cdf(-d2) - F * _norm_cdf(-d1)
    return df * undisc


def black76_vega_dual(
    F: float,
    K: float,
    days: int,
    sigma: float,
    r: float,
    cp: str = "C",
) -> float:
    """∂V/∂σ in option points per 1.0 absolute vol (dual calendar)."""
    del cp  # vega same for C/P under Black-76
    F = float(F)
    K = float(K)
    sigma = max(float(sigma), 1e-12)
    r = float(r or 0.0)
    t_vol, t_disc = year_fractions(days)
    if days <= 0 or F <= 0 or K <= 0 or t_vol <= 0:
        return 0.0
    vol_sqrt = sigma * math.sqrt(t_vol)
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * t_vol) / vol_sqrt
    df = math.exp(-r * t_disc)
    return df * F * _norm_pdf(d1) * math.sqrt(t_vol)


def discounted_intrinsic(F: float, K: float, days: int, r: float, cp: str) -> float:
    t_vol, t_disc = year_fractions(days)
    del t_vol
    df = math.exp(-float(r or 0.0) * max(t_disc, 0.0))
    cp_u = (cp or "C").upper()[:1]
    raw = max(float(F) - float(K), 0.0) if cp_u == "C" else max(float(K) - float(F), 0.0)
    return df * raw


def option_level(
    close: Optional[float],
    settle_twap: Optional[float] = None,
    *,
    mode: str = "close",
) -> Optional[float]:
    """Mark used as ``level``. Settle/TWAP reserved; default is close."""
    mode_u = (mode or "close").strip().lower()
    if mode_u in ("settle_twap", "twap", "settle"):
        px = settle_twap if settle_twap is not None else close
    else:
        px = close
    if px is None:
        return None
    v = float(px)
    if not math.isfinite(v) or v <= 0:
        return None
    return v


def vol_bump(iv: float) -> float:
    """``max(0.5%, IV * 3%)`` in absolute vol units."""
    x = float(iv)
    if not math.isfinite(x) or x < 0:
        x = 0.0
    return max(MIN_VOL_BUMP, x * VOL_BUMP_FRAC)


@dataclass(frozen=True)
class IvSolveResult:
    iv: Optional[float]
    iters: int
    converged: bool
    used_prior: bool
    reason: str


def invert_iv_newton(
    level: float,
    F: float,
    K: float,
    days: int,
    r: float,
    cp: str,
    *,
    prior_iv: Optional[float] = None,
    iv0: float = DEFAULT_IV0,
    max_iters: int = DEFAULT_MAX_ITERS,
    tol: float = DEFAULT_IV_TOL,
    vega_floor: float = DEFAULT_VEGA_FLOOR,
    step_cap: float = DEFAULT_STEP_CAP,
) -> IvSolveResult:
    """Invert market ``level`` to IV; fall back to ``prior_iv`` below intrinsic."""
    if level is None or not math.isfinite(float(level)) or float(level) <= 0:
        return IvSolveResult(None, 0, False, False, "bad_level")
    if F is None or not math.isfinite(float(F)) or float(F) <= 0:
        return IvSolveResult(None, 0, False, False, "bad_forward")
    if K is None or not math.isfinite(float(K)) or float(K) <= 0:
        return IvSolveResult(None, 0, False, False, "bad_strike")
    if int(days) <= 0:
        return IvSolveResult(None, 0, False, False, "bad_days")

    level_f = float(level)
    disc_intr = discounted_intrinsic(F, K, days, r, cp)
    # Spec A: if discounted intrinsic > level → use last non-null strategy IV.
    if disc_intr > level_f:
        if prior_iv is not None and math.isfinite(float(prior_iv)) and float(prior_iv) > 0:
            return IvSolveResult(float(prior_iv), 0, True, True, "below_intrinsic_prior")
        return IvSolveResult(None, 0, False, False, "below_intrinsic_no_prior")

    iv = float(iv0) if math.isfinite(float(iv0)) and float(iv0) > 0 else DEFAULT_IV0
    for i in range(1, int(max_iters) + 1):
        model = black76_price_dual(F, K, days, iv, r, cp)
        diff = level_f - model
        if abs(diff) < tol:
            return IvSolveResult(float(iv), i, True, False, "converged_price")
        vega = black76_vega_dual(F, K, days, iv, r, cp)
        step = diff / max(float(vega), float(vega_floor))
        if step > step_cap:
            step = step_cap
        elif step < -step_cap:
            step = -step_cap
        iv_new = iv + step
        if iv_new < 1e-6:
            iv_new = 1e-6
        if abs(iv_new - iv) < tol:
            return IvSolveResult(float(iv_new), i, True, False, "converged_iv")
        iv = iv_new
    return IvSolveResult(float(iv), int(max_iters), False, False, "max_iters")


def option_tc_points(
    *,
    side: str,
    level: float,
    iv: float,
    F: float,
    K: float,
    days: int,
    r: float,
    cp: str,
    fix_tc: float = DEFAULT_FIX_TC,
) -> float:
    """Per-contract option TC in quote points (always ≥ 0 when inputs valid)."""
    side_u = (side or "buy").strip().lower()
    bump = vol_bump(iv)
    if side_u in ("sell", "s", "short", "ask_hit", "close_long"):
        model = black76_price_dual(F, K, days, max(float(iv) - bump, 1e-8), r, cp)
        raw = float(level) - model + float(fix_tc)
    else:
        model = black76_price_dual(F, K, days, float(iv) + bump, r, cp)
        raw = model - float(level) + float(fix_tc)
    if not math.isfinite(raw):
        return abs(float(fix_tc))
    return max(raw, 0.0)


def option_tc_breakdown(
    *,
    n_contracts: float,
    side: str,
    level: float,
    iv: float,
    F: float,
    K: float,
    days: int,
    r: float,
    cp: str,
    multiplier: float,
    fix_tc: float = DEFAULT_FIX_TC,
) -> Dict[str, float]:
    """Split option TC into vol-bump spread vs fix_tc (CNY, always ≥ 0).

    Buy:  spread = B76(IV+bump) − level
    Sell: spread = level − B76(IV−bump)
    ``vol_bump = max(0.5%, IV×3%)``.
    Total points = max(spread + fix_tc, 0); CNY = points × |n| × multiplier.
    """
    side_u = (side or "buy").strip().lower()
    bump = vol_bump(iv)
    n_abs = abs(float(n_contracts))
    m = float(multiplier)
    fix_pts = max(float(fix_tc), 0.0)
    if side_u in ("sell", "s", "short", "ask_hit", "close_long"):
        model = black76_price_dual(F, K, days, max(float(iv) - bump, 1e-8), r, cp)
        spread_pts = float(level) - model
    else:
        model = black76_price_dual(F, K, days, float(iv) + bump, r, cp)
        spread_pts = model - float(level)
    if not math.isfinite(spread_pts):
        spread_pts = 0.0
    total_pts = max(spread_pts + fix_pts, 0.0)
    # Allocate: fix charged in full when total>0; residual to vol-bump (may be 0).
    fix_cny = n_abs * fix_pts * m
    total_cny = n_abs * total_pts * m
    vol_cny = max(total_cny - fix_cny, 0.0)
    if total_cny + 1e-12 < fix_cny:
        # Floor wiped part of fix (pathological negative mid vs model).
        fix_cny = total_cny
        vol_cny = 0.0
    return {
        "vol_bump": float(bump),
        "spread_pts": float(spread_pts),
        "fix_pts": float(fix_pts),
        "total_pts": float(total_pts),
        "vol_bump_cny": float(vol_cny),
        "fix_tc_cny": float(fix_cny),
        "total_cny": float(total_cny),
    }


def option_tc_cny(
    *,
    n_contracts: float,
    side: str,
    level: float,
    iv: float,
    F: float,
    K: float,
    days: int,
    r: float,
    cp: str,
    multiplier: float,
    fix_tc: float = DEFAULT_FIX_TC,
) -> float:
    """Absolute CNY cost for ``|n|`` contracts."""
    return float(
        option_tc_breakdown(
            n_contracts=n_contracts,
            side=side,
            level=level,
            iv=iv,
            F=F,
            K=K,
            days=days,
            r=r,
            cp=cp,
            multiplier=multiplier,
            fix_tc=fix_tc,
        )["total_cny"]
    )


def ym_from_expiry(expiry: DateLike) -> str:
    d = _as_date(expiry)
    return f"{d.year % 100:02d}{d.month:02d}"


def implied_forward_pcp(
    slice_: pd.DataFrame,
    days: int,
    r: float,
    *,
    price_col: str = "mid_price",
) -> Optional[float]:
    """Put-call parity forward: ``F = K* + e^{r T_365}(C-P)`` at min |C-P| strike."""
    if slice_ is None or slice_.empty:
        return None
    df = slice_.copy()
    df["cp"] = df["cp"].astype(str).str.upper().str[:1]
    calls = df[df["cp"] == "C"]
    puts = df[df["cp"] == "P"]
    call_by_k = {float(k): g for k, g in calls.groupby("strike")}
    put_by_k = {float(k): g for k, g in puts.groupby("strike")}
    common = sorted(set(call_by_k) & set(put_by_k))
    if not common:
        return None
    best_k = None
    best_diff = float("inf")
    best_c = best_p = 0.0
    for k in common:
        c = float(call_by_k[k][price_col].iloc[0])
        p = float(put_by_k[k][price_col].iloc[0])
        if not (math.isfinite(c) and math.isfinite(p) and c > 0 and p > 0):
            continue
        diff = abs(c - p)
        if diff < best_diff:
            best_diff = diff
            best_k = float(k)
            best_c, best_p = c, p
    if best_k is None:
        return None
    _t_vol, t_disc = year_fractions(days)
    grow = math.exp(float(r or 0.0) * max(t_disc, 0.0))
    f = best_k + grow * (best_c - best_p)
    if not math.isfinite(f) or f <= 0:
        return None
    return float(f)


def resolve_forward(
    trade_date: DateLike,
    expiry: DateLike,
    *,
    fut_close_by_ym: Optional[Mapping[str, float]] = None,
    day_options: Optional[pd.DataFrame] = None,
    r: float = 0.0,
    price_col: str = "mid_price",
) -> Tuple[Optional[float], str]:
    """Resolve ``F`` for an option expiry on ``trade_date``.

    Order:
    1. Same-expiry / same-month futures close
    2. PCP on same-expiry options quoted that day
    3. PCP on nearest expiry **after** ``trade_date`` if (2) unavailable
    """
    ym = ym_from_expiry(expiry)
    if fut_close_by_ym:
        px = fut_close_by_ym.get(ym)
        if px is None:
            # nearest month by YYMM distance
            try:
                ymi = int(ym)
                cands = [(abs(int(k) - ymi), float(v)) for k, v in fut_close_by_ym.items() if str(k).isdigit()]
                if cands:
                    cands.sort(key=lambda x: x[0])
                    px = cands[0][1]
            except Exception:
                px = None
        if px is not None and math.isfinite(float(px)) and float(px) > 0:
            return float(px), "futures"

    if day_options is None or day_options.empty:
        return None, "missing"

    opts = day_options.copy()
    opts["expiry"] = opts["expiry"].astype(str).str[:10]
    target_exp = _as_date(expiry).isoformat()
    same = opts[opts["expiry"] == target_exp]
    days = calendar_days(trade_date, expiry)
    if not same.empty:
        f = implied_forward_pcp(same, days, r, price_col=price_col)
        if f is not None:
            return f, "pcp_same_expiry"

    # Nearest expiry strictly after trade_date
    td = _as_date(trade_date).isoformat()
    later = sorted({e for e in opts["expiry"].unique() if str(e)[:10] > td})
    for e in later:
        sub = opts[opts["expiry"] == e]
        d2 = calendar_days(trade_date, e)
        f = implied_forward_pcp(sub, d2, r, price_col=price_col)
        if f is not None:
            return f, f"pcp_next_expiry:{e}"
    return None, "missing"
