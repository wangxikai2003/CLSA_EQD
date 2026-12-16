"""Black-76 pricing and Greeks for index futures options."""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional, Sequence


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def black76_greeks(
    F: float,
    K: float,
    t: float,
    sigma: float,
    r: float,
    cp: str,
) -> Dict[str, float]:
    """Return price (pts) and raw Black-76 Greeks.

    Delta / gamma are *undiscounted* forward greeks (∂/∂F, ∂²/∂F²) for IF hedging.
    Vega is ∂V/∂σ in option points per 1.0 absolute vol (decimal).
    Vega_point is per 1 vol-point (1%).
    Theta is calendar-year ∂V/∂t in option points (use × Δt/365 in PnL).

    For UI / ledger *report* convention, use ``report_greeks``.
    """
    t = max(float(t), 1e-8)
    sigma = max(float(sigma), 1e-8)
    F = max(float(F), 1e-12)
    K = max(float(K), 1e-12)
    r = float(r or 0.0)
    cp_u = (cp or "C").upper()[:1]

    vol_sqrt = sigma * math.sqrt(t)
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * t) / vol_sqrt
    d2 = d1 - vol_sqrt
    df = math.exp(-r * t)
    nd1 = _norm_pdf(d1)
    Nd1 = _norm_cdf(d1)
    Nd2 = _norm_cdf(d2)

    if cp_u == "C":
        undisc = F * Nd1 - K * Nd2
        delta = Nd1
        # discounted theta (calendar)
        theta = (
            -df * F * nd1 * sigma / (2.0 * math.sqrt(t))
            + r * df * K * Nd2
            - r * df * undisc
        )
    else:
        undisc = K * _norm_cdf(-d2) - F * _norm_cdf(-d1)
        delta = Nd1 - 1.0
        theta = (
            -df * F * nd1 * sigma / (2.0 * math.sqrt(t))
            - r * df * K * _norm_cdf(-d2)
            - r * df * undisc
        )

    price = df * undisc
    gamma = nd1 / (F * vol_sqrt)  # undiscounted ∂²/∂F²
    vega = df * F * nd1 * math.sqrt(t)  # per 1.0 vol
    return {
        "price": float(price),
        "delta": float(delta),
        "gamma": float(gamma),
        "vega": float(vega),
        "vega_point": float(vega / 100.0),
        "theta": float(theta),
        "d1": float(d1),
        "d2": float(d2),
    }


def report_greeks(
    *,
    delta: float,
    gamma: float,
    vega: float,
    theta: float,
    underlier: float,
    multiplier: float = 1.0,
    spot: Optional[float] = None,
    is_future: bool = False,
) -> Dict[str, float]:
    """Per-contract report / risk Greeks (caller multiplies by position ``n``).

    Dual-track delta (do not mix):

    - ``hedge_pt_delta``: ``δ_F · m`` — auto-hedge execution basis
      (portfolio: ``Σ n·δ·m_opt + N_fut·m_fut``).
    - ``cash_delta_1pct`` / ``delta``: ``δ_F · m · S_map · 0.01``
      where ``S_map = spot`` if provided (basis-aware), else ``F``.
      Ledger dollar Δ uses ``hedge_pt × F`` (no ÷100), not ``cash_delta_1pct``.

    Cash gamma (pure second-order; no linear basis-risk expansion):

    - ``cash_gamma_1pct_delta`` / ``gamma``: ``γ_F · m · F² · 0.01``
      (0 for futures). Optional PnL helper:
      ``0.5 * cash_gamma_1pct_delta * 0.01``.

    Also returns ``vega`` (+1 vol-pt PV) and ``theta`` (1 calendar day PV).
    """
    F = float(underlier)
    m = float(multiplier)
    d = float(delta)
    g = float(gamma)
    v = float(vega)
    th = float(theta)
    if not (math.isfinite(F) and F > 0 and math.isfinite(m)):
        return {
            "hedge_pt_delta": 0.0,
            "cash_delta_1pct": 0.0,
            "cash_gamma_1pct_delta": 0.0,
            "delta": 0.0,
            "gamma": 0.0,
            "vega": 0.0,
            "theta": 0.0,
        }
    d = d if math.isfinite(d) else 0.0
    g = g if math.isfinite(g) else 0.0
    v = v if math.isfinite(v) else 0.0
    th = th if math.isfinite(th) else 0.0

    if is_future:
        d, g = 1.0, 0.0

    s_map = F
    if not is_future and spot is not None:
        s_try = float(spot)
        if math.isfinite(s_try) and s_try > 0:
            s_map = s_try

    hedge_pt = d * m
    cash_delta_1pct = hedge_pt * s_map * 0.01
    # Pure convexity cash gamma: γ_F · m · F² · 0.01 (no ½, no second 0.01).
    cash_gamma_1pct = (0.0 if is_future else g * m * (F ** 2) * 0.01)
    vega_1pt = (v / 100.0) * m
    theta_1d = (th / 365.0) * m
    return {
        "hedge_pt_delta": float(hedge_pt),
        "cash_delta_1pct": float(cash_delta_1pct),
        "cash_gamma_1pct_delta": float(cash_gamma_1pct),
        # Compat aliases used by ledger eod_delta / eod_gamma columns.
        "delta": float(cash_delta_1pct),
        "gamma": float(cash_gamma_1pct),
        "vega": float(vega_1pt),
        "theta": float(theta_1d),
    }


def aggregate_book_risk_greeks(
    legs: Sequence[Mapping[str, Any]],
) -> Dict[str, float]:
    """Sum dual-track Greeks over option + futures legs.

    Each leg mapping keys:
      n, delta, gamma, multiplier, forward (F), spot (optional), is_future (bool)
    """
    net_hedge = 0.0
    net_cash = 0.0
    net_gamma = 0.0
    net_vega = 0.0
    net_theta = 0.0
    for leg in legs:
        n = float(leg.get("n") or 0.0)
        if abs(n) <= 1e-15:
            continue
        is_fut = bool(leg.get("is_future"))
        F = float(leg.get("forward") or leg.get("underlier") or 0.0)
        spot = leg.get("spot")
        rg = report_greeks(
            delta=float(leg.get("delta") or 0.0),
            gamma=float(leg.get("gamma") or 0.0),
            vega=float(leg.get("vega") or 0.0),
            theta=float(leg.get("theta") or 0.0),
            underlier=F,
            multiplier=float(leg.get("multiplier") or 1.0),
            spot=None if spot is None else float(spot),
            is_future=is_fut,
        )
        net_hedge += n * rg["hedge_pt_delta"]
        net_cash += n * rg["cash_delta_1pct"]
        net_gamma += n * rg["cash_gamma_1pct_delta"]
        net_vega += n * rg["vega"]
        net_theta += n * rg["theta"]
    return {
        "net_hedge_pt_delta": float(net_hedge),
        "net_cash_delta_1pct": float(net_cash),
        "cash_gamma_1pct_delta": float(net_gamma),
        "net_vega": float(net_vega),
        "net_theta": float(net_theta),
        # Optional attribution helper (not the risk/rebalance column).
        "cash_gamma_1pct_pnl": float(0.5 * net_gamma * 0.01),
    }
