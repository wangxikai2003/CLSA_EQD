"""Default research configuration for HOM Kurtosis."""
from __future__ import annotations

from typing import Any, Dict

from engine.hom_research import KURTOSIS_ID
from engine.hom_research.config import base_config, bucket


def default_config() -> Dict[str, Any]:
    cfg = base_config()
    cfg["strategy_id"] = KURTOSIS_ID
    cfg["direction"] = "short"
    c = cfg["construction"]
    c["weight_method"] = "vega_normalized"
    # strategy: the optional ATM hedge leg takes the opposite side of the tails.
    c["atm_direction"] = "strategy"
    c["buckets"] = {
        "deep_otm_put": bucket(True, 0.10, 0.90),
        "otm_put": bucket(True, 0.20, 0.94),
        "atm": bucket(False, 0.50, 1.00, share=0.5),
        "otm_call": bucket(True, 0.20, 1.06),
        "deep_otm_call": bucket(True, 0.10, 1.10),
    }
    cfg["budget"]["vega_budget_frac"] = 0.0010
    cfg["budget"]["moment_budget_frac"] = 0.0002
    cfg["budget"]["notional_budget_frac"] = 1.5
    return cfg
