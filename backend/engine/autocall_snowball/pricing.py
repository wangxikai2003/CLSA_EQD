"""Barrier-structure theoretical delta + zero-NPV coupon solver + batch MTM."""
from __future__ import annotations

import math
from typing import Optional, Tuple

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


def bs_put_price(S: float, K: float, T: float, r: float, q: float, sigma: float) -> float:
    T = max(float(T), 1e-8)
    sigma = max(float(sigma), 1e-8)
    S = max(float(S), 1e-12)
    K = max(float(K), 1e-12)
    vol_sqrt = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / vol_sqrt
    d2 = d1 - vol_sqrt
    return float(K * math.exp(-r * T) * _norm_cdf(-d2) - S * math.exp(-q * T) * _norm_cdf(-d1))


def citic_tranche_weight(
    S: float,
    S0: float,
    tau: float,
    sigma: float,
    r: float,
    q: float,
    upper_cap: float = 1.03,
    lower_floor: float = 0.70,
    max_weight: float = 1.65,
    ko_power: float = 4.0,
) -> float:
    """Theoretical futures hedge weight for one CITIC tranche (高抛低吸).

    Replicates a *short capped put* (sell downside / knock-out upside):
    hedge weight ``w = -Δ_put ≥ 0`` rises as spot falls toward ``lower_floor``
    and fades to 0 as spot approaches ``upper_cap`` (knock-out).
    Below ``lower_floor`` weight plateaus at ``max_weight``.
    """
    if tau <= 0 or S0 <= 0 or S <= 0:
        return 0.0
    ratio = S / S0
    if ratio >= upper_cap:
        return 0.0

    max_w = max(float(max_weight), 1e-6)
    K_hi = upper_cap * S0
    # Floor spot for delta so deep crash does not keep adding leverage
    S_eff = max(S, lower_floor * S0)
    # Short put @ KO strike → positive equity hedge
    w_raw = -bs_put_delta(S_eff, K_hi, tau, r, q, sigma)  # ∈ (0, e^{-qτ}]
    # Smooth fade into knock-out: (1 - (S/K_hi)^k)
    x = min(1.0, max(0.0, S_eff / K_hi))
    fade = max(0.0, 1.0 - x**ko_power)
    w = w_raw * fade

    # Calibrate so at lower_floor the scaled weight ≈ max_weight
    S_floor = lower_floor * S0
    w_floor = -bs_put_delta(S_floor, K_hi, max(tau, 1e-4), r, q, sigma)
    x_f = min(1.0, max(0.0, S_floor / K_hi))
    fade_f = max(0.0, 1.0 - x_f**ko_power)
    denom = max(1e-6, w_floor * fade_f)
    scale = max_w / denom
    w_scaled = w * scale

    if ratio <= lower_floor:
        return float(max_w)
    return float(np.clip(w_scaled, 0.0, max_w))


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
    """Phoenix monthly: coupons while above barrier; KO after lockup pays 1 + current coupon."""
    n_paths, n_cols = paths.shape
    n_steps = n_cols - 1
    pv = np.zeros(n_paths)
    alive = np.ones(n_paths, dtype=bool)
    period_cpn = coupon_pa * dt

    for t in range(1, n_steps + 1):
        disc = math.exp(-r * t * dt)
        st = paths[:, t]
        if t > lockup_steps:
            hit_ko = alive & (st >= ko)
            # Phoenix: notional + current period coupon on KO
            pv[hit_ko] += (1.0 + period_cpn) * disc
            alive[hit_ko] = False
        pay_cpn = alive & (st >= cpn_barrier)
        pv[pay_cpn] += period_cpn * disc

    if n_steps > 0:
        disc = math.exp(-r * n_steps * dt)
        final = paths[:, -1]
        surv = alive
        safe = surv & (final >= ki)
        lost = surv & (final < ki)
        pv[safe] += 1.0 * disc
        pv[lost] += final[lost] * disc
    return float(np.mean(pv))


def _annual_snowball_payoff_pv(
    paths: np.ndarray,
    *,
    r: float,
    coupon_pa: float,
    ko: float,
    ki: float,
    lockup_steps: int,
    dt: float,
) -> float:
    """JPM-style annual review: no interim coupons; KO pays 1 + coupon_pa * t_years."""
    n_paths, n_cols = paths.shape
    n_steps = n_cols - 1
    pv = np.zeros(n_paths)
    alive = np.ones(n_paths, dtype=bool)

    for t in range(1, n_steps + 1):
        disc = math.exp(-r * t * dt)
        st = paths[:, t]
        t_years = t * dt
        if t > lockup_steps:
            hit_ko = alive & (st >= ko)
            pv[hit_ko] += (1.0 + coupon_pa * t_years) * disc
            alive[hit_ko] = False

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
    """GBM paths with antithetic variates (n_paths even preferred)."""
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    n_half = max(1, int(n_paths) // 2)
    z = rng.standard_normal((n_half, n_steps))
    z = np.concatenate([z, -z], axis=0)
    if z.shape[0] < n_paths:
        extra = rng.standard_normal((n_paths - z.shape[0], n_steps))
        z = np.concatenate([z, extra], axis=0)
    elif z.shape[0] > n_paths:
        z = z[:n_paths]
    log_ret = (mu - 0.5 * sigma * sigma) * dt + sigma * math.sqrt(dt) * z
    log_paths = np.cumsum(log_ret, axis=1)
    paths = np.exp(log_paths)
    return np.concatenate([np.ones((z.shape[0], 1)), paths], axis=1)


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
    n_paths: int = 1000,
    seed: int = 42,
) -> float:
    """Binary-search annualized coupon C such that mean PV ≈ 1 (zero NPV).

    Risk-neutral drift for unfunded futures excess-return index with daily
    deduction: ``mu = -deduction`` (MerQube Vol Advantage).
    ``q`` retained for API compat but does not enter the futures RN drift.
    """
    _ = q  # unused under unfunded futures RN measure
    steps_per_year = 12 if obs_freq != "annual" else 1
    n_steps = int(round(tenor_years * steps_per_year))
    lockup_steps = int(round(lockup_years * steps_per_year))
    dt = 1.0 / steps_per_year
    mu = -float(deduction)
    paths = simulate_gbm_paths(n_paths, n_steps, mu=mu, sigma=sigma, dt=dt, seed=seed)

    def pv_at(c: float) -> float:
        if obs_freq == "annual":
            return _annual_snowball_payoff_pv(
                paths,
                r=r,
                coupon_pa=c,
                ko=ko,
                ki=ki,
                lockup_steps=lockup_steps,
                dt=dt,
            )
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


def phoenix_batch_mtm(
    *,
    ratio: float,
    rem: float,
    coupon_pa: float,
    r: float,
    sigma: float,
    deduction: float,
    ko: float,
    cpn_barrier: float,
    ki: float,
    status: str,
    obs_freq: str = "monthly",
    lockup_remaining: float = 0.0,
) -> float:
    """Semi-analytic MTM for one laddered autocallable batch (fraction of notional)."""
    rem = max(float(rem), 1e-6)
    ratio = max(float(ratio), 1e-8)
    sigma = max(float(sigma), 1e-4)
    q_eff = float(deduction)
    disc = math.exp(-r * rem)

    if rem <= 1e-6:
        return 1.0 if ratio >= ki else float(ratio)

    # Post-lockup at/above KO: slight premium (Phoenix last coupon / annual accrued)
    if lockup_remaining <= 0 and ratio >= ko:
        if obs_freq == "annual":
            return float(1.0 + coupon_pa * rem)
        return float(1.0 + coupon_pa / 12.0)

    if ratio >= 1.0 and lockup_remaining <= 0:
        return float(1.0 + 0.35 * (coupon_pa / 12.0))

    # Put struck at par → capital shortfall vs 100% notional
    put_par = bs_put_price(ratio, 1.0, rem, r, q_eff, sigma)
    # Extra KI gap put (deep barrier) for pause region shape
    put_ki = bs_put_price(ratio, ki, rem, r, q_eff, sigma)

    d2_ko = (math.log(ratio / ko) + (r - q_eff - 0.5 * sigma * sigma) * rem) / (
        sigma * math.sqrt(rem)
    )
    p_ko = float(_norm_cdf(d2_ko))

    # Principal ≈ discounted (par − put shortfall), blended with KO early return
    principal = disc * (1.0 - put_par)
    principal = 0.5 * principal + 0.5 * (p_ko * disc + (1.0 - p_ko) * (disc - put_par))

    if obs_freq == "annual":
        mtm = principal + coupon_pa * rem * p_ko * disc
    elif status == "pause" or ratio < cpn_barrier:
        # No future coupon expectation; deep put discount (Calamos -20%~-55%)
        mtm = disc * max(0.0, 1.0 - put_par) - 0.35 * put_ki
    else:
        n_left = max(1, int(round(rem * 12)))
        period = rem / n_left
        period_cpn = coupon_pa * period
        cpn_pv = 0.0
        surv = 0.90 if ratio >= cpn_barrier else 0.0
        for k in range(1, n_left + 1):
            t = k * period
            cpn_pv += period_cpn * math.exp(-r * t) * surv * (1.0 - 0.5 * p_ko)
        mtm = principal + cpn_pv

    return float(np.clip(mtm, 0.05, 1.30))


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
    prices = np.where(K < forward, P, C)
    dK = np.diff(K)
    if len(dK) == 0:
        return None
    mid_p = 0.5 * (prices[:-1] + prices[1:])
    mid_k = 0.5 * (K[:-1] + K[1:])
    integ = float(np.sum(mid_p / np.maximum(mid_k, 1e-8) ** 2 * dK))
    var = 2.0 / ttm * integ
    if var <= 0:
        return None
    return float(math.sqrt(var))
