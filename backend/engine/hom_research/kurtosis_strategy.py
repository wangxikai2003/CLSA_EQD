"""HOM Kurtosis: long buys both tails; the optional ATM leg is opposite."""
from __future__ import annotations

from engine.hom_research import KURTOSIS_ID
from engine.hom_research.config import KURT_WEIGHTS
from engine.hom_research.construction import StrategySpec

SPEC = StrategySpec(
    strategy_id=KURTOSIS_ID,
    name="HOM Kurtosis",
    short_name="kurt",
    order=4,
    long_signs={"put": 1.0, "call": 1.0, "atm": -1.0},
    weight_methods=KURT_WEIGHTS,
)


def run(overrides=None, market=None, **kwargs):
    from engine.hom_research.backtest import run_experiment
    from engine.hom_research.config import build_config

    return run_experiment(build_config(KURTOSIS_ID, overrides), market=market, **kwargs)
