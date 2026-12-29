"""Shared configuration for HOM Research backtests.

A configuration is a plain nested dict so the API, storage and UI can carry it
unchanged. ``build_config`` merges user overrides onto a strategy default and
validates the result.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any, Dict, List, Optional

from engine.hom_research import ENGINE_VERSION, KURTOSIS_ID, SKEWNESS_ID, STRATEGY_IDS

UNIVERSES = {
    "300": {"product": "IO", "fut_root": "IF", "label": "CSI 300 (IO)"},
    "50": {"product": "HO", "fut_root": "IH", "label": "SSE 50 (HO)"},
    "1000": {"product": "MO", "fut_root": "IM", "label": "CSI 1000 (MO)"},
}
BUCKETS = ("deep_otm_put", "otm_put", "atm", "otm_call", "deep_otm_call")
BUCKET_SIDE = {
    "deep_otm_put": "put",
    "otm_put": "put",
    "atm": "atm",
    "otm_call": "call",
    "deep_otm_call": "call",
}
SKEW_WEIGHTS = ("theoretical_moment", "delta_moneyness", "vega_normalized", "dollar_notional", "liquidity_adjusted")
KURT_WEIGHTS = ("theoretical_moment", "tail_delta", "vega_normalized", "liquidity_adjusted", "tail_risk_budget")
SIZING_MODES = ("gross_vega", "dollar_notional", "moment", "bucket_risk")
SELECTION_MODES = ("delta", "moneyness")
MISSING_MODES = ("skip", "nearest")
EXECUTION_MODES = ("mid", "bid_ask", "conservative")
COST_MODES = ("default", "no_fees", "zero")
COST_MODE_LABELS = {"default": "默认成本", "no_fees": "无手续费", "zero": "零交易成本"}

WEIGHT_DEFINITIONS = {
    "theoretical_moment": (
        "理论矩权重：q_k = w(x_k)·ΔK_k·e^{rT_disc} / (V^{p/2}·m_opt)，p=3（skew）或 4（kurt）。"
        "实际组合把每个理论档位归并到同侧行权价最近的入选合约 i，u_i = Σ_{k∈S_i} q_k。"
    ),
    "delta_moneyness": (
        "分档等 delta 资金（delta 选券）：u_i = a_i / (|δ_i|·m_opt·F)，各档按份额 a_i 分摊 Dollar-Delta；"
        "moneyness 选券时 u_i = a_i / (max(|x_i|/σ_T, 0.25)·m_opt·F)，各档按份额分摊标准化虚值度加权名义本金。"
    ),
    "vega_normalized": "u_i = a_i / v_i，v_i = ν_i/100·m_opt，每档 gross vega 与份额 a_i 成正比。",
    "dollar_notional": "u_i = a_i / (m_opt·F)，每档名义本金与份额 a_i 成正比。",
    "liquidity_adjusted": (
        "u_i = a_i·L_i / v_i，L_i = (√((V̄_i+1)(OI_i+1)) / side 几何均值)^λ，"
        "V̄ 为截至当日的滚动平均成交量，L_i 截断在 [0.25, 4]。"
    ),
    "tail_delta": "u_i = a_i·|δ_i|^{−γ} / (m_opt·F)，γ 默认 1.5，越深的尾部名义本金越大。",
    "tail_risk_budget": (
        "u_i = a_i / R_i，R_i 为单手在该侧压力下的损失：put 为远期 −10%、IV+10pt；"
        "call 为远期 +10%、IV+5pt；ATM 取两种冲击的较大者。put 尾与 call 尾各自独立设定风险预算权重。"
    ),
}


def bucket(enabled: bool, delta: float, moneyness: float, n_contracts: int = 1, share: float = 1.0) -> Dict[str, Any]:
    return {
        "enabled": enabled,
        "delta": delta,
        "moneyness": moneyness,
        "n_contracts": n_contracts,
        "share": share,
    }


def base_config() -> Dict[str, Any]:
    return {
        "strategy_id": SKEWNESS_ID,
        "universe": "300",
        "direction": "long",
        "start_date": None,
        "end_date": None,
        "initial_nav": 100_000_000.0,
        "lifecycle": {
            "min_dte": 5,
            "n_roll": 1,
            # Empty list: one near expiry from select_short_expiry(min_dte).
            "dte_bands": [],
            "open_every_n_days": 1,
        },
        "construction": {
            "selection_mode": "delta",
            "weight_method": "vega_normalized",
            "sizing_mode": "gross_vega",
            "missing_strike_mode": "nearest",
            "delta_tolerance": 0.08,
            "moneyness_tolerance": 0.03,
            "max_legs": 6,
            "require_both_sides": True,
            "round_lots": True,
            "min_lots": 0,
            "put_weight": 1.0,
            "call_weight": 1.0,
            "atm_weight": 1.0,
            "atm_cp": "both",
            # +1: ATM leg follows the long-volatility direction of this strategy.
            "atm_direction": "strategy",
            "liquidity_power": 0.5,
            "tail_power": 1.5,
            "no_missing_reallocation": False,
            "buckets": {},
        },
        "budget": {
            # Portfolio-level budgets as a fraction of initial NAV.
            "vega_budget_frac": 0.0010,
            "notional_budget_frac": 3.0,
            "moment_budget_frac": 0.0010,
            "bucket_risk_budget_frac": 0.10,
            "expected_vintages": None,
            "compound_with_nav": False,
        },
        "moments": {
            # Quote-quality screen for the theoretical grid; ignores OI and volume.
            "strip_min_delta": 0.01,
            "strip_min_price_ticks": 2.0,
        },
        "filters": {
            "enabled": True,
            "liquidity_window": 5,
            "min_volume": 1.0,
            "min_avg_volume": 20.0,
            "min_oi": 50.0,
            "min_price_ticks": 2.0,
            "iv_min": 0.03,
            "iv_max": 1.5,
            "exclude_stale_iv": True,
            "max_oi_participation": 0.10,
            "max_volume_participation": 0.20,
        },
        "execution": {
            "mode": "conservative",
            "lag_days": 0,
        },
        "costs": {
            "mode": "default",
            "tick": 0.2,
            "option_fee_per_lot": 15.0,
            "vol_bump_min": 0.005,
            "vol_bump_frac": 0.03,
            "tail_spread_mult": 1.5,
            "tail_delta_threshold": 0.20,
            "min_half_spread_ticks": 1.0,
            "spread_cap_frac": 0.5,
            "option_slippage_ticks": 0.25,
            "option_slippage_spread_frac": 0.10,
            "close_cost_per_lot": 0.0,
            "futures_fee_rate": 0.000023,
            "futures_tick": 0.2,
            "futures_slippage_ticks": 1.0,
            "roll_cost_per_lot": 50.0,
            "cost_multiplier": 1.0,
        },
        "hedge": {
            "enabled": True,
            "round_lots": True,
            "lot_unit": 1.0,
            "min_trade_unit": 1.0,
            "hedge_ratio": 1.0,
        },
        "risk": {
            "enabled": True,
            # All monetary limits are fractions of initial NAV. None disables one.
            "max_single_position": 1.2,
            "max_gross_notional": 15.0,
            "max_net_notional": 10.0,
            "max_put_wing": 0.004,
            "max_call_wing": 0.004,
            "max_vega": 0.004,
            "max_gamma": 0.8,
            "max_dollar_delta": 3.0,
            "max_short_put_leverage": 5.0,
            "max_stress_loss": 0.35,
            "daily_loss_limit": 0.05,
            "drawdown_limit": 0.25,
            "pause_days": 5,
            "emergency_liquidation": False,
            "emergency_daily_loss": 0.10,
            "emergency_drawdown": 0.40,
        },
        "stress": {
            "iv_shift": 0.10,
            "skew_shift": 0.08,
            "call_wing_shift": 0.10,
            "twist": 0.08,
            "gap_spot": -0.10,
            "gap_iv": 0.15,
        },
        "output": {
            "run_theoretical": True,
            "theoretical_apply_risk": False,
            "record_positions": True,
            "stress_every_n_days": 5,
        },
        # Test switch: Vol RV / Call Skew calendar, 365 greeks, no rounding.
        "compat": {"call_skew_mode": False},
    }


def _merge(dst: Dict[str, Any], src: Dict[str, Any]) -> Dict[str, Any]:
    for k, v in (src or {}).items():
        if k not in dst:
            raise ValueError(f"unknown config key: {k}")
        if isinstance(dst[k], dict) and isinstance(v, dict):
            _merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


def strategy_default(strategy_id: str) -> Dict[str, Any]:
    sid = normalize_strategy(strategy_id)
    if sid == SKEWNESS_ID:
        from engine.hom_research.skewness_config import default_config
    else:
        from engine.hom_research.kurtosis_config import default_config
    return default_config()


def normalize_strategy(strategy_id: Optional[str]) -> str:
    raw = str(strategy_id or SKEWNESS_ID).strip().lower()
    alias = {"skewness": SKEWNESS_ID, "skew": SKEWNESS_ID, "kurtosis": KURTOSIS_ID, "kurt": KURTOSIS_ID}
    sid = alias.get(raw, raw)
    if sid not in STRATEGY_IDS:
        raise ValueError(f"unknown HOM Research strategy {strategy_id!r}")
    return sid


def weight_methods(strategy_id: str) -> tuple:
    return SKEW_WEIGHTS if normalize_strategy(strategy_id) == SKEWNESS_ID else KURT_WEIGHTS


def _coerce(dst: Dict[str, Any], ref: Dict[str, Any]) -> None:
    for k, r in ref.items():
        v = dst.get(k)
        if isinstance(r, dict):
            _coerce(v, r)
        elif isinstance(r, bool):
            if isinstance(v, str):
                dst[k] = v.strip().lower() in ("1", "true", "yes", "on")
            else:
                dst[k] = bool(v)
        elif isinstance(r, (int, float)) and v is not None:
            f = float(v)
            if not math.isfinite(f):
                raise ValueError(f"non-finite value for {k}")
            dst[k] = int(round(f)) if isinstance(r, int) else f
        elif r is None and v not in (None, "") and k not in ("start_date", "end_date"):
            dst[k] = float(v)


def _check(value: Any, allowed, name: str) -> None:
    if value not in allowed:
        raise ValueError(f"{name}={value!r} not in {list(allowed)}")


def build_config(strategy_id: Optional[str] = None, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    overrides = copy.deepcopy(overrides or {})
    sid = normalize_strategy(strategy_id or overrides.get("strategy_id"))
    ref = strategy_default(sid)
    overrides["strategy_id"] = sid
    cfg = _merge(copy.deepcopy(ref), overrides)
    _coerce(cfg, ref)

    for key in ("start_date", "end_date"):
        cfg[key] = str(cfg[key])[:10] if cfg[key] else None
    if cfg["start_date"] and cfg["end_date"] and cfg["start_date"] > cfg["end_date"]:
        raise ValueError("start_date is after end_date")

    from engine.csi300_vol_rv_strategy import normalize_universe

    cfg["universe"] = normalize_universe(cfg["universe"])
    _check(cfg["universe"], UNIVERSES, "universe")
    _check(cfg["direction"], ("long", "short"), "direction")
    c = cfg["construction"]
    _check(c["selection_mode"], SELECTION_MODES, "selection_mode")
    _check(c["weight_method"], weight_methods(sid), "weight_method")
    _check(c["sizing_mode"], SIZING_MODES, "sizing_mode")
    _check(c["missing_strike_mode"], MISSING_MODES, "missing_strike_mode")
    _check(c["atm_cp"], ("C", "P", "both", "otm"), "atm_cp")
    _check(c["atm_direction"], ("strategy", "long", "short"), "atm_direction")
    _check(cfg["execution"]["mode"], EXECUTION_MODES, "execution.mode")
    _check(cfg["costs"]["mode"], COST_MODES, "costs.mode")
    if cfg["initial_nav"] <= 0:
        raise ValueError("initial_nav must be positive")

    lc = cfg["lifecycle"]
    lc["min_dte"] = max(1, lc["min_dte"])
    lc["n_roll"] = max(1, lc["n_roll"])
    lc["open_every_n_days"] = max(1, lc["open_every_n_days"])
    bands: List[Dict[str, Any]] = []
    for b in lc["dte_bands"] or []:
        lo, hi = int(b["min_dte"]), int(b["max_dte"])
        share = float(b.get("share", 1.0))
        if lo < 1 or hi < lo or share <= 0:
            raise ValueError(f"invalid DTE band {b}")
        bands.append({"min_dte": lo, "max_dte": hi, "share": share})
    lc["dte_bands"] = bands

    c["max_legs"] = max(1, c["max_legs"])
    for name in BUCKETS:
        b = c["buckets"][name]
        b["n_contracts"] = max(1, b["n_contracts"])
        if not 0 < b["delta"] <= 1:
            raise ValueError(f"{name}.delta must be in (0, 1]")
        if b["moneyness"] <= 0 or b["share"] < 0:
            raise ValueError(f"invalid bucket {name}")

    ex = cfg["execution"]
    ex["lag_days"] = max(0, int(ex["lag_days"]))
    ev = cfg["budget"]["expected_vintages"]
    cfg["budget"]["expected_vintages"] = None if ev in (None, "", 0) else float(ev)
    cfg["filters"]["liquidity_window"] = max(1, cfg["filters"]["liquidity_window"])
    cfg["output"]["stress_every_n_days"] = max(1, cfg["output"]["stress_every_n_days"])

    if cfg["compat"]["call_skew_mode"]:
        cfg["hedge"]["round_lots"] = False
        cfg["hedge"]["min_trade_unit"] = 0.0
        c["round_lots"] = False
    return cfg


def config_hash(cfg: Dict[str, Any]) -> str:
    # Keep hashes of the default mode equal to experiments saved before costs.mode existed.
    if cfg["costs"].get("mode", "default") == "default" and "mode" in cfg["costs"]:
        cfg = {**cfg, "costs": {k: v for k, v in cfg["costs"].items() if k != "mode"}}
    raw = json.dumps({"v": ENGINE_VERSION, "cfg": cfg}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def option_catalog() -> Dict[str, Any]:
    return {
        "universes": [{"key": k, **v} for k, v in UNIVERSES.items()],
        "strategies": [
            {"id": SKEWNESS_ID, "name": "HOM Skewness", "weights": list(SKEW_WEIGHTS)},
            {"id": KURTOSIS_ID, "name": "HOM Kurtosis", "weights": list(KURT_WEIGHTS)},
        ],
        "directions": ["long", "short"],
        "selection_modes": list(SELECTION_MODES),
        "sizing_modes": list(SIZING_MODES),
        "missing_strike_modes": list(MISSING_MODES),
        "execution_modes": list(EXECUTION_MODES),
        "cost_modes": [{"key": m, "label": COST_MODE_LABELS[m]} for m in COST_MODES],
        "buckets": list(BUCKETS),
        "weight_definitions": WEIGHT_DEFINITIONS,
        "engine_version": ENGINE_VERSION,
    }
