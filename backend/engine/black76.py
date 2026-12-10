"""Black-76 pricing and Greeks for index futures options."""
from __future__ import annotations

import math
from typing import Dict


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

    Delta / gamma are *undiscounted* forward greeks (for IF hedging).
    Vega is ∂V/∂σ in option points per 1.0 absolute vol (decimal).
    Vega_point is per 1 vol-point (1%).
    Theta is calendar-year ∂V/∂t in option points (use × Δt/365 in PnL).

    For UI / ledger *report* convention (1% bump / 1D), use ``report_greeks``.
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
) -> Dict[str, float]:
    """Convert raw Black-76 (or futures) greeks into report convention.

    All outputs are in **PV currency** for one contract (points × multiplier):

    - ``delta``: PV change when the underlier moves **+1%**
      (= ∂PV/∂F × 0.01 × F)
    - ``gamma``: net cash gamma PnL if the underlier moves **±1%**
      (= ½ × ∂²PV/∂F² × (0.01 × F)²); same for up or down to second order
    - ``vega``: PV change when IV moves **+1 vol point** (absolute +0.01)
    - ``theta``: PV change over **one calendar day** (year theta / 365)

    Raw inputs are per-contract point greeks: delta=∂V/∂F, gamma=∂²V/∂F²,
    vega=∂V/∂σ per 1.0 vol, theta=∂V/∂t per year. Futures use delta=1, gamma=0.
    """
    F = float(underlier)
    m = float(multiplier)
    d = float(delta)
    g = float(gamma)
    v = float(vega)
    th = float(theta)
    if not (math.isfinite(F) and F > 0 and math.isfinite(m)):
        return {"delta": 0.0, "gamma": 0.0, "vega": 0.0, "theta": 0.0}
    d = d if math.isfinite(d) else 0.0
    g = g if math.isfinite(g) else 0.0
    v = v if math.isfinite(v) else 0.0
    th = th if math.isfinite(th) else 0.0

    # Cash / PV sensitivities to F.
    pv_f = d * m
    pv_ff = g * m
    bump = 0.01 * F
    delta_1pct = pv_f * bump
    # ±1% move: second-order (gamma) cash PnL — odd delta term cancels in the
    # up/down average; even part is ½ Γ (ΔS)².
    gamma_1pct_pnl = 0.5 * pv_ff * (bump ** 2)
    vega_1pt = (v / 100.0) * m
    theta_1d = (th / 365.0) * m
    return {
        "delta": float(delta_1pct),
        "gamma": float(gamma_1pct_pnl),
        "vega": float(vega_1pt),
        "theta": float(theta_1d),
    }
