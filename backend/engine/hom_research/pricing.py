"""Vectorised dual-calendar Black-76 used throughout HOM Research.

T_vol = calendar_days / 252 drives d1, d2 and vega; T_disc = calendar_days / 365
drives discounting. This matches how option_iv.iv is inverted in the local DB.
"""
from __future__ import annotations

from typing import Dict

import numpy as np
from scipy.special import ndtr

_INV_SQRT_2PI = 0.3989422804014327


def _f(x) -> np.ndarray:
    return np.asarray(x, dtype=float)


def _npdf(x: np.ndarray) -> np.ndarray:
    return _INV_SQRT_2PI * np.exp(-0.5 * x * x)


def discount(r, days) -> np.ndarray:
    return np.exp(-_f(r) * np.maximum(_f(days), 0.0) / 365.0)


def intrinsic(F, K, is_call) -> np.ndarray:
    F, K = _f(F), _f(K)
    return np.maximum(np.where(is_call, F - K, K - F), 0.0)


def discounted_intrinsic(F, K, days, r, is_call) -> np.ndarray:
    return discount(r, days) * intrinsic(F, K, is_call)


def price(F, K, days, sigma, r, is_call) -> np.ndarray:
    F, K, days, sigma, r = np.broadcast_arrays(_f(F), _f(K), _f(days), _f(sigma), _f(r))
    is_call = np.broadcast_to(np.asarray(is_call, dtype=bool), F.shape)
    t = np.maximum(days, 0.0) / 252.0
    df = np.exp(-r * np.maximum(days, 0.0) / 365.0)
    vs = np.maximum(sigma, 0.0) * np.sqrt(t)
    safe = np.where(vs > 1e-12, vs, 1.0)
    d1 = np.log(F / K) / safe + 0.5 * safe
    d2 = d1 - safe
    call = F * ndtr(d1) - K * ndtr(d2)
    put = K * ndtr(-d2) - F * ndtr(-d1)
    out = np.where(is_call, call, put)
    if np.any(vs <= 1e-12):
        out = np.where(vs > 1e-12, out, intrinsic(F, K, is_call))
    return df * out


def greeks(F, K, days, sigma, r, is_call) -> Dict[str, np.ndarray]:
    """Price and Greeks.

    delta, gamma: undiscounted derivatives with respect to F.
    vega: option points per 1.0 of volatility.
    theta: option points gained over one calendar day.
    """
    F, K, days, sigma, r = np.broadcast_arrays(_f(F), _f(K), _f(days), _f(sigma), _f(r))
    is_call = np.broadcast_to(np.asarray(is_call, dtype=bool), F.shape)
    t = np.maximum(days, 0.0) / 252.0
    st = np.sqrt(t)
    df = np.exp(-r * np.maximum(days, 0.0) / 365.0)
    vs = np.maximum(sigma, 0.0) * st
    live = vs > 1e-12
    safe = np.where(live, vs, 1.0)
    d1 = np.log(F / K) / safe + 0.5 * safe
    d2 = d1 - safe
    n1, n2 = ndtr(d1), ndtr(d2)
    pdf = _npdf(d1)
    undisc = np.where(is_call, F * n1 - K * n2, K * (1.0 - n2) - F * (1.0 - n1))
    px = df * undisc
    delta = np.where(is_call, n1, n1 - 1.0)
    gamma = pdf / (F * safe)
    vega = df * F * pdf * st
    if not live.all():
        intr = intrinsic(F, K, is_call)
        step = np.where(is_call, (F > K).astype(float), -(K > F).astype(float))
        px = np.where(live, px, df * intr)
        delta = np.where(live, delta, step)
        gamma = np.where(live, gamma, 0.0)
        vega = np.where(live, vega, 0.0)
    theta = price(F, K, np.maximum(days - 1.0, 0.0), sigma, r, is_call) - px
    return {"price": px, "delta": delta, "gamma": gamma, "vega": vega, "theta": theta}


def forward_delta(F, K, days, sigma, is_call) -> np.ndarray:
    F, K, days, sigma = np.broadcast_arrays(_f(F), _f(K), _f(days), _f(sigma))
    vs = np.maximum(sigma, 0.0) * np.sqrt(np.maximum(days, 0.0) / 252.0)
    safe = np.where(vs > 1e-12, vs, 1.0)
    n1 = ndtr(np.log(F / K) / safe + 0.5 * safe)
    d = np.where(is_call, n1, n1 - 1.0)
    step = np.where(is_call, (F > K).astype(float), -(K > F).astype(float))
    return np.where(vs > 1e-12, d, step)


def implied_vol(target, F, K, days, r, is_call, lo: float = 1e-3, hi: float = 5.0, iters: int = 60) -> np.ndarray:
    """Bisection inversion. Returns NaN when the quote is outside the bracket."""
    target, F, K, days, r = np.broadcast_arrays(_f(target), _f(F), _f(K), _f(days), _f(r))
    is_call = np.broadcast_to(np.asarray(is_call, dtype=bool), target.shape)
    a = np.full(target.shape, lo)
    b = np.full(target.shape, hi)
    ok = (days > 0) & (target > price(F, K, days, a, r, is_call)) & (target < price(F, K, days, b, r, is_call))
    for _ in range(iters):
        m = 0.5 * (a + b)
        up = price(F, K, days, m, r, is_call) < target
        a = np.where(up, m, a)
        b = np.where(up, b, m)
    return np.where(ok, 0.5 * (a + b), np.nan)


def vol_bump(iv, minimum: float = 0.005, frac: float = 0.03) -> np.ndarray:
    return np.maximum(minimum, np.nan_to_num(_f(iv)) * frac)


def bump_half_spread(F, K, days, sigma, r, is_call, bump) -> Dict[str, np.ndarray]:
    """Half spreads in points measured from the model mid, so a stale mark
    does not inflate the cost."""
    mid = price(F, K, days, sigma, r, is_call)
    up = price(F, K, days, _f(sigma) + _f(bump), r, is_call) - mid
    down = mid - price(F, K, days, np.maximum(_f(sigma) - _f(bump), 1e-4), r, is_call)
    return {"up": np.maximum(up, 0.0), "down": np.maximum(down, 0.0)}
