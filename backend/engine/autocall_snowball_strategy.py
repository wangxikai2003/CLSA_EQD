"""Public QIS entry for Autocallable Snowball (CITIC + MerQube/CAIE)."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional

from engine.autocall_snowball.citic import inspect_citic_date, run_citic
from engine.autocall_snowball.merqube import inspect_merqube_date, run_merqube
from engine.autocall_snowball.presets import resolve_universe

STRATEGY_IDS = ("autocall_snowball_citic", "autocall_snowball_merqube")
CACHE_SIDE = "autocall"
CACHE_SPREAD = "snowball"


def strategy_id_for(strategy_type: str) -> str:
    t = (strategy_type or "citic").strip().lower()
    if t in ("merqube", "merqube_caie", "caie", "mq"):
        return "autocall_snowball_merqube"
    return "autocall_snowball_citic"


def cache_tenor_for(market: str, universe: Optional[str]) -> str:
    uni = resolve_universe(market, universe)
    return f"{uni['market']}-{uni['fut_root']}"


def autocall_cache_sig(
    strategy_type: str,
    market: str,
    universe: Optional[str],
    params: Optional[Dict[str, Any]] = None,
) -> str:
    payload = {
        "t": strategy_id_for(strategy_type),
        "m": (market or "CN").upper(),
        "u": resolve_universe(market, universe)["key"],
        "p": params or {},
    }
    raw = json.dumps(payload, sort_keys=True, default=str)
    return "ac_" + hashlib.sha1(raw.encode()).hexdigest()[:24]


def _strip_private(payload: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    return out


def _json_safe(obj: Any) -> Any:
    """Coerce numpy scalars / bools so qis_results_store json.dumps succeeds."""
    try:
        import numpy as np
    except Exception:  # pragma: no cover
        np = None  # type: ignore

    # bool before int (bool is an int subclass)
    if obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, bool):
        return bool(obj)
    if np is not None:
        if isinstance(obj, np.generic):
            if isinstance(obj, np.bool_):
                return bool(obj)
            if isinstance(obj, np.integer):
                return int(obj)
            if isinstance(obj, np.floating):
                v = float(obj)
                if v != v or v in (float("inf"), float("-inf")):
                    return None
                return v
            return obj.item()
        if isinstance(obj, np.ndarray):
            return [_json_safe(x) for x in obj.tolist()]
    if isinstance(obj, (int, float)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if hasattr(obj, "__dict__") and not isinstance(obj, type):
        return str(obj)
    return obj


def run_autocall_snowball(
    *,
    strategy_type: str = "citic",
    market: str = "CN",
    universe: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    sid = strategy_id_for(strategy_type)
    if sid == "autocall_snowball_merqube":
        payload = run_merqube(market=market, universe=universe, start=start, end=end, params=params)
    else:
        payload = run_citic(market=market, universe=universe, start=start, end=end, params=params)
    return _json_safe(_strip_private(payload))


def inspect_autocall_date(
    *,
    strategy_type: str = "citic",
    market: str = "CN",
    universe: Optional[str] = None,
    date: str,
    start: Optional[str] = None,
    end: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    sid = strategy_id_for(strategy_type)
    if sid == "autocall_snowball_merqube":
        out = inspect_merqube_date(
            market=market, universe=universe, date=date, start=start, end=end, params=params
        )
    else:
        out = inspect_citic_date(
            market=market, universe=universe, date=date, start=start, end=end, params=params
        )
    return _json_safe(out)
