"""Sequential revaluation of option mark-to-market P&L."""
from __future__ import annotations

from typing import Dict

import numpy as np

from engine.hom_research import pricing

ATTR_KEYS = (
    "attr_theta",
    "attr_delta",
    "attr_gamma",
    "attr_vega",
    "attr_skew",
    "attr_surface",
    "attr_expiry",
    "attr_residual",
)


def attribute(
    *,
    qty_mult: np.ndarray,
    K: np.ndarray,
    is_call: np.ndarray,
    F0, d0, iv0, r0, mark0,
    F1, d1, iv1, r1, mark1,
    d_atm, d_slope,
    settled: np.ndarray,
    reliable: np.ndarray,
    stale: np.ndarray,
) -> Dict[str, np.ndarray]:
    """Split (mark1-mark0)·qty_mult into additive pieces.

    Order: time and rate -> forward (delta linear, gamma the remainder) ->
    parallel ATM shift -> linear skew-slope change -> remaining surface.
    Settled legs go wholly to expiry. Stale marks have zero P&L. Legs whose IV
    is unreliable on either day put the full surface move in surface and are
    reported as estimated.
    """
    total = (mark1 - mark0) * qty_mult
    p0 = pricing.price(F0, K, d0, iv0, r0, is_call)
    p1 = pricing.price(F0, K, d1, iv0, r1, is_call)
    p2 = pricing.price(F1, K, d1, iv0, r1, is_call)
    dl = pricing.forward_delta(F0, K, d1, iv0, is_call) * pricing.discount(r1, d1)
    delta_pts = dl * (F1 - F0)
    x1 = np.log(K / F1)

    ok_surf = reliable & np.isfinite(d_atm) & np.isfinite(d_slope)
    a = np.where(ok_surf, d_atm, iv1 - iv0)
    s = np.where(ok_surf, d_slope * x1, 0.0)
    iv3 = np.maximum(iv0 + a, 1e-4)
    iv4 = np.maximum(iv0 + a + s, 1e-4)
    p3 = pricing.price(F1, K, d1, iv3, r1, is_call)
    p4 = pricing.price(F1, K, d1, iv4, r1, is_call)
    p5 = pricing.price(F1, K, d1, iv1, r1, is_call)

    parts = {
        "attr_theta": p1 - p0,
        "attr_delta": delta_pts,
        "attr_gamma": (p2 - p1) - delta_pts,
        "attr_vega": p3 - p2,
        "attr_skew": p4 - p3,
        "attr_surface": p5 - p4,
    }
    live = ~(settled | stale)
    out = {k: np.where(live, v, 0.0) * qty_mult for k, v in parts.items()}
    out["attr_expiry"] = np.where(settled & ~stale, total, 0.0)
    explained = sum(out[k] for k in ATTR_KEYS[:-1])
    out["attr_residual"] = total - explained
    out["_estimated"] = live & ~ok_surf
    return out
