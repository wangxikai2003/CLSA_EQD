"""Portfolio exposure, limits and full-revaluation stress tests."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from engine.hom_research import pricing

LIMIT_KEYS = (
    "max_single_position",
    "max_gross_notional",
    "max_net_notional",
    "max_put_wing",
    "max_call_wing",
    "max_vega",
    "max_gamma",
    "max_dollar_delta",
    "max_short_put_leverage",
    "max_stress_loss",
)

LIMIT_EXPOSURE = {
    "max_gross_notional": "gross_notional",
    "max_net_notional": "net_notional",
    "max_put_wing": "put_wing_vega",
    "max_call_wing": "call_wing_vega",
    "max_vega": "vega",
    "max_gamma": "gamma",
    "max_dollar_delta": "option_dollar_delta",
    "max_short_put_leverage": "short_put_notional",
}

SIDE_PUT, SIDE_CALL, SIDE_ATM = 0, 1, 2


def exposure(book) -> Dict[str, float]:
    """Cash exposures of an option book (struct-of-arrays view)."""
    n, m, F = book["n"], book["m"], book["F"]
    if len(n) == 0:
        keys = ("delta", "gamma", "vega", "gross_vega", "theta", "put_wing_vega", "call_wing_vega", "atm_vega",
                "put_tail_notional", "call_tail_notional", "gross_notional", "net_notional",
                "short_put_notional", "option_dollar_delta", "premium_value", "gross_premium", "lots")
        return {k: 0.0 for k in keys}
    nm = n * m
    dd = nm * book["delta"] * F
    vega = nm * book["vega"] / 100.0
    notional = nm * F
    side = book["side"]
    put, call, atm = side == SIDE_PUT, side == SIDE_CALL, side == SIDE_ATM
    short_put = (~book["is_call"]) & (n < 0)
    return {
        "delta": float(dd.sum()),
        "option_dollar_delta": float(dd.sum()),
        "gamma": float((nm * book["gamma"] * F * F * 0.01).sum()),
        "vega": float(vega.sum()),
        "gross_vega": float(np.abs(vega).sum()),
        "theta": float((nm * book["theta"]).sum()),
        "put_wing_vega": float(vega[put].sum()),
        "call_wing_vega": float(vega[call].sum()),
        "atm_vega": float(vega[atm].sum()),
        "put_tail_notional": float(notional[put].sum()),
        "call_tail_notional": float(notional[call].sum()),
        "gross_notional": float(np.abs(notional).sum()),
        "net_notional": float(notional.sum()),
        "short_put_notional": float(-notional[short_put].sum()),
        "premium_value": float((nm * book["mark"]).sum()),
        "gross_premium": float(np.abs(nm * book["mark"]).sum()),
        "lots": float(n.sum()),
    }


def scenarios(sc: Dict[str, float]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for s in (-0.20, -0.10, -0.05, 0.05, 0.10, 0.20):
        out.append({"name": f"spot_{int(round(s * 100)):+d}%", "spot": s})
    iv, sk = sc["iv_shift"], sc["skew_shift"]
    out += [
        {"name": "iv_up", "iv": iv},
        {"name": "iv_down", "iv": -iv},
        {"name": "put_skew_steepener", "put_skew": sk},
        {"name": "put_skew_flattener", "put_skew": -sk},
        {"name": "call_wing_up", "call_wing": sc["call_wing_shift"]},
        {"name": "call_wing_down", "call_wing": -sc["call_wing_shift"]},
        {"name": "term_twist_up_front", "twist": sc["twist"]},
        {"name": "term_twist_down_front", "twist": -sc["twist"]},
        {"name": "gap_down", "spot": sc["gap_spot"], "iv": sc["gap_iv"]},
        {"name": "gap_up", "spot": -sc["gap_spot"], "iv": sc["gap_iv"] / 2},
        {"name": "crash_with_iv", "spot": -0.20, "iv": 1.5 * iv, "put_skew": sk},
    ]
    return out


def stress(book, sc_list: List[Dict[str, Any]], fut_qty: float = 0.0, fut_px: float = 0.0,
           m_fut: float = 0.0) -> np.ndarray:
    """P&L of the actual holdings under each scenario, options plus futures."""
    S = len(sc_list)
    spot = np.array([s.get("spot", 0.0) for s in sc_list])
    fut_pnl = fut_qty * fut_px * m_fut * spot if fut_qty else np.zeros(S)
    n = book["n"]
    if len(n) == 0:
        return fut_pnl
    F, K, d, iv, r, C = book["F"], book["K"], book["days"], book["iv"], book["r"], book["is_call"]
    x = np.log(K / F)
    put_shape = np.clip(-x / 0.10, 0.0, 2.0)
    call_shape = np.clip(x / 0.10, 0.0, 2.0)
    twist_shape = np.clip(1.0 - d / 90.0, -1.0, 1.0)

    def col(key):
        return np.array([s.get(key, 0.0) for s in sc_list])[:, None]

    F2 = F[None, :] * (1.0 + spot[:, None])
    iv2 = (iv[None, :] + col("iv") + col("put_skew") * put_shape + col("call_wing") * call_shape
           + col("twist") * twist_shape)
    iv2 = np.maximum(iv2, 0.01)
    base = pricing.price(F, K, d, iv, r, C)
    shocked = pricing.price(F2, K[None, :], d[None, :], iv2, r[None, :], C[None, :])
    nm = n * book["m"]
    return ((shocked - base[None, :]) * nm[None, :]).sum(axis=1) + fut_pnl


def _headroom(current: float, add: float, limit: float) -> float:
    """Largest fraction of ``add`` that keeps |current+x·add| within the limit."""
    if add == 0:
        return 1.0
    bound = max(limit, abs(current))
    if abs(current + add) <= bound + 1e-9:
        return 1.0
    edge = bound if add > 0 else -bound
    return float(np.clip((edge - current) / add, 0.0, 1.0)) + 0.0


def limits_cny(rcfg: Dict[str, Any], nav0: float) -> Dict[str, Optional[float]]:
    return {k: (None if rcfg.get(k) is None else float(rcfg[k]) * nav0) for k in LIMIT_KEYS}


def scale_new_vintage(
    limits: Dict[str, Optional[float]],
    current: Dict[str, float],
    new: Dict[str, float],
    single_now: np.ndarray,
    single_add: np.ndarray,
    stress_now: Optional[np.ndarray],
    stress_add: Optional[np.ndarray],
) -> Tuple[float, Optional[str]]:
    """Proportional scale for a new vintage from remaining portfolio headroom."""
    best, why = 1.0, None

    def take(val: float, name: str) -> None:
        nonlocal best, why
        if val < best:
            best, why = val, name

    for key, expo in LIMIT_EXPOSURE.items():
        lim = limits.get(key)
        if lim is None:
            continue
        take(_headroom(current[expo], new[expo], lim), key)
    lim = limits.get("max_single_position")
    if lim is not None:
        for cur, add in zip(single_now.tolist(), single_add.tolist()):
            take(_headroom(cur, add, lim), "max_single_position")
    lim = limits.get("max_stress_loss")
    if lim is not None and stress_now is not None and stress_add is not None:
        after = stress_now + stress_add
        bad = np.flatnonzero(after < -lim)
        for i in bad.tolist():
            cur, add = float(stress_now[i]), float(stress_add[i])
            if add >= 0:
                continue
            bound = min(-lim, cur)
            take(float(np.clip((bound - cur) / add, 0.0, 1.0)), "max_stress_loss")
    return best, why


def utilisation(limits: Dict[str, Optional[float]], expo: Dict[str, float], single: float,
                stress_loss: float) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for key, e in LIMIT_EXPOSURE.items():
        lim = limits.get(key)
        if lim:
            out[key] = abs(expo[e]) / lim
    if limits.get("max_single_position"):
        out["max_single_position"] = abs(single) / limits["max_single_position"]
    if limits.get("max_stress_loss"):
        out["max_stress_loss"] = max(stress_loss, 0.0) / limits["max_stress_loss"]
    return out


class LossGuard:
    def __init__(self, rcfg: Dict[str, Any], nav0: float):
        self.r = rcfg
        self.nav0 = nav0
        self.peak = nav0
        self.pause_until = -1
        self.dd_armed = True
        self.events: List[Dict[str, Any]] = []

    def update(self, i: int, date: str, nav: float, day_pnl: float, prev_nav: float) -> bool:
        """Record today's marked P&L; return True when liquidation is required."""
        self.peak = max(self.peak, nav)
        if not self.r["enabled"]:
            return False
        loss = -day_pnl / prev_nav if prev_nav > 0 else 0.0
        dd = 1.0 - nav / self.peak if self.peak > 0 else 0.0
        dl, ddl = self.r.get("daily_loss_limit"), self.r.get("drawdown_limit")
        pause = int(self.r["pause_days"])
        if dl is not None and loss >= dl:
            self._pause(i, date, "daily_loss", loss, pause)
        if ddl is not None:
            if dd >= ddl and self.dd_armed:
                self._pause(i, date, "drawdown", dd, pause)
                self.dd_armed = False
            elif dd < ddl * 0.8:
                self.dd_armed = True
        if self.r["emergency_liquidation"]:
            if loss >= self.r["emergency_daily_loss"] or dd >= self.r["emergency_drawdown"]:
                self.events.append({"date": date, "event": "emergency_liquidation", "value": max(loss, dd)})
                self._pause(i, date, "emergency", max(loss, dd), pause)
                self.peak = nav
                return True
        return False

    def _pause(self, i, date, why, val, pause) -> None:
        self.pause_until = max(self.pause_until, i + pause - 1)
        self.events.append({"date": date, "event": why, "value": float(val), "pause_days": pause})

    def paused(self, i: int) -> bool:
        return i <= self.pause_until
