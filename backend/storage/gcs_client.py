"""Google Cloud Storage helpers for market datasets and QIS ledgers."""
from __future__ import annotations

import gzip
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Union

from config.storage_config import StorageSettings, get_storage_settings

LedgerPayload = Union[dict, list]

# Module-level: get_gcs_manager(settings) returns a fresh manager per call.
_LOCKS_GUARD = threading.Lock()
_DOWNLOAD_LOCKS: Dict[str, threading.Lock] = {}


def download_lock(path: Path) -> threading.Lock:
    """Serialize downloads of one cached file so concurrent requests fetch it once."""
    key = os.path.abspath(str(path))
    with _LOCKS_GUARD:
        lock = _DOWNLOAD_LOCKS.get(key)
        if lock is None:
            lock = _DOWNLOAD_LOCKS[key] = threading.Lock()
        return lock


class GCSStorageManager:
    """Thin GCS wrapper with local-first dataset resolution."""

    def __init__(self, settings: Optional[StorageSettings] = None):
        self.settings = settings or get_storage_settings()
        self._client = None

    @property
    def enabled(self) -> bool:
        return self.settings.use_gcs

    def _bucket_name(self) -> str:
        name = (self.settings.GCS_BUCKET_NAME or "").strip()
        if not name:
            raise RuntimeError("GCS_BUCKET_NAME is not configured")
        return name

    def _get_client(self):
        if self._client is None:
            from google.cloud import storage  # lazy import for offline CI

            self._client = storage.Client()
        return self._client

    def _blob(self, object_name: str):
        client = self._get_client()
        return client.bucket(self._bucket_name()).blob(object_name)

    def upload_bytes(self, object_name: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        blob = self._blob(object_name)
        blob.upload_from_string(data, content_type=content_type)
        return f"gs://{self._bucket_name()}/{object_name}"

    def download_bytes(self, gcs_uri_or_object: str) -> bytes:
        object_name = self._object_from_uri(gcs_uri_or_object)
        blob = self._blob(object_name)
        return blob.download_as_bytes()

    def _object_from_uri(self, gcs_uri_or_object: str) -> str:
        s = str(gcs_uri_or_object)
        prefix = f"gs://{self._bucket_name()}/"
        if s.startswith("gs://"):
            # gs://bucket/key
            parts = s[5:].split("/", 1)
            if len(parts) != 2:
                raise ValueError(f"Invalid GCS URI: {s}")
            return parts[1]
        return s

    def upload_qis_ledger(self, run_id: str, ledger_payload: LedgerPayload) -> str:
        """Serialize ledger as gzipped JSON under GCS_CACHE_PREFIX/{run_id}/ledger.json.gz."""
        raw = json.dumps(ledger_payload, ensure_ascii=False, default=str).encode("utf-8")
        gz = gzip.compress(raw, compresslevel=6)
        prefix = self.settings.GCS_CACHE_PREFIX.rstrip("/") + "/"
        object_name = f"{prefix}{run_id}/ledger.json.gz"
        if not self.enabled:
            # Local fallback path under LOCAL_CACHE_DIR
            local = Path(self.settings.LOCAL_CACHE_DIR) / "qis_cache" / str(run_id) / "ledger.json.gz"
            local.parent.mkdir(parents=True, exist_ok=True)
            tmp = local.with_suffix(".tmp")
            tmp.write_bytes(gz)
            os.replace(tmp, local)
            return f"file://{local}"
        return self.upload_bytes(object_name, gz, content_type="application/gzip")

    def download_qis_ledger(self, gcs_uri: str) -> LedgerPayload:
        uri = str(gcs_uri)
        if uri.startswith("file://"):
            path = Path(uri[7:])
            data = path.read_bytes()
        elif not self.enabled and not uri.startswith("gs://"):
            path = Path(uri)
            data = path.read_bytes()
        else:
            data = self.download_bytes(uri)
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return json.loads(data.decode("utf-8"))

    def upload_market_file(self, relative_path: str, local_path: Path) -> str:
        prefix = self.settings.GCS_MARKET_PREFIX.rstrip("/") + "/"
        object_name = f"{prefix}{relative_path.lstrip('/')}"
        data = Path(local_path).read_bytes()
        return self.upload_bytes(object_name, data)

    def resolve_dataset_path(self, relative_path: str) -> Path:
        """Local data/ first; else download from GCS into LOCAL_CACHE_DIR atomically."""
        rel = str(relative_path).lstrip("/")
        # Prefer repo / app bundled locations without importing data_paths (cycle risk).
        candidates = [
            Path("/app/data") / rel,
            Path(__file__).resolve().parents[2] / "data" / rel,  # CLSA_EQD/data
            Path(__file__).resolve().parents[3] / "data" / rel,  # vol_trading/data
        ]
        live = Path(os.environ.get("LIVE_DATA_DIR", "/tmp/clsa_live_data")) / rel
        if live.exists():
            return live
        for c in candidates:
            if c.exists():
                return c

        cache_root = Path(self.settings.LOCAL_CACHE_DIR)
        cached = cache_root / rel
        if cached.exists() and cached.stat().st_size > 0:
            return cached

        if not self.enabled:
            raise FileNotFoundError(
                f"{rel} not found locally and GCS_BUCKET_NAME is unset"
            )

        prefix = self.settings.GCS_MARKET_PREFIX.rstrip("/") + "/"
        object_name = f"{prefix}{rel}"
        with download_lock(cached):
            if cached.exists() and cached.stat().st_size > 0:
                return cached
            cached.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{cached.name}.",
                suffix=".part",
                dir=str(cached.parent),
            )
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                blob = self._blob(object_name)
                blob.download_to_filename(str(tmp_path))
                os.replace(tmp_path, cached)
            except Exception:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise
        return cached


_manager: Optional[GCSStorageManager] = None


def get_gcs_manager(settings: Optional[StorageSettings] = None) -> GCSStorageManager:
    global _manager
    if settings is not None:
        return GCSStorageManager(settings)
    if _manager is None:
        _manager = GCSStorageManager()
    return _manager


def reset_gcs_manager() -> None:
    global _manager
    _manager = None
