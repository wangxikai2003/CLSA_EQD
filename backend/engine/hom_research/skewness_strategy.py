"""HOM Skewness: long sells the put wing and buys the call wing."""
from __future__ import annotations

from engine.hom_research import SKEWNESS_ID
from engine.hom_research.config import SKEW_WEIGHTS
from engine.hom_research.construction import StrategySpec

SPEC = StrategySpec(
    strategy_id=SKEWNESS_ID,
    name="HOM Skewness",
    short_name="skew",
    order=3,
    long_signs={"put": -1.0, "call": 1.0, "atm": 1.0},
    weight_methods=SKEW_WEIGHTS,
)


def run(overrides=None, market=None, **kwargs):
    from engine.hom_research.backtest import run_experiment
    from engine.hom_research.config import build_config

    return run_experiment(build_config(SKEWNESS_ID, overrides), market=market, **kwargs)
