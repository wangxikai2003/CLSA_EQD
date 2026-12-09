"""Barrier-structure theoretical delta + zero-NPV coupon solver."""
from __future__ import annotations

import math
from typing import Dict, Optional, Tuple

import numpy as np

from engine.black76 import _norm_cdf


def bs_call_delta(S: float, K: float, T: float, r: float, q: float, sigma: float) -> float:
    """Black-Scholes spot delta for a European call (continuous dividend q)."""
    T = max(float(T), 1e-8)
    sigma = max(float(sigma), 1e-8)
    S = max(float(S), 1e-12)
    K = max(float(K), 1e-12)
    vol_sqrt = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / vol_sqrt
    return math.exp(-q * T) * _norm_cdf(d1)


def bs_put_delta(S: float, K: float, T: float, r: float, q: float, sigma: float) -> float:
    T = max(float(T), 1e-8)
    sigma = max(float(sigma), 1e-8)
    S = max(float(S), 1e-12)
    K = max(float(K), 1e-12)
    vol_sqrt = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / vol_sqrt
    return math.exp(-q * T) * (_norm_cdf(d1) - 1.0)


def citic_tranche_weight(
    S: float,
    S0: float,
    tau: float,
    sigma: float,
    r: float,
    q: float,
    upper_cap: float = 1.03,
    lower_floor: float = 0.70,
) -> float:
    """Theoretical equity hedge weight for one CITIC tranche.

    Approximates a long call-spread / capped participation between
    lower_floor * S0 and upper_cap * S0, mapped to a [0, ~2] weight via
    call(K_lo) - call(K_hi) delta, floored at 0.
    """
    if tau <= 0 or S0 <= 0 or S <= 0:
        return 0.0
    ratio = S / S0
    # Already knocked out / above cap → flat
    if ratio >= upper_cap:
        return 0.0
    K_lo = lower_floor * S0
    K_hi = upper_cap * S0
    d_lo = bs_call_delta(S, K_lo, tau, r, q, sigma)
    d_hi = bs_call_delta(S, K_hi, tau, r, q, sigma)
    w = max(0.0, d_lo - d_hi)
    # Scale so ATM mid-life weight sits near 1.0 under typical params
    scale = 1.0 / max(1e-6, bs_call_delta(S0, K_lo, max(tau, 0.5), r, q, sigma) - bs_call_delta(S0, K_hi, max(tau, 0.5), r, q, sigma))
    return float(np.clip(w * scale, 0.0, 3.0))


def apply_position_filters(
    w_target: float,
    w_prev: float,
    *,
    lock_threshold: float,
    daily_cap: float,
    max_weight: float,
) -> Tuple[float, str]:
    """Dead-zone lock → daily rebalance cap → max weight. Returns (w_exec, action)."""
    if abs(w_target - w_prev) < lock_threshold:
        w = w_prev
        action = "lock"
    else:
        delta = w_target - w_prev
        delta = float(np.clip(delta, -daily_cap, daily_cap))
        w = w_prev + delta
        action = "increase" if delta > 1e-12 else ("decrease" if delta < -1e-12 else "hold")
    w = float(np.clip(w, 0.0, max_weight))
    return w, action


def _phoenix_payoff_pv(
    paths: np.ndarray,
    *,
    r: float,
    coupon_pa: float,
    ko: float,
    cpn_barrier: float,
    ki: float,
    lockup_steps: int,
    dt: float,
) -> float:
    """Mean discounted payoff of a Phoenix-style autocallable on relative paths.

    paths: (n_paths, n_steps+1) of S_t / S_0
    """
    n_paths, n_cols = paths.shape
    n_steps = n_cols - 1
    pv = np.zeros(n_paths)
    alive = np.ones(n_paths, dtype=bool)
    monthly_cpn = coupon_pa * dt

    for t in range(1, n_steps + 1):
        disc = math.exp(-r * t * dt)
        st = paths[:, t]
        # KO only after lockup
        if t > lockup_steps:
            hit_ko = alive & (st >= ko)
            pv[hit_ko] += (1.0 + monthly_cpn) * disc
            # accrued coupons already paid along the way for phoenix; KO pays notional+current
            alive[hit_ko] = False
        # Phoenix coupon if above coupon barrier
        pay_cpn = alive & (st >= cpn_barrier)
        pv[pay_cpn] += monthly_cpn * disc

    # Maturity for survivors
    if n_steps > 0:
        disc = math.exp(-r * n_steps * dt)
        final = paths[:, -1]
        surv = alive
        safe = surv & (final >= ki)
        lost = surv & (final < ki)
        pv[safe] += 1.0 * disc
        pv[lost] += final[lost] * disc
    return float(np.mean(pv))


def simulate_gbm_paths(
    n_paths: int,
    n_steps: int,
    *,
    mu: float,
    sigma: float,
    dt: float,
    seed: int = 42,
) -> np.ndarray:
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    z = rng.standard_normal((n_paths, n_steps))
    log_ret = (mu - 0.5 * sigma * sigma) * dt + sigma * math.sqrt(dt) * z
    log_paths = np.cumsum(log_ret, axis=1)
    paths = np.exp(log_paths)
    return np.concatenate([np.ones((n_paths, 1)), paths], axis=1)


def solve_zero_npv_coupon(
    *,
    r: float,
    sigma: float,
    q: float,
    deduction: float,
    tenor_years: float = 5.0,
    lockup_years: float = 1.0,
    ko: float = 1.0,
    cpn_barrier: float = 0.60,
    ki: float = 0.60,
    obs_freq: str = "monthly",
    n_paths: int = 800,
    seed: int = 42,
) -> float:
    """Binary-search annualized coupon C such that mean PV ≈ 1 (zero NPV)."""
    steps_per_year = 12 if obs_freq != "annual" else 1
    n_steps = int(round(tenor_years * steps_per_year))
    lockup_steps = int(round(lockup_years * steps_per_year))
    dt = 1.0 / steps_per_year
    # Underlying is vol-advantage index with daily deduction ≈ drag on drift
    mu = r - q - deduction
    paths = simulate_gbm_paths(n_paths, n_steps, mu=mu, sigma=sigma, dt=dt, seed=seed)

    def pv_at(c: float) -> float:
        return _phoenix_payoff_pv(
            paths,
            r=r,
            coupon_pa=c,
            ko=ko,
            cpn_barrier=cpn_barrier,
            ki=ki,
            lockup_steps=lockup_steps,
            dt=dt,
        )

    lo, hi = 0.0, 0.60
    pv_lo, pv_hi = pv_at(lo), pv_at(hi)
    # Guarantee bracket
    for _ in range(8):
        if pv_hi >= 1.0:
            break
        hi *= 1.5
        pv_hi = pv_at(hi)
    if pv_hi < 1.0:
        return float(hi)
    if pv_lo > 1.0:
        return 0.0
    for _ in range(28):
        mid = 0.5 * (lo + hi)
        pv = pv_at(mid)
        if pv < 1.0:
            lo = mid
        else:
            hi = mid
    return float(0.5 * (lo + hi))


def variance_swap_fair_vol_from_strip(
    strikes: np.ndarray,
    call_mids: np.ndarray,
    put_mids: np.ndarray,
    forward: float,
    ttm: float,
) -> Optional[float]:
    """Discrete variance-swap fair vol from a call/put strip (MerQube appendix)."""
    if ttm <= 1e-8 or forward <= 0 or len(strikes) < 3:
        return None
    order = np.argsort(strikes)
    K = strikes[order].astype(float)
    C = call_mids[order].astype(float)
    P = put_mids[order].astype(float)
    # Use OTM: puts below F, calls above F
    prices = np.where(K < forward, P, C)
    # Trapezoid ∫ Q(K)/K^2 dK
    dK = np.diff(K)
    if len(dK) == 0:
        return None
    mid_p = 0.5 * (prices[:-1] + prices[1:])
    mid_k = 0.5 * (K[:-1] + K[1:])
    integ = float(np.sum(mid_p / np.maximum(mid_k, 1e-8) ** 2 * dK))
    # Rough BS var swap: 2e^{rT}/T * integ ≈ σ^2; ignore rate for short T
    var = 2.0 / ttm * integ
    if var <= 0:
        return None
    return float(math.sqrt(var))
