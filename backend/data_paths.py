"""Central data-file resolution with optional live overlay + GCS fallback.

Priority for each file:
  1. LIVE_DATA_DIR / name   (writable; hot-updated from GCS)
  2. bundled candidates      (/app/data, CLSA_EQD/data, repo data/)
  3. GCS market prefix → LOCAL_CACHE_DIR (when GCS_BUCKET_NAME is set)
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, List, Optional

ROOT = Path(__file__).resolve().parents[1]  # CLSA_EQD
REPO = ROOT.parent  # vol_trading
BACKEND = Path(__file__).resolve().parent

# Writable overlay used by hot-reload (Cloud Run: /tmp is writable)
LIVE_DATA_DIR = Path(os.environ.get("LIVE_DATA_DIR", "/tmp/clsa_live_data"))

# Bundled / checked-in locations (image COPY or local dev)
_BUNDLED_DIRS = [
    Path("/app/data"),
    ROOT / "data",
    REPO / "data",
]

# Core artifacts that can be hot-swapped
HOT_FILES = (
    "cffex_vol.sqlite",
    "cffex_option_oi.parquet",
    "option_oi.parquet",
    "commodity_fut.sqlite",
    "commodity_vol_au.sqlite",
    "commodity_vol_cu.sqlite",
    "commodity_vol_sc.sqlite",
    "commodity_vol_gc.sqlite",
    "commodity_vol_cl.sqlite",
    "commodity_vol_es.sqlite",
    "commodity_vol_m.sqlite",
    "commodity_vol_i.sqlite",
    "commodity_vol_rb.sqlite",
    "commodity_vol_hc.sqlite",
    "commodity_vol_j.sqlite",
    "commodity_vol_jm.sqlite",
    "commodity_vol_nq.sqlite",
    "commodity_vol_tu.sqlite",
    "commodity_vol_fv.sqlite",
    "commodity_vol_ty.sqlite",
    "commodity_vol_lco.sqlite",
    "commodity_vol.sqlite",
    "overseas_vol.sqlite",
    # qis_results.sqlite: optional local fallback only; production uses Cloud SQL + GCS ledgers
    "qis_results.sqlite",
    "rates_eod.parquet",
    "index_spot.parquet",
    "vol_spread_levels.parquet",
    "synth_tenors_cache.json.gz",
    "csvc300c_wi.parquet",
)


def live_dir() -> Path:
    return LIVE_DATA_DIR


def bundled_dirs() -> List[Path]:
    return [p for p in _BUNDLED_DIRS]


def _gcs_resolve(name: str) -> Optional[Path]:
    try:
        from config.storage_config import get_storage_settings
        from storage.gcs_client import get_gcs_manager

        settings = get_storage_settings()
        if not settings.use_gcs:
            return None
        mgr = get_gcs_manager(settings)
        return mgr.resolve_dataset_path(name)
    except FileNotFoundError:
        return None
    except Exception:
        return None


def _resolve_local(name: str) -> Optional[Path]:
    live = LIVE_DATA_DIR / name
    if live.exists():
        return live
    for d in _BUNDLED_DIRS:
        p = d / name
        if p.exists():
            return p
    return None


def _postgres_enabled() -> bool:
    try:
        from config.storage_config import get_storage_settings

        return bool(get_storage_settings().use_postgres)
    except Exception:
        return bool(os.environ.get("DATABASE_URL"))


def resolve(name: str, *, required: bool = False) -> Optional[Path]:
    """Return first existing path for `name` (live overlay wins)."""
    local = _resolve_local(name)
    if local is not None:
        return local
    gcs_path = _gcs_resolve(name)
    if gcs_path is not None and gcs_path.exists():
        return gcs_path
    if required:
        raise FileNotFoundError(name)
    return None


def resolve_any(names: Iterable[str], *, required: bool = False) -> Optional[Path]:
    for n in names:
        p = resolve(n)
        if p is not None:
            return p
    if required:
        raise FileNotFoundError(",".join(names))
    return None


def cffex_vol() -> Path:
    p = resolve("cffex_vol.sqlite")
    if p is None:
        raise FileNotFoundError("cffex_vol.sqlite not found")
    return p


def commodity_db() -> Optional[Path]:
    """Futures-oriented commodity DB (slim commodity_fut preferred for Corr)."""
    return resolve_any(["commodity_fut.sqlite", "commodity_vol.sqlite"])


def commodity_vol() -> Optional[Path]:
    """Option-IV commodity surfaces. Prefer full DB, then lite/product extracts."""
    return resolve_any(
        [
            "commodity_vol.sqlite",
            "commodity_vol_lite.sqlite",
            "commodity_vol_au.sqlite",
            "commodity_vol_sc.sqlite",
            "commodity_vol_gc.sqlite",
            "commodity_vol_cl.sqlite",
            "commodity_vol_es.sqlite",
            "overseas_vol.sqlite",
        ]
    )


def commodity_vol_for(product: str) -> Optional[Path]:
    """Resolve a commodity option DB that contains ``product`` (AU/SC/GC/CL/ES/…)."""
    prod = str(product or "").strip().upper()
    names = [
        f"commodity_vol_{prod.lower()}.sqlite" if prod else "",
        "commodity_vol.sqlite",
        "commodity_vol_lite.sqlite",
        "overseas_vol.sqlite",
    ]
    if prod == "AU":
        names.append("commodity_vol_au.sqlite")
    if prod == "SC":
        names.append("commodity_vol_sc.sqlite")
    if prod == "GC":
        names.extend(["commodity_vol_gc.sqlite", "overseas_vol.sqlite"])
    if prod == "CL":
        names.extend(["commodity_vol_cl.sqlite", "overseas_vol.sqlite"])
    if prod == "ES":
        names.extend(["commodity_vol_es.sqlite", "overseas_vol.sqlite"])
    for name in names:
        if not name:
            continue
        p = resolve(name)
        if p is None or not p.exists() or p.stat().st_size <= 0:
            continue
        # Product-specific extracts are trusted; full/lite verified by presence of rows.
        if name.startswith("commodity_vol_") and name not in (
            "commodity_vol_lite.sqlite",
        ):
            return p
        try:
            import sqlite3

            conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            n = conn.execute(
                "SELECT 1 FROM option_iv WHERE product=? LIMIT 1", (prod,)
            ).fetchone()
            conn.close()
            if n:
                return p
        except Exception:
            continue
    return None


def qis_results() -> Path:
    p = resolve("qis_results.sqlite")
    if p is not None:
        return p
    # allow create under live or local app data
    out = LIVE_DATA_DIR / "qis_results.sqlite"
    if not LIVE_DATA_DIR.exists():
        out = ROOT / "data" / "qis_results.sqlite"
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def rates_eod() -> Optional[Path]:
    return resolve("rates_eod.parquet")


def index_spot() -> Optional[Path]:
    return resolve("index_spot.parquet")


def csvc300c_wi() -> Optional[Path]:
    """Wind CSVC300C.WI — 沪深300股指期权波动率策略C型 NAV."""
    return resolve("csvc300c_wi.parquet")


def vol_spread_levels() -> Optional[Path]:
    return resolve("vol_spread_levels.parquet")


def synth_tenors_cache() -> Optional[Path]:
    return resolve("synth_tenors_cache.json.gz")


def describe() -> dict:
    files = {}
    postgres = _postgres_enabled()
    for name in HOT_FILES:
        # With Postgres the SQLite QIS store is unused; never download it for status.
        if name == "qis_results.sqlite" and postgres:
            p = _resolve_local(name)
        else:
            p = resolve(name)
        files[name] = {
            "path": str(p) if p else None,
            "exists": p is not None,
            "live": bool(p is not None and p.parent.resolve() == LIVE_DATA_DIR.resolve()),
            "size_mb": round(p.stat().st_size / 1e6, 2) if p and p.exists() else None,
        }
    try:
        from config.storage_config import get_storage_settings

        settings = get_storage_settings()
        gcs_bucket = settings.GCS_BUCKET_NAME
        gcs_market = settings.GCS_MARKET_PREFIX
        gcs_cache = settings.GCS_CACHE_PREFIX
        local_cache = settings.LOCAL_CACHE_DIR
        use_pg = settings.use_postgres
    except Exception:
        gcs_bucket = os.environ.get("GCS_BUCKET_NAME")
        gcs_market = os.environ.get("GCS_MARKET_PREFIX", "market/")
        gcs_cache = os.environ.get("GCS_CACHE_PREFIX", "qis_cache/")
        local_cache = os.environ.get("LOCAL_CACHE_DIR", "/tmp/clsa_eqd_cache")
        use_pg = bool(os.environ.get("DATABASE_URL"))
    return {
        "live_data_dir": str(LIVE_DATA_DIR),
        "gcs_prefix": os.environ.get("GCS_DATA_PREFIX") or gcs_market,
        "gcs_bucket": gcs_bucket,
        "gcs_market_prefix": gcs_market,
        "gcs_cache_prefix": gcs_cache,
        "local_cache_dir": local_cache,
        "database_url_configured": use_pg,
        "files": files,
    }
