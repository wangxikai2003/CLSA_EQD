"""On-demand GCS loading when startup live sync is off."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import data_paths
from config.storage_config import StorageSettings, reset_storage_settings_cache
from storage.gcs_client import GCSStorageManager


class _SlowBlob:
    def __init__(self, calls: list):
        self._calls = calls

    def download_to_filename(self, filename: str) -> None:
        self._calls.append(filename)
        time.sleep(0.05)
        Path(filename).write_bytes(b"payload")


def test_concurrent_resolves_download_once(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LIVE_DATA_DIR", str(tmp_path / "live"))
    calls: list = []
    monkeypatch.setattr(GCSStorageManager, "_blob", lambda self, name: _SlowBlob(calls))
    settings = StorageSettings(
        GCS_BUCKET_NAME="test-bucket", LOCAL_CACHE_DIR=str(tmp_path / "cache")
    )
    start = threading.Barrier(8)

    def worker(_):
        start.wait()
        return GCSStorageManager(settings).resolve_dataset_path("on_demand_test.parquet")

    with ThreadPoolExecutor(max_workers=8) as pool:
        paths = list(pool.map(worker, range(8)))

    assert len(calls) == 1
    assert set(paths) == {tmp_path / "cache" / "on_demand_test.parquet"}
    assert paths[0].read_bytes() == b"payload"


def test_cache_status_postgres_skips_sqlite(monkeypatch):
    from api.v1 import qis_backtest
    from api.v1 import qis_results_store as qrs

    def _boom(*_a, **_k):
        raise AssertionError("qis_results.sqlite should not be resolved")

    monkeypatch.setattr(qrs, "_postgres_enabled", lambda: True)
    monkeypatch.setattr(qrs, "results_db_path", _boom)
    monkeypatch.setattr(qrs, "list_cached", lambda: [{"strategy_id": "x"}])

    assert qis_backtest.cache_status() == {"db": "postgresql", "entries": [{"strategy_id": "x"}]}


def test_cache_status_local_keeps_sqlite_path(tmp_path: Path, monkeypatch):
    from api.v1 import qis_backtest
    from api.v1 import qis_results_store as qrs

    db = tmp_path / "qis_results.sqlite"
    monkeypatch.setattr(qrs, "_postgres_enabled", lambda: False)
    monkeypatch.setattr(qrs, "results_db_path", lambda create_parent=True: db)
    monkeypatch.setattr(qrs, "list_cached", lambda: [])

    assert qis_backtest.cache_status() == {"db": str(db), "entries": []}


def test_describe_postgres_skips_qis_results_download(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/db")
    reset_storage_settings_cache()
    seen: list[str] = []
    monkeypatch.setattr(data_paths, "LIVE_DATA_DIR", tmp_path / "live")
    monkeypatch.setattr(data_paths, "_BUNDLED_DIRS", [tmp_path / "data"])
    monkeypatch.setattr(data_paths, "_gcs_resolve", lambda name: seen.append(name))
    try:
        out = data_paths.describe()
    finally:
        reset_storage_settings_cache()

    assert "cffex_vol.sqlite" in seen
    assert "qis_results.sqlite" not in seen
    assert out["files"]["qis_results.sqlite"]["exists"] is False


def test_synth_tenors_spot_uses_data_paths(tmp_path: Path, monkeypatch):
    from api.v1 import synth_tenors

    spot = tmp_path / "index_spot.parquet"
    spot.write_bytes(b"PAR1")
    monkeypatch.setattr(synth_tenors, "_SPOT_CANDIDATES", [])
    monkeypatch.setattr(data_paths, "index_spot", lambda: spot)

    assert synth_tenors._spot_path() == spot


def test_deploy_defaults_scale_to_zero():
    script = (Path(__file__).resolve().parents[2] / "deploy.sh").read_text(encoding="utf-8")
    assert "--min-instances 0" in script
    assert "--cpu-throttling" in script
    assert "--no-cpu-throttling" not in script
    assert "--cpu-boost" in script
    assert 'SYNC_LIVE_ON_START="${SYNC_LIVE_ON_START:-0}"' in script
    for flag in ("--memory 4Gi", "--cpu 2", "--timeout 900", "--max-instances 3"):
        assert flag in script
