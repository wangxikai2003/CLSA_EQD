"""Default research configuration for HOM Skewness."""
from __future__ import annotations

from typing import Any, Dict

from engine.hom_research import SKEWNESS_ID
from engine.hom_research.config import base_config, bucket


def default_config() -> Dict[str, Any]:
    cfg = base_config()
    cfg["strategy_id"] = SKEWNESS_ID
    cfg["direction"] = "long"
    c = cfg["construction"]
    c["weight_method"] = "vega_normalized"
    c["atm_direction"] = "long"
    c["buckets"] = {
        "deep_otm_put": bucket(True, 0.15, 0.92),
        "otm_put": bucket(True, 0.25, 0.95),
        "atm": bucket(False, 0.50, 1.00, share=0.25),
        "otm_call": bucket(True, 0.25, 1.05),
        "deep_otm_call": bucket(True, 0.15, 1.08),
    }
    cfg["budget"]["vega_budget_frac"] = 0.0020
    cfg["budget"]["moment_budget_frac"] = 0.0014
    cfg["budget"]["notional_budget_frac"] = 2.5
    cfg["budget"]["bucket_risk_budget_frac"] = 0.18
    return cfg
