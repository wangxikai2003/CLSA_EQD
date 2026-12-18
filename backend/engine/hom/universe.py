"""HOM universe registry — domestic CN subset of Vol RV universes."""
from __future__ import annotations

from typing import Any, Dict, Optional

from engine.csi300_vol_rv_strategy import VOL_RV_UNIVERSES, normalize_universe as _vrv_norm

HOM_UNIVERSE_KEYS = ("300", "50", "1000", "AU", "SC")

_HOM_TICK_SIZE = {
    "300": 0.2,
    "50": 0.2,
    "1000": 0.2,
    "AU": 0.02,
    "SC": 0.05,
}

HOM_UNIVERSES: Dict[str, Dict[str, Any]] = {
    k: {**dict(VOL_RV_UNIVERSES[k]), "tick_size": float(_HOM_TICK_SIZE[k])}
    for k in HOM_UNIVERSE_KEYS
}

STRATEGY_IDS = (
    "qis_long_skew",
    "qis_short_kurtosis",
    "qis_kurt_corr_var_rv",
    "qis_kurt_term_structure",
)

STRATEGY_NAMES = {
    "qis_long_skew": "Long Skew",
    "qis_short_kurtosis": "Short Kurtosis",
    "qis_kurt_corr_var_rv": "Kurtosis vs Corridor Var RV",
    "qis_kurt_term_structure": "Kurtosis Term Structure",
}

# Cache PK sentinels (mirror Vol RV CACHE_SIDE / CACHE_SPREAD pattern).
CACHE_SIDE = "hom"
CACHE_SPREAD = "moment"

REBALANCE_N = {
    "daily": 1,
    "weekly": 5,
    "biweekly": 10,
    "bi-weekly": 10,
    "monthly": 21,
}

INVENTORY_MODES = ("overlapping", "periodic", "ladder")


def normalize_universe(universe: Optional[str] = None) -> str:
    key = _vrv_norm(universe or "300")
    if key not in HOM_UNIVERSES:
        raise ValueError(
            f"HOM universe {universe!r} not supported; choose {list(HOM_UNIVERSES)}"
        )
    return key


def universe_cfg(universe: Optional[str] = None) -> Dict[str, Any]:
    return HOM_UNIVERSES[normalize_universe(universe)]


def cache_tenor_for(universe: Optional[str] = None) -> str:
    return str(universe_cfg(universe)["cache_tenor"])


def normalize_rebalance(rebalance: Optional[str] = None) -> str:
    key = str(rebalance or "daily").strip().lower().replace("_", "").replace(" ", "")
    aliases = {
        "d": "daily",
        "day": "daily",
        "daily": "daily",
        "w": "weekly",
        "week": "weekly",
        "weekly": "weekly",
        "biweekly": "biweekly",
        "bi-weekly": "biweekly",
        "bw": "biweekly",
        "m": "monthly",
        "month": "monthly",
        "monthly": "monthly",
    }
    out = aliases.get(key, key)
    if out not in ("daily", "weekly", "biweekly", "monthly"):
        raise ValueError(
            f"unknown rebalance {rebalance!r}; choose daily|weekly|biweekly|monthly"
        )
    return out


def rebalance_every_n(rebalance: Optional[str] = None) -> int:
    return int(REBALANCE_N[normalize_rebalance(rebalance)])


def normalize_inventory_mode(
    inventory_mode: Optional[str] = None,
    *,
    rebalance: Optional[str] = None,
) -> str:
    """Vol-RV-like daily books default to overlapping; ladder is Kurt-TS only."""
    raw = str(inventory_mode or "").strip().lower().replace("-", "").replace("_", "")
    aliases = {
        "": "",
        "overlap": "overlapping",
        "overlapping": "overlapping",
        "daily": "overlapping",
        "volrv": "overlapping",
        "rolling": "overlapping",
        "periodic": "periodic",
        "replace": "periodic",
        "single": "periodic",
        "ladder": "ladder",
    }
    if raw in aliases and aliases[raw]:
        out = aliases[raw]
    elif not raw:
        # Default inventory follows rebalance cadence.
        rb = normalize_rebalance(rebalance) if rebalance else "daily"
        out = "overlapping" if rb == "daily" else "periodic"
    else:
        out = raw
    if out not in INVENTORY_MODES:
        raise ValueError(
            f"unknown inventory_mode {inventory_mode!r}; choose overlapping|periodic|ladder"
        )
    return out
