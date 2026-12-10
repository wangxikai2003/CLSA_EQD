"""Public QIS entry for 腾波慧盈."""
from __future__ import annotations

from typing import Any, Dict, Optional

from engine.tengbo_huiying.presets import STRATEGY_ID, merge_params
from engine.tengbo_huiying.strategy import cache_sig, run_tengbo_huiying

STRATEGY_IDS = (STRATEGY_ID,)
CACHE_SIDE = "tengbo"
CACHE_SPREAD = "huiying"


def tengbo_cache_sig(params: Optional[Dict[str, Any]] = None) -> str:
    return cache_sig(merge_params(params))


def run_tengbo(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return run_tengbo_huiying(params)
