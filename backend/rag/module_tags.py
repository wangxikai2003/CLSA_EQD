"""Map source paths to frontend module tags."""
from __future__ import annotations

from pathlib import PurePosixPath


MODULE_TAGS = (
    "qis",
    "exotic_pricer",
    "vol_surface",
    "greeks",
    "correlation",
    "event_driven",
    "vol_spread",
    "general",
)

_RULES: tuple[tuple[str, str], ...] = (
    ("engine/hom", "qis"),
    ("engine/calendar_vol", "qis"),
    ("engine/csi300_vol_rv", "qis"),
    ("engine/regime", "qis"),
    ("engine/cross_calendar", "qis"),
    ("api/v1/qis", "qis"),
    ("models/jwsvi", "vol_surface"),
    ("models/local_vol", "vol_surface"),
    ("models/svi", "vol_surface"),
    ("api/v1/calibration", "vol_surface"),
    ("engine/greeks_term_structure", "greeks"),
    ("engine/greeks", "greeks"),
    ("products/", "exotic_pricer"),
    ("engine/vectorized", "exotic_pricer"),
    ("api/v1/exotic", "exotic_pricer"),
    ("api/v1/pricing", "exotic_pricer"),
    ("engine/implied_corr", "correlation"),
    ("api/v1/correlation", "correlation"),
    ("research/correlation", "correlation"),
    ("research/earnings", "event_driven"),
    ("api/v1/vol_spread", "vol_spread"),
    ("engine/vol_spread", "vol_spread"),
)


def module_tag_for_path(source_path: str) -> str:
    """Return a stable module_tag for a repo-relative path."""
    p = str(PurePosixPath(source_path.replace("\\", "/"))).lstrip("./")
    low = p.lower()
    for needle, tag in _RULES:
        if needle in low:
            return tag
    if "/docs/" in f"/{low}" or low.startswith("docs/"):
        if "qis" in low or "calendar" in low or "hom" in low:
            return "qis"
        if "corr" in low:
            return "correlation"
        if "earnings" in low or "event" in low:
            return "event_driven"
        if "spread" in low:
            return "vol_spread"
        if "greeks" in low:
            return "greeks"
        if "svi" in low or "surface" in low or "local" in low:
            return "vol_surface"
        return "general"
    if low.startswith("backend/engine/") or "/engine/" in low:
        return "qis"
    if low.startswith("backend/models/") or "/models/" in low:
        return "vol_surface"
    return "general"
