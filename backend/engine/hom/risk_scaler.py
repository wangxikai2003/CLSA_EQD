"""Two-tier dynamic risk control: put leverage + gap stress shock."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

from engine.black76 import black76_greeks


@dataclass
class RiskScaleResult:
    scale: float
    raw_leverage: float
    raw_stress: float
    put_lev_cap: float
    stress_cap: float
    shock_pct: float
    scaled: bool


def downside_put_leverage(
    legs: Sequence[Mapping[str, Any]],
    *,
    multiplier: float,
    strategy_notional: float,
) -> float:
    """Σ |n_i| * K_i * multiplier / notional over short puts."""
    nav = max(float(strategy_notional), 1e-8)
    acc = 0.0
    for leg in legs:
        n = float(leg.get("n") or 0.0)
        cp = str(leg.get("cp") or "").upper()[:1]
        if n >= 0 or cp != "P":
            continue
        k = float(leg.get("strike") or 0.0)
        acc += abs(n) * k * float(multiplier)
    return acc / nav


def _leg_price_shocked(leg: Mapping[str, Any], shocked_f: float) -> float:
    """Revalue one option under instantaneous forward shock via Black-76."""
    k = float(leg.get("strike") or 0.0)
    t = max(float(leg.get("ttm") or 1e-4), 1e-8)
    iv = float(leg.get("iv") or 0.2)
    if not math.isfinite(iv) or iv <= 0:
        iv = 0.2
    r = float(leg.get("r") or 0.02)
    cp = str(leg.get("cp") or "C")
    g = black76_greeks(shocked_f, k, t, iv, r, cp)
    return float(g["price"])


def stress_loss_multiple(
    legs: Sequence[Mapping[str, Any]],
    *,
    forward: float,
    multiplier: float,
    strategy_notional: float,
    shock_pct: float = 0.20,
) -> float:
    """-PortfolioPnL(F*(1-shock)) / notional under instantaneous gap."""
    f0 = max(float(forward), 1e-8)
    shock = abs(float(shock_pct))
    f1 = f0 * (1.0 - shock)
    pnl = 0.0
    for leg in legs:
        n = float(leg.get("n") or 0.0)
        if abs(n) < 1e-16:
            continue
        p0 = float(leg.get("mid") or 0.0)
        p1 = _leg_price_shocked(leg, f1)
        # Long n>0 profits when price rises; PnL = n * (p1-p0) * mult
        pnl += n * (p1 - p0) * float(multiplier)
    nav = max(float(strategy_notional), 1e-8)
    # StressLoss = -PnL / NAV (positive when portfolio loses money)
    return max(0.0, -pnl / nav)


def apply_two_tier_scale(
    legs: Sequence[Mapping[str, Any]],
    *,
    forward: float,
    multiplier: float,
    strategy_notional: float,
    put_lev_cap: float = 15.0,
    stress_cap: float = 5.0,
    shock_pct: float = 0.20,
) -> RiskScaleResult:
    raw_lev = downside_put_leverage(
        legs, multiplier=multiplier, strategy_notional=strategy_notional
    )
    raw_stress = stress_loss_multiple(
        legs,
        forward=forward,
        multiplier=multiplier,
        strategy_notional=strategy_notional,
        shock_pct=shock_pct,
    )
    cap_lev = max(float(put_lev_cap), 1e-8)
    cap_stress = max(float(stress_cap), 1e-8)
    scale = min(1.0, cap_lev / max(raw_lev, 1e-12), cap_stress / max(raw_stress, 1e-12))
    if not math.isfinite(scale) or scale < 0:
        scale = 0.0
    return RiskScaleResult(
        scale=float(scale),
        raw_leverage=float(raw_lev),
        raw_stress=float(raw_stress),
        put_lev_cap=cap_lev,
        stress_cap=cap_stress,
        shock_pct=abs(float(shock_pct)),
        scaled=scale < 1.0 - 1e-12,
    )


def scale_legs(
    legs: List[Dict[str, Any]], scale: float
) -> List[Dict[str, Any]]:
    s = float(scale)
    out = []
    for leg in legs:
        row = dict(leg)
        row["n"] = float(leg.get("n") or 0.0) * s
        out.append(row)
    return out
