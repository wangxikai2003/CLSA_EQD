"""Pull market whitelist from GCS into LIVE_DATA_DIR for hot overlay."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Iterable, List, Sequence

log = logging.getLogger("clsa.live_sync")

# Keep in sync with data_paths.HOT_FILES (minus qis_results — PG+ledger owns QIS).
LIVE_SYNC_FILES: Sequence[str] = (
    "cffex_vol.sqlite",
    "cffex_option_oi.parquet",
    "option_oi.parquet",
    "commodity_vol_cu.sqlite",
    "commodity_fut.sqlite",
    "commodity_vol_au.sqlite",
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
    "rates_eod.parquet",
    "index_spot.parquet",
    "csvc300c_wi.parquet",
    "vol_spread_levels.parquet",
    "corr_mark_cmds_panel.parquet",
    "corr_realized_timeseries.parquet",
    "us_realized_corr_timeseries.parquet",
    "ndx_implied_corr_surface.parquet",
    "corr_ndx_implied_crp.parquet",
    "corr_ndx_implied_crp_manifest.json",
    "corr_spx_implied_crp.parquet",
    "corr_spx_implied_crp_manifest.json",
    "corr_hsi_implied_crp.parquet",
    "corr_hsi_implied_crp_manifest.json",
    "corr_web_matrices.json",
    "corr_mark_universe.csv",
    "synth_tenors_cache.json.gz",
)


def live_dir() -> Path:
    return Path(os.environ.get("LIVE_DATA_DIR", "/tmp/clsa_live_data"))


def sync_live_from_gcs(
    names: Iterable[str] | None = None,
    *,
    force: bool = False,
) -> dict:
    """Download market objects into LIVE_DATA_DIR. Returns {synced, skipped, errors}."""
    from config.storage_config import get_storage_settings
    from storage.gcs_client import get_gcs_manager

    settings = get_storage_settings()
    if not settings.use_gcs:
        return {"synced": [], "skipped": [], "errors": ["GCS_BUCKET_NAME unset"]}

    mgr = get_gcs_manager(settings)
    dest_root = live_dir()
    dest_root.mkdir(parents=True, exist_ok=True)
    want: List[str] = list(names) if names is not None else list(LIVE_SYNC_FILES)
    synced: List[str] = []
    skipped: List[str] = []
    errors: List[str] = []

    prefix = settings.GCS_MARKET_PREFIX.rstrip("/") + "/"
    for name in want:
        dest = dest_root / name
        try:
            if dest.exists() and dest.stat().st_size > 0 and not force:
                skipped.append(name)
                continue
            object_name = f"{prefix}{name}"
            blob = mgr._blob(object_name)  # noqa: SLF001 — internal helper
            if not blob.exists():
                errors.append(f"missing:{name}")
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(dest.suffix + ".part")
            blob.download_to_filename(str(tmp))
            os.replace(tmp, dest)
            synced.append(name)
            log.info("live_sync ok %s (%s bytes)", name, dest.stat().st_size)
        except Exception as e:  # pragma: no cover
            errors.append(f"{name}:{e}")
            log.warning("live_sync fail %s: %s", name, e)
    return {"synced": synced, "skipped": skipped, "errors": errors}


def maybe_sync_on_start() -> None:
    flag = (os.environ.get("SYNC_LIVE_ON_START") or "0").strip().lower()
    if flag not in ("1", "true", "yes", "on"):
        return
    result = sync_live_from_gcs(force=False)
    log.info(
        "SYNC_LIVE_ON_START done synced=%d skipped=%d errors=%d",
        len(result["synced"]),
        len(result["skipped"]),
        len(result["errors"]),
    )
