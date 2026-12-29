"""Resolve CMDS OPRA US equity option parquet (local or GCS research/).

Never bake these into the Cloud Run image — download on demand into LOCAL_CACHE_DIR.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]  # CLSA_EQD
REPO = ROOT.parent

# GCS object key under GCS_MARKET_PREFIX (production: clsa-eqd-data/)
RESEARCH_OPRA_PREFIX = "research/opra/"


def _extra_research_dirs() -> list[Path]:
    out: list[Path] = []
    env = (os.environ.get("US_OPRA_DATA_DIR") or "").strip()
    if env:
        out.append(Path(env))
    # Optional sibling research tree next to vol_trading/
    sibling = REPO.parent / "课题：correlation" / "data"
    if sibling.is_dir():
        out.append(sibling)
    return out

UNIVERSES = {
    "ndx30": {
        "id": "ndx30",
        "label": "NDX Top-30 equities",
        "eod": "us_equity_option_eod_ndx30.parquet",
        "meta": "us_equity_option_meta_ndx30.parquet",
    },
    "us_index": {
        "id": "us_index",
        "label": "US cash index (.SPX / .NDX)",
        "eod": "us_equity_option_eod_us_index.parquet",
        "meta": "us_equity_option_meta_us_index.parquet",
    },
    # Available on GCS but not first-slice default
    "spdr11": {
        "id": "spdr11",
        "label": "SPDR 11 sector ETFs",
        "eod": "us_equity_option_eod_spdr11.parquet",
        "meta": "us_equity_option_meta_spdr11.parquet",
    },
}

DEFAULT_UNIVERSES = ("ndx30", "us_index")


def _local_candidates(filename: str) -> list[Path]:
    live = Path(os.environ.get("LIVE_DATA_DIR", "/tmp/clsa_live_data"))
    cands = [
        live / "research" / "opra" / filename,
        live / filename,
        ROOT / "data" / filename,
        REPO / "data" / filename,
        Path("/app/data") / filename,
    ]
    for d in _extra_research_dirs():
        cands.append(d / filename)
    return cands


def _gcs_object_name(filename: str) -> Optional[str]:
    try:
        from config.storage_config import get_storage_settings

        settings = get_storage_settings()
        if not settings.use_gcs:
            return None
        prefix = settings.GCS_MARKET_PREFIX.rstrip("/") + "/"
        return f"{prefix}{RESEARCH_OPRA_PREFIX}{filename}"
    except Exception:
        return None


def opra_file_available(filename: str) -> bool:
    """True if OPRA parquet exists locally or as a GCS object (no download)."""
    for p in _local_candidates(filename):
        if p.exists() and p.stat().st_size > 0:
            return True
    try:
        from config.storage_config import get_storage_settings
        from storage.gcs_client import get_gcs_manager

        settings = get_storage_settings()
        if not settings.use_gcs:
            return False
        rel = f"{RESEARCH_OPRA_PREFIX}{filename}"
        cache = Path(settings.LOCAL_CACHE_DIR) / rel
        if cache.exists() and cache.stat().st_size > 0:
            return True
        object_name = _gcs_object_name(filename)
        if not object_name:
            return False
        return bool(get_gcs_manager(settings)._blob(object_name).exists())  # noqa: SLF001
    except Exception:
        return False


def resolve_opra_file(filename: str, *, required: bool = False) -> Optional[Path]:
    """Find OPRA parquet locally, else pull from GCS research/opra/."""
    for p in _local_candidates(filename):
        if p.exists() and p.stat().st_size > 0:
            return p

    try:
        from config.storage_config import get_storage_settings
        from storage.gcs_client import get_gcs_manager

        settings = get_storage_settings()
        if not settings.use_gcs:
            if required:
                raise FileNotFoundError(filename)
            return None
        mgr = get_gcs_manager(settings)
        # Store under LOCAL_CACHE_DIR/research/opra/…
        rel = f"{RESEARCH_OPRA_PREFIX}{filename}"
        cache = Path(settings.LOCAL_CACHE_DIR) / rel
        if cache.exists() and cache.stat().st_size > 0:
            return cache
        # Download using market-prefix + research relative key
        object_name = _gcs_object_name(filename)
        if not object_name:
            if required:
                raise FileNotFoundError(filename)
            return None
        from storage.gcs_client import download_lock
        import tempfile

        with download_lock(cache):
            if cache.exists() and cache.stat().st_size > 0:
                return cache
            cache.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=f".{cache.name}.", suffix=".part", dir=str(cache.parent))
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                blob = mgr._blob(object_name)  # noqa: SLF001
                if not blob.exists():
                    if required:
                        raise FileNotFoundError(object_name)
                    return None
                blob.download_to_filename(str(tmp_path))
                os.replace(tmp_path, cache)
            except Exception:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise
        return cache
    except FileNotFoundError:
        if required:
            raise
        return None
    except Exception:
        if required:
            raise
        return None


def resolve_universe_files(universe: str) -> dict[str, Path]:
    key = (universe or "").strip().lower()
    if key not in UNIVERSES:
        raise KeyError(f"unknown universe={universe}; expected {list(UNIVERSES)}")
    spec = UNIVERSES[key]
    eod = resolve_opra_file(spec["eod"], required=True)
    meta = resolve_opra_file(spec["meta"], required=True)
    assert eod is not None and meta is not None
    return {
        "id": spec["id"],
        "label": spec["label"],
        "eod": eod,
        "meta": meta,
        "eod_name": spec["eod"],
        "meta_name": spec["meta"],
    }


def universe_availability(universe: str) -> dict[str, Any]:
    """Presence probe for API listing — does not download multi-hundred-MB EOD."""
    key = (universe or "").strip().lower()
    if key not in UNIVERSES:
        raise KeyError(f"unknown universe={universe}; expected {list(UNIVERSES)}")
    spec = UNIVERSES[key]
    eod_ok = opra_file_available(spec["eod"])
    meta_ok = opra_file_available(spec["meta"])
    return {
        "id": spec["id"],
        "label": spec["label"],
        "available": bool(eod_ok and meta_ok),
        "paths": {
            "eod": spec["eod"],
            "meta": spec["meta"],
            "eod_present": eod_ok,
            "meta_present": meta_ok,
            "gcs_prefix": f"clsa-eqd-data/{RESEARCH_OPRA_PREFIX}",
        },
    }
