"""Cloud persistence for HOM Research experiments.

Only small metadata rows live in Cloud SQL (``hom_research_experiments``).
Summaries and per-day ledgers are gzipped objects under
``{GCS_MARKET_PREFIX}hom_research/{exp_id}/``, separate from the QIS cache.
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

TABLE = "hom_research_experiments"
STALE_SEC = 600
MAX_ACTIVE = 3
UNSAVED_TTL_SEC = 7 * 24 * 3600
LEDGER_CACHE = 3
_TZ = timezone(timedelta(hours=8))

_SCHEMA = (
    f"""CREATE TABLE IF NOT EXISTS {TABLE} (
  id VARCHAR(32) PRIMARY KEY, strategy_id VARCHAR(64) NOT NULL, name TEXT, universe VARCHAR(16),
  direction VARCHAR(16), config_hash VARCHAR(64), cost_mode VARCHAR(32), status VARCHAR(16) NOT NULL,
  progress DOUBLE PRECISION, stage TEXT, error TEXT, created_at VARCHAR(32), finished_at VARCHAR(32),
  created_ts DOUBLE PRECISION NOT NULL, heartbeat DOUBLE PRECISION NOT NULL, saved INTEGER NOT NULL DEFAULT 1,
  config_json TEXT, metrics_json TEXT
)""",
    f"CREATE INDEX IF NOT EXISTS ix_homr_exp_strategy ON {TABLE}(strategy_id, created_ts)",
)

_META_COLS = ("id, strategy_id, name, universe, direction, config_hash, cost_mode, status, progress, stage,"
              " error, created_at, finished_at, saved, metrics_json, heartbeat")


class Busy(RuntimeError):
    """Too many HOM Research backtests are already active."""


def now_text() -> str:
    return datetime.now(_TZ).replace(tzinfo=None).isoformat(timespec="seconds")


class GcsObjects:
    def __init__(self, prefix: str):
        from storage.gcs_client import get_gcs_manager

        self.prefix = prefix.rstrip("/") + "/"
        self.mgr = get_gcs_manager()

    def _name(self, key: str) -> str:
        return self.prefix + key

    def put_file(self, key: str, path: Path) -> None:
        self.mgr._blob(self._name(key)).upload_from_filename(str(path), content_type="application/gzip")

    def put_bytes(self, key: str, data: bytes) -> None:
        self.mgr.upload_bytes(self._name(key), data, content_type="application/gzip")

    def get_bytes(self, key: str) -> bytes:
        return self.mgr.download_bytes(self._name(key))

    def get_file(self, key: str, path: Path) -> None:
        self.mgr._blob(self._name(key)).download_to_filename(str(path))

    def delete(self, key: str) -> None:
        from google.api_core.exceptions import NotFound

        try:
            self.mgr._blob(self._name(key)).delete()
        except NotFound:
            pass


class CloudStore:
    def __init__(self, engine, objects, cache_dir: Path, ledger_schema: str):
        self.engine = engine
        self.objects = objects
        self.cache_dir = Path(cache_dir)
        self.ledger_schema = ledger_schema
        self._ready = False
        self._init_lock = threading.Lock()
        self._files: "OrderedDict[str, Path]" = OrderedDict()
        self._files_lock = threading.Lock()
        self._fetch_locks: Dict[str, threading.Lock] = {}

    # ------------------------------------------------------------ sql
    def _ensure(self) -> None:
        if self._ready:
            return
        from sqlalchemy import text

        with self._init_lock:
            if self._ready:
                return
            for attempt in range(2):
                try:
                    with self.engine.begin() as c:
                        for stmt in _SCHEMA:
                            c.execute(text(stmt))
                    break
                except Exception:
                    if attempt:
                        raise
                    time.sleep(0.5)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            for old in self.cache_dir.glob("*"):
                old.unlink(missing_ok=True)
            self._ready = True

    def _exec(self, sql: str, **params):
        from sqlalchemy import text

        self._ensure()
        with self.engine.begin() as c:
            res = c.execute(text(sql), params)
            if res.returns_rows:
                return [dict(r) for r in res.mappings().all()]
            return res.rowcount

    def expire_stale(self) -> None:
        self._exec(
            f"UPDATE {TABLE} SET status='error', stage='error', error='interrupted', finished_at=:f"
            " WHERE status IN ('queued','running') AND heartbeat < :cut",
            f=now_text(), cut=time.time() - STALE_SEC,
        )

    def create(self, exp_id: str, cfg: Dict[str, Any], label: str, cfg_hash: str, saved: bool) -> None:
        self.expire_stale()
        active = self._exec(f"SELECT COUNT(*) AS n FROM {TABLE} WHERE status IN ('queued','running')")[0]["n"]
        if active >= MAX_ACTIVE:
            raise Busy("已有多个 HOM Research 回测在运行，请稍后再试")
        self._prune_unsaved()
        ts = time.time()
        self._exec(
            f"INSERT INTO {TABLE} (id, strategy_id, name, universe, direction, config_hash, cost_mode, status,"
            " progress, stage, created_at, created_ts, heartbeat, saved, config_json) VALUES (:id, :sid, :name,"
            " :u, :d, :h, :cm, 'queued', 0, 'queued', :c, :ts, :ts, :s, :cfg)",
            id=exp_id, sid=cfg["strategy_id"], name=label[:200], u=cfg["universe"], d=cfg["direction"],
            h=cfg_hash, cm=cfg["costs"].get("mode", "default"), c=now_text(), ts=ts, s=int(saved),
            cfg=json.dumps(cfg),
        )

    def update(self, exp_id: str, **kw: Any) -> None:
        kw = {**kw, "heartbeat": time.time()}
        cols = ", ".join(f"{k}=:{k}" for k in kw)
        self._exec(f"UPDATE {TABLE} SET {cols} WHERE id=:exp_id", exp_id=exp_id, **kw)

    def claim(self, exp_id: str) -> bool:
        return self._exec(
            f"UPDATE {TABLE} SET status='running', stage='starting', heartbeat=:t WHERE id=:id AND status='queued'",
            t=time.time(), id=exp_id,
        ) == 1

    def _meta(self, r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": r["id"], "strategy_id": r["strategy_id"], "name": r["name"], "universe": r["universe"],
            "direction": r["direction"], "config_hash": r["config_hash"], "status": r["status"],
            "progress": r["progress"], "stage": r["stage"], "error": r["error"], "created_at": r["created_at"],
            "finished_at": r["finished_at"], "saved": bool(r["saved"]),
            "cost_mode": r["cost_mode"] or "default",
            "metrics": json.loads(r["metrics_json"]) if r["metrics_json"] else None,
            "driver": "request",
        }

    def _fresh(self, rows: List[Dict[str, Any]]) -> bool:
        cut = time.time() - STALE_SEC
        if any(r["status"] in ("queued", "running") and r["heartbeat"] < cut for r in rows):
            self.expire_stale()
            return False
        return True

    def status(self, exp_id: str) -> Optional[Dict[str, Any]]:
        sql = f"SELECT {_META_COLS}, config_json FROM {TABLE} WHERE id=:id"
        rows = self._exec(sql, id=exp_id)
        if not self._fresh(rows):
            rows = self._exec(sql, id=exp_id)
        if not rows:
            return None
        out = self._meta(rows[0])
        out["config"] = json.loads(rows[0]["config_json"])
        return out

    def list(self, strategy_id: Optional[str], limit: int, saved_only: bool) -> List[Dict[str, Any]]:
        where, args = [], {"lim": int(limit)}
        if strategy_id:
            where.append("strategy_id=:sid")
            args["sid"] = strategy_id
        if saved_only:
            where.append("saved=1")
        sql = f"SELECT {_META_COLS} FROM {TABLE}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_ts DESC LIMIT :lim"
        rows = self._exec(sql, **args)
        if not self._fresh(rows):
            rows = self._exec(sql, **args)
        return [self._meta(r) for r in rows]

    def update_meta(self, exp_id: str, name: Optional[str], saved: Optional[bool]) -> bool:
        kw: Dict[str, Any] = {}
        if name is not None:
            kw["name"] = name[:200]
        if saved is not None:
            kw["saved"] = int(saved)
        if not kw:
            return self.status(exp_id) is not None
        cols = ", ".join(f"{k}=:{k}" for k in kw)
        return self._exec(f"UPDATE {TABLE} SET {cols} WHERE id=:exp_id", exp_id=exp_id, **kw) == 1

    def delete(self, exp_id: str) -> bool:
        n = self._exec(f"DELETE FROM {TABLE} WHERE id=:id AND status NOT IN ('queued','running')", id=exp_id)
        if n != 1:
            return False
        self.drop_objects(exp_id)
        return True

    def _prune_unsaved(self) -> None:
        rows = self._exec(
            f"SELECT id FROM {TABLE} WHERE saved=0 AND status IN ('done','error') AND created_ts < :cut LIMIT 10",
            cut=time.time() - UNSAVED_TTL_SEC,
        )
        for r in rows:
            n = self._exec(f"DELETE FROM {TABLE} WHERE id=:id AND saved=0", id=r["id"])
            if n == 1:
                self.drop_objects(r["id"])

    # ------------------------------------------------------------ objects
    def drop_objects(self, exp_id: str) -> None:
        with self._files_lock:
            path = self._files.pop(exp_id, None)
            self._fetch_locks.pop(exp_id, None)
        if path is not None:
            path.unlink(missing_ok=True)
        for name in ("summary.json.gz", "ledger.sqlite.gz"):
            try:
                self.objects.delete(f"{exp_id}/{name}")
            except Exception:
                pass

    def save_result(self, exp_id: str, summary_blob: bytes, metrics_json: str, write_ledger) -> None:
        self._ensure()
        ledger = self.cache_dir / f"{exp_id}.sqlite"
        ledger.unlink(missing_ok=True)
        conn = sqlite3.connect(str(ledger))
        try:
            conn.execute("PRAGMA journal_mode=OFF")
            conn.execute("PRAGMA synchronous=OFF")
            conn.executescript(self.ledger_schema)
            write_ledger(conn)
            conn.commit()
        finally:
            conn.close()
        packed = self.cache_dir / f"{exp_id}.sqlite.gz"
        try:
            with ledger.open("rb") as src, gzip.open(packed, "wb", compresslevel=5) as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            self.objects.put_file(f"{exp_id}/ledger.sqlite.gz", packed)
            self.objects.put_bytes(f"{exp_id}/summary.json.gz", summary_blob)
            self._remember(exp_id, ledger)
            n = self._exec(
                f"UPDATE {TABLE} SET status='done', progress=1, stage='done', finished_at=:f, metrics_json=:m,"
                " error=NULL, heartbeat=:t WHERE id=:id AND status='running'",
                f=now_text(), m=metrics_json, t=time.time(), id=exp_id,
            )
            if n != 1:
                raise RuntimeError("experiment is no longer running")
        except Exception:
            ledger.unlink(missing_ok=True)
            self.drop_objects(exp_id)
            raise
        finally:
            packed.unlink(missing_ok=True)

    def summary(self, exp_id: str) -> Optional[Dict[str, Any]]:
        rows = self._exec(f"SELECT name, status FROM {TABLE} WHERE id=:id", id=exp_id)
        if not rows or rows[0]["status"] != "done":
            return None
        out = json.loads(gzip.decompress(self.objects.get_bytes(f"{exp_id}/summary.json.gz")))
        out["id"], out["name"] = exp_id, rows[0]["name"]
        return out

    def _remember(self, exp_id: str, path: Path) -> None:
        with self._files_lock:
            self._files[exp_id] = path
            self._files.move_to_end(exp_id)
            while len(self._files) > LEDGER_CACHE:
                _, old = self._files.popitem(last=False)
                old.unlink(missing_ok=True)

    def _cached(self, exp_id: str) -> Optional[Path]:
        with self._files_lock:
            path = self._files.get(exp_id)
            if path is not None and path.exists():
                self._files.move_to_end(exp_id)
                return path
        return None

    def _ledger_path(self, exp_id: str) -> Optional[Path]:
        hit = self._cached(exp_id)
        if hit is not None:
            return hit
        rows = self._exec(f"SELECT status FROM {TABLE} WHERE id=:id", id=exp_id)
        if not rows or rows[0]["status"] != "done":
            return None
        with self._files_lock:
            lock = self._fetch_locks.setdefault(exp_id, threading.Lock())
        with lock:
            hit = self._cached(exp_id)
            if hit is not None:
                return hit
            path = self.cache_dir / f"{exp_id}.sqlite"
            fd, tmp = tempfile.mkstemp(dir=str(self.cache_dir), suffix=".gz")
            os.close(fd)
            packed, part = Path(tmp), Path(tmp + ".part")
            try:
                self.objects.get_file(f"{exp_id}/ledger.sqlite.gz", packed)
                with gzip.open(packed, "rb") as src, part.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                os.replace(part, path)
            finally:
                packed.unlink(missing_ok=True)
                part.unlink(missing_ok=True)
            self._remember(exp_id, path)
            return path

    @contextmanager
    def ledger(self, exp_id: str):
        path = self._ledger_path(exp_id)
        conn = None
        if path is not None:
            try:
                conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
            except sqlite3.OperationalError:
                path = self._ledger_path(exp_id)
                conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        else:
            conn = sqlite3.connect(":memory:")
            conn.executescript(self.ledger_schema)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


_STORE: Optional[CloudStore] = None
_STORE_LOCK = threading.Lock()


def enabled() -> bool:
    if _STORE is not None:
        return True
    if os.environ.get("HOM_RESEARCH_DB"):
        return False
    try:
        from config.storage_config import get_storage_settings

        s = get_storage_settings()
    except Exception:
        return False
    if s.use_postgres and s.use_gcs:
        return True
    if os.environ.get("K_SERVICE"):
        raise RuntimeError("HOM Research needs DATABASE_URL and GCS_BUCKET_NAME on Cloud Run")
    return False


def get(ledger_schema: str) -> CloudStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            from config.storage_config import get_storage_settings
            from db.session import get_sync_engine

            s = get_storage_settings()
            prefix = s.GCS_MARKET_PREFIX.rstrip("/") + "/hom_research/"
            _STORE = CloudStore(get_sync_engine(), GcsObjects(prefix),
                                Path(s.LOCAL_CACHE_DIR) / "hom_research", ledger_schema)
        return _STORE
