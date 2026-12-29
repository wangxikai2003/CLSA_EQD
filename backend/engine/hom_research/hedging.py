"""Portfolio-level Dollar-Delta futures hedge, following Call Skew."""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

import numpy as np


def dollar_delta(n, delta, mult, forward) -> np.ndarray:
    return np.asarray(n) * np.asarray(delta) * np.asarray(mult) * np.asarray(forward)


def target_lots(dd: float, fut_px: float, m_fut: float, ratio: float = 1.0) -> float:
    if not (math.isfinite(fut_px) and fut_px > 0 and m_fut > 0 and math.isfinite(dd)):
        return 0.0
    return -ratio * dd / (m_fut * fut_px)


def round_to_unit(x: float, unit: float) -> float:
    if unit <= 0:
        return x
    return math.copysign(math.floor(abs(x) / unit + 0.5) * unit, x) + 0.0


def hedge_decision(
    hcfg: Dict[str, Any],
    dd: float,
    code: Optional[str],
    fut_px: float,
    m_fut: float,
    held_code: Optional[str],
    held_qty: float,
    has_book: bool,
) -> Tuple[Optional[str], float, float]:
    """Return (code, actual lots, unrounded target lots)."""
    if not has_book or code is None or abs(dd) <= 1e-8 or not math.isfinite(fut_px):
        return None, 0.0, 0.0
    target = target_lots(dd, fut_px, m_fut, hcfg["hedge_ratio"])
    if not hcfg["enabled"]:
        return None, 0.0, target
    qty = round_to_unit(target, hcfg["lot_unit"]) if hcfg["round_lots"] else target
    thr = hcfg["min_trade_unit"]
    if code == held_code and thr > 0 and abs(qty - held_qty) < thr:
        qty = held_qty
    elif code != held_code and thr > 0 and abs(qty) < thr:
        qty = 0.0
    if abs(qty) <= 1e-12:
        # Stay on the contract when rounding leaves no position to trade.
        return None, 0.0, target
    return code, float(qty), float(target)
