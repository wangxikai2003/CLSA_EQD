"""Universe defaults and CITIC preferred-profile presets (1~5)."""
from __future__ import annotations

from typing import Any, Dict

ANN = 252.0

# Elasticity ladder: #1 highest Sharpe / lowest MDD style → #5 most elastic.
CITIC_PRESETS: Dict[int, Dict[str, float]] = {
    1: {
        "max_weight": 1.20,
        "lock_threshold": 0.030,
        "sigma_min": 0.10,
        "sigma_max": 0.25,
        "q_min": 0.00,
        "q_max": 0.15,
        "upper_cap": 1.03,
        "lower_floor": 0.75,
        "daily_rebalance_cap": 0.10,
    },
    2: {
        "max_weight": 1.35,
        "lock_threshold": 0.020,
        "sigma_min": 0.10,
        "sigma_max": 0.28,
        "q_min": 0.00,
        "q_max": 0.15,
        "upper_cap": 1.03,
        "lower_floor": 0.72,
        "daily_rebalance_cap": 0.10,
    },
    3: {
        "max_weight": 1.50,
        "lock_threshold": 0.015,
        "sigma_min": 0.10,
        "sigma_max": 0.30,
        "q_min": 0.00,
        "q_max": 0.15,
        "upper_cap": 1.03,
        "lower_floor": 0.70,
        "daily_rebalance_cap": 0.10,
    },
    4: {
        "max_weight": 1.60,
        "lock_threshold": 0.010,
        "sigma_min": 0.10,
        "sigma_max": 0.32,
        "q_min": 0.00,
        "q_max": 0.15,
        "upper_cap": 1.03,
        "lower_floor": 0.68,
        "daily_rebalance_cap": 0.10,
    },
    5: {
        "max_weight": 1.70,
        "lock_threshold": 0.005,
        "sigma_min": 0.10,
        "sigma_max": 0.35,
        "q_min": 0.00,
        "q_max": 0.15,
        "upper_cap": 1.03,
        "lower_floor": 0.65,
        "daily_rebalance_cap": 0.10,
    },
}

CITIC_DEFAULTS: Dict[str, Any] = {
    "n_tranches": 10,
    "launch_gap_days": 2,
    "tenor_years": 2.0,
    "cooldown_days": 2,
    "rv_window": 126,
    "margin_rate": 0.20,
    "futures_fee_pct": 0.0005,
    "mgmt_fee_pa": 0.01,
    "preset": 1,
    "compare_presets": True,
}

MERQUBE_DEFAULTS: Dict[str, Any] = {
    "vol_target": None,  # filled by market
    "max_exposure": None,
    "deduction_pa": 0.06,
    "roll_start_dtd": 6,
    "roll_days": 5,
    "roll_fraction": 0.20,
    "tenor_years": 5.0,
    "lockup_years": 1.0,
    "ko_barrier": 1.00,
    "coupon_barrier": 0.60,
    "ki_barrier": 0.60,
    "obs_freq": "monthly",  # or "annual" for JPM-style
    "trs_spread_bps": 10.0,
    "etf_fee_pa": 0.0074,
    "n_paths_coupon": 1000,
}

UNIVERSES: Dict[str, Dict[str, Any]] = {
    "CN-300": {
        "key": "CN-300",
        "market": "CN",
        "label": "CSI 300 + IF",
        "spot_code": "000300.SH",
        "fut_root": "IF",
        "opt_product": "IO",
        "db": "cffex",
        "synthetic": False,
        "quarter_months": (3, 6, 9, 12),
        "citic_vol_target_hint": 0.30,
        "merqube_vol_target": 0.30,
        "merqube_max_exposure": 3.0,
    },
    "CN-500": {
        "key": "CN-500",
        "market": "CN",
        "label": "CSI 500 + IC",
        "spot_code": "000905.SH",
        "fut_root": "IC",
        "opt_product": "MO",  # try MO panel first; adapter also probes IC product / IO
        "db": "cffex",
        # Prefer real IC + 000905; adapter falls back to half-synth / full synth
        "synthetic": False,
        "anchor": "CN-300",
        "allow_synth_fallback": True,
        "quarter_months": (3, 6, 9, 12),
        "citic_vol_target_hint": 0.30,
        "merqube_vol_target": 0.30,
        "merqube_max_exposure": 3.0,
    },
    "US-ES": {
        "key": "US-ES",
        "market": "US",
        "label": "SPX / ES",
        "spot_code": "SPX",
        "fut_root": "ES",
        "opt_product": "ES",
        "db": "commodity",
        "synthetic": False,
        "quarter_months": (3, 6, 9, 12),
        "citic_vol_target_hint": 0.30,
        "merqube_vol_target": 0.35,
        "merqube_max_exposure": 5.0,
    },
    "US-NQ": {
        "key": "US-NQ",
        "market": "US",
        "label": "NDX / NQ (synth)",
        "spot_code": "NDX",
        "fut_root": "NQ",
        "opt_product": "ES",
        "db": "commodity",
        "synthetic": True,
        "anchor": "US-ES",
        "quarter_months": (3, 6, 9, 12),
        "citic_vol_target_hint": 0.32,
        "merqube_vol_target": 0.35,
        "merqube_max_exposure": 5.0,
    },
}


def resolve_universe(market: str, universe: str | None) -> Dict[str, Any]:
    m = (market or "CN").upper()
    u = (universe or "").strip()
    if u in UNIVERSES:
        meta = dict(UNIVERSES[u])
        if meta["market"] != m and u:
            # honour explicit universe key
            return meta
        return meta
    aliases = {
        ("CN", ""): "CN-300",
        ("CN", "300"): "CN-300",
        ("CN", "000300"): "CN-300",
        ("CN", "000300.SH"): "CN-300",
        ("CN", "IF"): "CN-300",
        ("CN", "500"): "CN-500",
        ("CN", "000905"): "CN-500",
        ("CN", "000905.SH"): "CN-500",
        ("CN", "IC"): "CN-500",
        ("US", ""): "US-ES",
        ("US", "SPX"): "US-ES",
        ("US", "ES"): "US-ES",
        ("US", "NDX"): "US-NQ",
        ("US", "NQ"): "US-NQ",
    }
    key = aliases.get((m, u.upper() if u else ""), "CN-300" if m == "CN" else "US-ES")
    return dict(UNIVERSES[key])


def merge_citic_params(raw: Dict[str, Any] | None, market: str = "CN") -> Dict[str, Any]:
    out = dict(CITIC_DEFAULTS)
    if raw:
        out.update({k: v for k, v in raw.items() if v is not None})
    preset_id = int(out.get("preset", 1))
    preset_id = min(5, max(1, preset_id))
    base = dict(CITIC_PRESETS[preset_id])
    # US: allow negative repo/basis
    if (market or "CN").upper() == "US":
        base["q_min"] = float(out.get("q_min", -0.05))
    for k, v in base.items():
        if k not in out or out[k] is None:
            out[k] = v
        # allow explicit overrides on preset fields
        if raw and k in raw and raw[k] is not None:
            out[k] = raw[k]
    out["preset"] = preset_id
    return out


def merge_merqube_params(raw: Dict[str, Any] | None, uni: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(MERQUBE_DEFAULTS)
    out["vol_target"] = float(uni.get("merqube_vol_target", 0.35))
    out["max_exposure"] = float(uni.get("merqube_max_exposure", 5.0))
    if raw:
        out.update({k: v for k, v in raw.items() if v is not None})
    return out
