"""Deterministic QIS hot-cache key generation."""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Mapping, Optional

# UI / display-only knobs that must not affect cache identity.
_UI_ONLY_KEYS = frozenset(
    {
        "chart_zoom",
        "display_flags",
        "zoom",
        "ui_theme",
        "ui_locale",
        "show_markers",
        "show_legend",
        "selected_tab",
        "drawer_open",
    }
)
_UI_KEY_PREFIXES = ("ui_", "display_", "_")


def _is_ui_key(key: str) -> bool:
    k = str(key)
    if k in _UI_ONLY_KEYS:
        return True
    return any(k.startswith(p) for p in _UI_KEY_PREFIXES)


def _normalize_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return canonicalize_params(dict(value))
    if isinstance(value, (list, tuple)):
        return [_normalize_value(v) for v in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(float(value), 6)
    if isinstance(value, str):
        return value
    # numpy / Decimal etc.
    try:
        if hasattr(value, "item"):
            return _normalize_value(value.item())
    except Exception:
        pass
    return str(value)


def canonicalize_params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Recursively sort keys, round floats to 6 dp, strip UI-only fields."""
    if not params:
        return {}
    out: dict[str, Any] = {}
    for key in sorted(params.keys(), key=lambda x: str(x)):
        if _is_ui_key(str(key)):
            continue
        out[str(key)] = _normalize_value(params[key])
    return out


def canonical_params_json(params: Mapping[str, Any] | None) -> str:
    return json.dumps(canonicalize_params(params), ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def make_cache_key(
    params: Mapping[str, Any] | None,
    data_watermark: str,
    engine_version: str,
) -> str:
    """sha256(canonical_params_json:data_watermark:ENGINE_VERSION) → 64 hex chars."""
    blob = f"{canonical_params_json(params)}:{data_watermark}:{engine_version}"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def strategy_params_from_dims(
    *,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    extra: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Map legacy composite SQLite PK dims into canonical params_json."""
    params: dict[str, Any] = {
        "strategy_id": strategy_id,
        "z_window": int(z_window),
        "initial_nav": float(initial_nav),
        "tenor_pair": str(tenor_pair),
        "side_mode": str(side_mode),
        "spread_mode": str(spread_mode),
        "signal_mode": str(signal_mode),
    }
    if extra:
        for k, v in extra.items():
            if k not in params:
                params[k] = v
    return params


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def compute_data_watermark(
    *,
    latest_trade_date: Optional[str] = None,
    fallback_source_key: Optional[str] = None,
) -> str:
    """Prefer latest trade_date; else legacy mtime source_key; else 'unknown'."""
    if latest_trade_date:
        s = str(latest_trade_date).strip()[:10]
        if _DATE_RE.match(s):
            return s
    if fallback_source_key:
        # Truncate to fit VARCHAR(128) while remaining stable.
        return str(fallback_source_key)[:128]
    return "unknown"


def universe_code_from_strategy(strategy_id: str) -> str:
    sid = str(strategy_id or "")
    for code in ("1000", "300", "50", "AU", "SC", "GC", "CL", "ES"):
        if code.lower() in sid.lower() or sid.endswith(f"_{code}") or f"_{code}_" in sid:
            return code
    sid_u = sid.upper()
    for code in ("LCO", "NQ", "TU", "FV", "TY", "CU", "RB", "HC", "JM", "M", "I", "J"):
        token = f"_{code}"
        if sid_u.endswith(token) or f"{token}_" in sid_u or sid_u == code:
            return code
    if "basket" in sid:
        return "basket"
    if "carry" in sid:
        return "cross"
    return "default"
