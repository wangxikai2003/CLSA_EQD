"""Defaults mirroring 腾波慧盈产品模拟 notebook."""
from __future__ import annotations

from typing import Any, Dict, List

ANN = 245.0

STRATEGY_ID = "tengbo_huiying"
STRATEGY_NAME = "腾波慧盈"
FAMILY = "tengbo_huiying"

# Sleeve A = CSI300 / IF; sleeve B = CSI1000 / IM (notebook post-IM-list variant).
# CSI500 / IC is not in local cffex DB; UI exposes 1000 as primary.
VARIANTS = {
    "300_1000": {
        "label": "沪深300 + 中证1000",
        "legs": [
            {
                "key": "if",
                "spot_code": "000300.SH",
                "opt_product": "IO",
                "fut_root": "IF",
                "multiplier": 300.0,
                "margin": 0.12,
                "jc_ratio": [0.2, 0.04, 0.04, 0.04, 0.04, 0.04],
            },
            {
                "key": "im",
                "spot_code": "000852.SH",
                "opt_product": "MO",
                "fut_root": "IM",
                "multiplier": 200.0,
                "margin": 0.12,
                "jc_ratio": [0.2, 0.04, 0.04, 0.04, 0.04, 0.04],
            },
        ],
        "option": {
            "spot_code": "000852.SH",
            "opt_product": "MO",
            "multiplier": 100.0,
            "fut_leg": "im",
        },
    },
}


DEFAULTS: Dict[str, Any] = {
    "variant": "300_1000",
    "mode": "cohort",  # cohort | book — cohort is default for fast first paint
    "begin_cash": 50_000_000.0,
    "mmf_rate": 0.02,
    "fee_pa": 0.01,
    "take_profit_pa": 0.06,
    "enable_take_profit": True,
    "enable_option": True,
    "tenure_days": int(245 * 5),
    "roll_early_days": 3,
    "ma_days": 3,
    "early_entry_bar": -0.05,
    "opt_ma": 8,
    "opt_higher_days": 3,
    "opt_otm": 0.05,
    "opt_loss_bar": -0.025,
    "opt_exit_dte": 5,
    "opt_min_dte": 15,
    "opt_time_rank": 1,
    "book_launch_step": 63,  # ~quarterly launches keep book mode under gateway budget
    "book_max_cohorts": 8,
    "start": None,
    "end": None,
}


def merge_params(raw: Dict[str, Any] | None) -> Dict[str, Any]:
    p = dict(DEFAULTS)
    if raw:
        for k, v in raw.items():
            if v is None:
                continue
            p[k] = v
    variant = str(p.get("variant") or "300_1000")
    if variant not in VARIANTS:
        variant = "300_1000"
    p["variant"] = variant
    mode = str(p.get("mode") or "book").lower()
    p["mode"] = "cohort" if mode == "cohort" else "book"
    p["enable_take_profit"] = bool(p.get("enable_take_profit", True))
    p["enable_option"] = bool(p.get("enable_option", True))
    return p


def variant_legs(variant: str) -> List[Dict[str, Any]]:
    return list(VARIANTS.get(variant, VARIANTS["300_1000"])["legs"])


def variant_option(variant: str) -> Dict[str, Any]:
    return dict(VARIANTS.get(variant, VARIANTS["300_1000"])["option"])
