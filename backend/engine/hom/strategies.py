"""Four HOM strategy runners + cache fingerprint + preset resolution."""
from __future__ import annotations

from typing import Any, Dict, Optional

from engine.hom.backtest_core import HomBacktestEngine
from engine.hom.universe import (
    STRATEGY_IDS,
    normalize_inventory_mode,
    normalize_rebalance,
    normalize_universe,
    universe_cfg,
)

# Short Kurtosis presets
KURT_PRESETS: Dict[str, Dict[str, Any]] = {
    "S1": {
        "label": "Standard",
        "min_moneyness": 0.85,
        "max_moneyness": 1.15,
        "put_lev_cap": 15.0,
        "stress_cap": 5.0,
        "sigma_k": 2.5,
    },
    "S2": {
        "label": "Enhanced Carry",
        "min_moneyness": 0.90,
        "max_moneyness": 1.10,
        "put_lev_cap": 15.0,
        "stress_cap": 5.0,
        "sigma_k": 2.0,
    },
    "S3": {
        "label": "Conservative Funded",
        "min_moneyness": 0.90,
        "max_moneyness": 1.10,
        "put_lev_cap": 3.0,
        "stress_cap": 1.0,
        "sigma_k": 2.0,
    },
}

CORRIDOR_PRESETS: Dict[str, Dict[str, float]] = {
    "sym": {"lo": 0.975, "hi": 1.025, "label": "97.5-102.5"},
    "97.5-102.5": {"lo": 0.975, "hi": 1.025, "label": "97.5-102.5"},
    "down": {"lo": 0.95, "hi": 1.00, "label": "95-100"},
    "95-100": {"lo": 0.95, "hi": 1.00, "label": "95-100"},
    "95.0-100.0": {"lo": 0.95, "hi": 1.00, "label": "95-100"},
}

SHOCK_CHOICES = (0.15, 0.20, 0.30, 0.40)


def normalize_preset(preset: Optional[str], strategy_id: str) -> str:
    raw = str(preset or "").strip()
    if strategy_id == "qis_short_kurtosis":
        key = (raw or "S1").upper()
        if key not in KURT_PRESETS:
            raise ValueError(f"unknown kurt preset {preset!r}; choose {list(KURT_PRESETS)}")
        return key
    if strategy_id == "qis_kurt_corr_var_rv":
        key = (raw or "sym").lower().replace(" ", "")
        aliases = {
            "symmetric": "sym",
            "symm": "sym",
            "9751025": "sym",
            "downside": "down",
            "putleg": "down",
            "put-leg": "down",
        }
        key = aliases.get(key, key)
        if key not in CORRIDOR_PRESETS:
            # try label forms
            for k, v in CORRIDOR_PRESETS.items():
                if key == v["label"].lower().replace(" ", ""):
                    return k
            raise ValueError(
                f"unknown corridor preset {preset!r}; choose sym|down or 97.5-102.5|95-100"
            )
        return key
    if strategy_id == "qis_kurt_term_structure":
        key = (raw or "2M").upper().replace(" ", "")
        if key not in ("2M", "3M"):
            raise ValueError(f"unknown deferred tenor {preset!r}; choose 2M|3M")
        return key
    return raw or "default"


def resolve_depth_and_risk(
    strategy_id: str,
    preset: str,
    *,
    min_moneyness: Optional[float] = None,
    max_moneyness: Optional[float] = None,
    put_lev_cap: Optional[float] = None,
    stress_cap: Optional[float] = None,
    shock_pct: Optional[float] = None,
    corridor_preset: Optional[str] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "min_moneyness": 0.85,
        "max_moneyness": 1.15,
        "put_lev_cap": 15.0,
        "stress_cap": 5.0,
        "shock_pct": 0.20,
        "sigma_k": 2.5,
        "corridor_lo": 0.975,
        "corridor_hi": 1.025,
        "deferred_tenor": "2M",
        "preset": preset,
    }
    if strategy_id == "qis_long_skew":
        out.update({"min_moneyness": 0.85, "max_moneyness": 1.15, "put_lev_cap": 15.0, "stress_cap": 5.0})
    elif strategy_id == "qis_short_kurtosis":
        p = KURT_PRESETS[normalize_preset(preset, strategy_id)]
        out.update({k: p[k] for k in ("min_moneyness", "max_moneyness", "put_lev_cap", "stress_cap", "sigma_k")})
        out["preset"] = normalize_preset(preset, strategy_id)
    elif strategy_id == "qis_kurt_corr_var_rv":
        out.update({"min_moneyness": 0.85, "max_moneyness": 1.15, "put_lev_cap": 15.0, "stress_cap": 5.0})
        cp = normalize_preset(corridor_preset or preset, strategy_id)
        band = CORRIDOR_PRESETS[cp]
        out["corridor_lo"] = band["lo"]
        out["corridor_hi"] = band["hi"]
        out["preset"] = CORRIDOR_PRESETS[cp]["label"]
    elif strategy_id == "qis_kurt_term_structure":
        out.update({"min_moneyness": 0.85, "max_moneyness": 1.15, "put_lev_cap": 15.0, "stress_cap": 5.0})
        out["deferred_tenor"] = normalize_preset(preset, strategy_id)
        out["preset"] = out["deferred_tenor"]

    if min_moneyness is not None:
        out["min_moneyness"] = float(min_moneyness)
    if max_moneyness is not None:
        out["max_moneyness"] = float(max_moneyness)
    if put_lev_cap is not None:
        out["put_lev_cap"] = float(put_lev_cap)
    if stress_cap is not None:
        out["stress_cap"] = float(stress_cap)
    if shock_pct is not None:
        sp = abs(float(shock_pct))
        # accept 20 or 0.20
        if sp > 1.0:
            sp = sp / 100.0
        out["shock_pct"] = sp
    return out


def resolve_min_mid_tick(
    universe: str,
    strategy_id: str,
    preset: str,
    min_mid_tick: Optional[float] = None,
) -> float:
    """Default 2 ticks (S1 / Long Skew / Kurt TS / Kurt-Corr); S2/S3 use 4 ticks."""
    if min_mid_tick is not None:
        return float(min_mid_tick)
    tick = float(universe_cfg(universe).get("tick_size") or 0.2)
    if strategy_id == "qis_short_kurtosis":
        p = normalize_preset(preset, strategy_id)
        if p in ("S2", "S3"):
            return 4.0 * tick
    return 2.0 * tick


def hom_cache_sig(
    strategy_id: str,
    *,
    universe: str,
    rebalance: str,
    preset: str,
    put_lev_cap: float,
    stress_cap: float,
    shock_pct: float,
    min_moneyness: float,
    max_moneyness: float,
    inventory_mode: str = "overlapping",
    deferred_tenor: str = "2M",
    n_roll: int = 1,
    vintage_frac: Optional[float] = None,
    option_fee_pct: float = 0.0,
    option_slippage_pct: float = 0.0,
    min_mid_tick: float = 0.2,
) -> str:
    u = normalize_universe(universe)
    rb = normalize_rebalance(rebalance)
    inv = normalize_inventory_mode(inventory_mode, rebalance=rb)
    sp = abs(float(shock_pct))
    if sp > 1.0:
        sp /= 100.0
    vf = "auto" if vintage_frac is None else f"{float(vintage_frac):.4f}"
    of = round(float(option_fee_pct), 6)
    os_ = round(float(option_slippage_pct), 6)
    mt = round(float(min_mid_tick), 6)
    return (
        f"hom|{strategy_id}|u{u}|rb{rb}|p{preset}|"
        f"m{min_moneyness:.2f}-{max_moneyness:.2f}|"
        f"L{put_lev_cap:.1f}|S{stress_cap:.1f}|sh{sp:.2f}|"
        f"inv{inv}|def{deferred_tenor}|nr{int(n_roll)}|vf{vf}|"
        f"of{of:g}|os{os_:g}|mt{mt:g}|mathv2"
    )


def _builder_name(strategy_id: str) -> str:
    return {
        "qis_long_skew": "long_skew",
        "qis_short_kurtosis": "short_kurt",
        "qis_kurt_corr_var_rv": "kurt_corr",
        "qis_kurt_term_structure": "kurt_ts",
    }[strategy_id]


def run_hom(
    strategy_id: str,
    *,
    universe: str = "300",
    rebalance: str = "daily",
    preset: str = "S1",
    inventory_mode: Optional[str] = None,
    deferred_tenor: Optional[str] = None,
    vintage_frac: Optional[float] = None,
    initial_nav: float = 100_000_000.0,
    n_roll: int = 1,
    dte_min: int = 10,
    dte_max: int = 38,
    deferred_dte_min: int = 40,
    deferred_dte_max: int = 95,
    min_moneyness: Optional[float] = None,
    max_moneyness: Optional[float] = None,
    depth_mode: str = "moneyness",
    sigma_k: Optional[float] = None,
    min_mid_tick: Optional[float] = None,
    put_lev_cap: Optional[float] = None,
    stress_cap: Optional[float] = None,
    shock_pct: Optional[float] = None,
    option_fee_pct: float = 0.0,
    option_slippage_pct: float = 0.0,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    corridor_preset: Optional[str] = None,
    **_kwargs: Any,
) -> Dict[str, Any]:
    if strategy_id not in STRATEGY_IDS:
        raise ValueError(f"unknown HOM strategy {strategy_id!r}; choose {STRATEGY_IDS}")

    rb = normalize_rebalance(rebalance)
    inv = normalize_inventory_mode(inventory_mode, rebalance=rb)

    resolved = resolve_depth_and_risk(
        strategy_id,
        preset,
        min_moneyness=min_moneyness,
        max_moneyness=max_moneyness,
        put_lev_cap=put_lev_cap,
        stress_cap=stress_cap,
        shock_pct=shock_pct,
        corridor_preset=corridor_preset,
    )
    def_tenor = deferred_tenor or resolved.get("deferred_tenor") or "2M"
    tick_floor = resolve_min_mid_tick(universe, strategy_id, preset, min_mid_tick)
    if strategy_id == "qis_kurt_term_structure":
        # Map 2M/3M to deferred DTE window preference (still within [40,95])
        if str(def_tenor).upper() == "3M":
            deferred_dte_min = max(deferred_dte_min, 55)
            deferred_dte_max = min(deferred_dte_max, 95)
        else:
            deferred_dte_min = max(40, deferred_dte_min)
            deferred_dte_max = min(70, deferred_dte_max) if deferred_dte_max >= 70 else deferred_dte_max

    sig = hom_cache_sig(
        strategy_id,
        universe=universe,
        rebalance=rb,
        preset=str(resolved["preset"]),
        put_lev_cap=float(resolved["put_lev_cap"]),
        stress_cap=float(resolved["stress_cap"]),
        shock_pct=float(resolved["shock_pct"]),
        min_moneyness=float(resolved["min_moneyness"]),
        max_moneyness=float(resolved["max_moneyness"]),
        inventory_mode=inv,
        deferred_tenor=str(def_tenor),
        n_roll=n_roll,
        vintage_frac=vintage_frac,
        option_fee_pct=option_fee_pct,
        option_slippage_pct=option_slippage_pct,
        min_mid_tick=tick_floor,
    )

    eng = HomBacktestEngine(
        strategy_id=strategy_id,
        universe=universe,
        rebalance=rb,
        initial_nav=initial_nav,
        n_roll=n_roll,
        dte_min=dte_min,
        dte_max=dte_max,
        deferred_dte_min=deferred_dte_min,
        deferred_dte_max=deferred_dte_max,
        min_moneyness=float(resolved["min_moneyness"]),
        max_moneyness=float(resolved["max_moneyness"]),
        depth_mode=depth_mode,
        sigma_k=float(sigma_k if sigma_k is not None else resolved.get("sigma_k", 2.5)),
        min_mid_tick=tick_floor,
        put_lev_cap=float(resolved["put_lev_cap"]),
        stress_cap=float(resolved["stress_cap"]),
        shock_pct=float(resolved["shock_pct"]),
        option_fee_pct=option_fee_pct,
        option_slippage_pct=option_slippage_pct,
        start_date=start_date,
        end_date=end_date,
        corridor_lo=float(resolved["corridor_lo"]),
        corridor_hi=float(resolved["corridor_hi"]),
        inventory_mode=inv,
        vintage_frac=vintage_frac,
        deferred_tenor=str(def_tenor),
        preset=str(resolved["preset"]),
        builder_name=_builder_name(strategy_id),
        cache_sig=sig,
    )
    return eng.run()


def run_long_skew(**kwargs: Any) -> Dict[str, Any]:
    return run_hom("qis_long_skew", **kwargs)


def run_short_kurtosis(**kwargs: Any) -> Dict[str, Any]:
    return run_hom("qis_short_kurtosis", **kwargs)


def run_kurt_corr_var_rv(**kwargs: Any) -> Dict[str, Any]:
    return run_hom("qis_kurt_corr_var_rv", **kwargs)


def run_kurt_term_structure(**kwargs: Any) -> Dict[str, Any]:
    return run_hom("qis_kurt_term_structure", **kwargs)
