"""Tiered QIS storage: cache_key determinism, L1/L2 lifecycle, stampede, local fallback."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional
from unittest.mock import MagicMock

import pytest


@pytest.fixture()
def cache_key_mod():
    from storage.cache_key import (
        canonicalize_params,
        canonical_params_json,
        compute_data_watermark,
        make_cache_key,
        strategy_params_from_dims,
    )

    return {
        "canonicalize_params": canonicalize_params,
        "canonical_params_json": canonical_params_json,
        "compute_data_watermark": compute_data_watermark,
        "make_cache_key": make_cache_key,
        "strategy_params_from_dims": strategy_params_from_dims,
    }


def test_cache_key_determinism_float_and_key_order(cache_key_mod):
    make = cache_key_mod["make_cache_key"]
    a = {"z": 1.23456789, "b": 2, "a": 1}
    b = {"a": 1, "b": 2, "z": 1.23456789111}  # rounds to same 6 dp
    k1 = make(a, "2024-01-01", "v1.0.0")
    k2 = make(b, "2024-01-01", "v1.0.0")
    assert k1 == k2
    assert len(k1) == 64


def test_cache_key_strips_ui_fields(cache_key_mod):
    make = cache_key_mod["make_cache_key"]
    base = {"strategy_id": "x", "z_window": 252}
    with_ui = {**base, "chart_zoom": 2.5, "ui_theme": "dark", "display_flags": {"a": 1}}
    assert make(base, "wm", "v1") == make(with_ui, "wm", "v1")


def test_cache_key_invalidates_on_watermark_or_engine(cache_key_mod):
    make = cache_key_mod["make_cache_key"]
    params = {"strategy_id": "equity_3_6_calendar_vol_300", "z_window": 252}
    k0 = make(params, "2024-01-01", "v1.0.0")
    assert make(params, "2024-06-01", "v1.0.0") != k0
    assert make(params, "2024-01-01", "v1.0.1") != k0


def test_data_watermark_prefers_trade_date(cache_key_mod):
    wm = cache_key_mod["compute_data_watermark"]
    assert wm(latest_trade_date="2024-12-31", fallback_source_key="db:999") == "2024-12-31"
    assert wm(fallback_source_key="db:123|spot:456").startswith("db:")
    # Same calendar date wins over differing mtime fallbacks (LIVE re-download).
    assert wm(latest_trade_date="2026-12-15", fallback_source_key="db:1") == wm(
        latest_trade_date="2026-12-15", fallback_source_key="db:999999"
    )


def test_offline_local_fallback_sqlite(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("GCS_BUCKET_NAME", raising=False)
    monkeypatch.setenv("LIVE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ENABLE_LOCAL_FALLBACK", "true")

    import importlib

    import config.storage_config as sc
    import data_paths as dp
    import api.v1.qis_results_store as qrs
    from storage.qis_hot_cache import reset_all_storage_caches

    reset_all_storage_caches()
    importlib.reload(sc)
    importlib.reload(dp)
    importlib.reload(qrs)
    monkeypatch.setattr(qrs, "_dp_qis", lambda: tmp_path / "qis_results.sqlite")

    assert qrs._postgres_enabled() is False
    payload = {
        "strategy_id": "equity_3_6_calendar_vol_300",
        "summary": {"final_nav_multiple": 1.2},
        "nav": [{"d": "2024-01-02", "nav": 1.0, "sos": 0.0}],
    }
    qrs.put_cached(
        "equity_3_6_calendar_vol_300",
        252,
        1e8,
        "src-local",
        payload,
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
    )
    hit = qrs.get_cached(
        "equity_3_6_calendar_vol_300",
        252,
        1e8,
        "src-local",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
    )
    assert hit is not None
    assert hit["_cache"]["hit"] is True
    assert hit["_cache"]["cache_hit"] is True
    assert hit["_cache"]["data_watermark"] == "src-local"
    assert (tmp_path / "qis_results.sqlite").exists()


class _FakeResult:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows or ([] if row is None else [row])

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


class _FakeRow:
    def __init__(self, mapping: dict):
        self._mapping = mapping

    def __getitem__(self, idx):
        return list(self._mapping.values())[idx]


class _InMemoryPG:
    """Minimal stand-in for Cloud SQL used by qis_hot_cache."""

    def __init__(self):
        self.runs: Dict[str, dict] = {}  # cache_key -> latest row dict
        self.nav: Dict[str, list] = {}
        self.lock = threading.Lock()

    def begin(self):
        return self

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement, params=None):
        sql = str(getattr(statement, "text", statement)).lower()
        params = params or {}
        with self.lock:
            if "pg_advisory_xact_lock" in sql:
                return _FakeResult()
            if sql.strip().startswith("select") and "status = 'ready'" in sql and "from qis_backtest_runs" in sql:
                ck = params.get("ck") or params.get("cache_key")
                row = self.runs.get(ck)
                if row and row.get("status") == "READY":
                    return _FakeResult(_FakeRow(row))
                # params_json path
                if "params_json" in sql:
                    for r in self.runs.values():
                        if r.get("status") != "READY":
                            continue
                        p = r.get("params_json") or {}
                        if isinstance(p, str):
                            p = json.loads(p)
                        if (
                            p.get("strategy_id") == params.get("sid")
                            and int(p.get("z_window") or -1) == int(params.get("zw") or -2)
                        ):
                            return _FakeResult(_FakeRow(r))
                return _FakeResult(None)
            if "select status from qis_backtest_runs" in sql:
                ck = params.get("ck")
                row = self.runs.get(ck)
                if not row:
                    return _FakeResult(None)
                return _FakeResult((row["status"],))
            if "insert into qis_backtest_runs" in sql:
                ck = params["cache_key"]
                self.runs[ck] = {
                    "run_id": params["run_id"],
                    "cache_key": ck,
                    "data_watermark": params["data_watermark"],
                    "engine_version": params["engine_version"],
                    "params_json": json.loads(params["params_json"])
                    if isinstance(params["params_json"], str)
                    else params["params_json"],
                    "summary_metrics": {},
                    "ledger_gcs_uri": params.get("ledger_gcs_uri"),
                    "status": "RUNNING" if "'running'" in sql or params.get("status") == "RUNNING" else "READY",
                    "payload_json": json.loads(params["payload_json"])
                    if params.get("payload_json") and isinstance(params.get("payload_json"), str)
                    else params.get("payload_json") or {},
                    "hit_count": int(params.get("hit_count") or 0),
                }
                # Detect RUNNING insert (no payload)
                if params.get("summary_metrics") == "{}" and not params.get("payload_json"):
                    self.runs[ck]["status"] = "RUNNING"
                elif params.get("payload_json"):
                    self.runs[ck]["status"] = "READY"
                return _FakeResult()
            if "update qis_backtest_runs" in sql and "status = 'ready'" in sql:
                rid = params["run_id"]
                for ck, row in self.runs.items():
                    if str(row["run_id"]) == str(rid):
                        row["status"] = "READY"
                        row["payload_json"] = json.loads(params["payload_json"]) if isinstance(params["payload_json"], str) else params["payload_json"]
                        row["summary_metrics"] = json.loads(params["summary_metrics"]) if isinstance(params["summary_metrics"], str) else params["summary_metrics"]
                        row["ledger_gcs_uri"] = params.get("ledger_gcs_uri") or row.get("ledger_gcs_uri")
                        row["data_watermark"] = params.get("data_watermark", row["data_watermark"])
                        break
                return _FakeResult()
            if "update qis_backtest_runs" in sql and "failed" in sql:
                ck = params.get("ck")
                if ck in self.runs and self.runs[ck]["status"] == "RUNNING":
                    self.runs[ck]["status"] = "FAILED"
                return _FakeResult()
            if "update qis_backtest_runs" in sql and "hit_count" in sql:
                rid = str(params["run_id"])
                for row in self.runs.values():
                    if str(row["run_id"]) == rid:
                        row["hit_count"] = int(row.get("hit_count") or 0) + 1
                return _FakeResult()
            if "delete from qis_daily_nav" in sql:
                self.nav[str(params["rid"])] = []
                return _FakeResult()
            if "insert into qis_daily_nav" in sql:
                # executemany list or single
                batch = params if isinstance(params, list) else [params]
                for p in batch:
                    rid = str(p["run_id"])
                    self.nav.setdefault(rid, []).append(p)
                return _FakeResult()
            if "from qis_daily_nav" in sql:
                rid = str(params["rid"])
                rows = []
                for p in self.nav.get(rid, []):
                    rows.append(
                        _FakeRow(
                            {
                                "trade_date": p["trade_date"],
                                "nav": p["nav"],
                                "daily_pnl": p.get("daily_pnl"),
                                "delta_pnl": None,
                                "gamma_pnl": None,
                                "vega_pnl": None,
                                "theta_pnl": None,
                                "regime_state": None,
                            }
                        )
                    )
                return _FakeResult(rows=rows)
            if "select run_id, status" in sql:
                ck = params.get("ck")
                row = self.runs.get(ck)
                if row:
                    return _FakeResult(_FakeRow({"run_id": row["run_id"], "status": row["status"]}))
                return _FakeResult(None)
        return _FakeResult()


@pytest.fixture()
def pg_stack(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@localhost/testdb")
    monkeypatch.setenv("ENABLE_LOCAL_FALLBACK", "true")
    monkeypatch.delenv("GCS_BUCKET_NAME", raising=False)
    monkeypatch.setenv("LOCAL_CACHE_DIR", str(tmp_path / "gcs_cache"))
    monkeypatch.setenv("ENGINE_VERSION", "v1.0.0")

    fake = _InMemoryPG()

    import importlib

    import config.storage_config as sc
    from storage.qis_hot_cache import reset_all_storage_caches

    reset_all_storage_caches()
    importlib.reload(sc)

    import storage.qis_hot_cache as hc
    importlib.reload(hc)

    class _Eng:
        def begin(self):
            return fake

        def connect(self):
            return fake

    import db.session as sess

    monkeypatch.setattr(sess, "get_sync_engine", lambda: _Eng())

    return fake, hc


def test_l1_l2_hit_and_lazy_ledger(pg_stack, tmp_path: Path, monkeypatch):
    fake, hc = pg_stack
    # Local ledger via GCS manager file:// fallback
    payload = {
        "strategy_id": "equity_3_6_calendar_vol_300",
        "summary": {"start": "2024-01-01", "end": "2024-01-03", "final_nav_multiple": 1.1},
        "nav": [
            {"d": "2024-01-01", "nav": 1.0, "sos": 0},
            {"d": "2024-01-02", "nav": 1.01, "sos": 0},
            {"d": "2024-01-03", "nav": 1.02, "sos": 0},
        ],
        "position_pnl_ledger": [
            {"trade_date": "2024-01-02", "ticker": "IF", "total_pnl": 1.0}
        ],
        "trade_blotter": [{"trade_date": "2024-01-02", "ticker": "IF", "qty": 1}],
    }
    run_id = hc.pg_put_cached(
        strategy_id="equity_3_6_calendar_vol_300",
        z_window=252,
        initial_nav=1e8,
        src_key="2024-01-03",
        payload=dict(payload),
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
    )
    assert run_id
    # Clear L1 to force L2
    hc.reset_l1_caches()
    hit = hc.pg_get_cached(
        strategy_id="equity_3_6_calendar_vol_300",
        z_window=252,
        initial_nav=1e8,
        src_key="2024-01-03",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
        claim_on_miss=False,
    )
    assert hit is not None
    assert hit["_pg_meta"]["run_id"] == run_id
    assert "position_pnl_ledger" not in hit  # lazy by default

    bundle = hc.pg_ledger_bundle(
        strategy_id="equity_3_6_calendar_vol_300",
        z_window=252,
        initial_nav=1e8,
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
        src_key="2024-01-03",
    )
    assert bundle is not None
    assert len(bundle["position_pnl_ledger"]) == 1

    # L1 hit
    hit2 = hc.pg_get_cached(
        strategy_id="equity_3_6_calendar_vol_300",
        z_window=252,
        initial_nav=1e8,
        src_key="2024-01-03",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
        claim_on_miss=False,
    )
    assert hit2 is not None
    assert hit2["_pg_meta"].get("l1") is True


def test_stampede_running_to_ready_and_failed(pg_stack, monkeypatch):
    fake, hc = pg_stack
    hc._POLL_INTERVAL_S = 0.01
    hc._POLL_TIMEOUT_S = 2.0

    # First caller claims
    miss = hc.pg_get_cached(
        strategy_id="equity_3_6_calendar_vol_300",
        z_window=252,
        initial_nav=1e8,
        src_key="wm-stampede",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="regime",
        claim_on_miss=True,
    )
    assert miss is None
    # Exactly one RUNNING
    running = [r for r in fake.runs.values() if r["status"] == "RUNNING"]
    assert len(running) == 1

    def _finalize():
        time.sleep(0.05)
        hc.pg_put_cached(
            strategy_id="equity_3_6_calendar_vol_300",
            z_window=252,
            initial_nav=1e8,
            src_key="wm-stampede",
            payload={
                "summary": {"start": "2024-01-01", "end": "2024-01-02"},
                "nav": [{"d": "2024-01-01", "nav": 1.0, "sos": 0}],
            },
            tenor_pair="3M-6M",
            side_mode="both",
            spread_mode="iv",
            signal_mode="regime",
        )

    t = threading.Thread(target=_finalize)
    t.start()
    # Second caller should poll until READY
    hit = hc.pg_get_cached(
        strategy_id="equity_3_6_calendar_vol_300",
        z_window=252,
        initial_nav=1e8,
        src_key="wm-stampede",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="regime",
        claim_on_miss=True,
    )
    t.join()
    assert hit is not None
    assert hit["_pg_meta"]["run_id"]

    # FAILED path
    miss2 = hc.pg_get_cached(
        strategy_id="other_strategy",
        z_window=252,
        initial_nav=1e8,
        src_key="wm-fail",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
        claim_on_miss=True,
    )
    assert miss2 is None
    hc.pg_mark_failed(
        strategy_id="other_strategy",
        z_window=252,
        initial_nav=1e8,
        src_key="wm-fail",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
    )
    stalled = hc.pg_get_cached(
        strategy_id="other_strategy",
        z_window=252,
        initial_nav=1e8,
        src_key="wm-fail",
        tenor_pair="3M-6M",
        side_mode="both",
        spread_mode="iv",
        signal_mode="quantile",
        claim_on_miss=False,
    )
    assert stalled is None
    statuses = {r["status"] for r in fake.runs.values() if r["params_json"].get("strategy_id") == "other_strategy" or (isinstance(r["params_json"], dict) and r["params_json"].get("strategy_id") == "other_strategy")}
    # After FAILED + claim_on_miss False, no READY
    assert "FAILED" in {r["status"] for r in fake.runs.values()}


def test_gcs_resolve_dataset_local_first(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LIVE_DATA_DIR", str(tmp_path / "live"))
    monkeypatch.setenv("LOCAL_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("GCS_BUCKET_NAME", raising=False)
    data = tmp_path / "repo_data"
    data.mkdir()
    f = data / "rates_eod.parquet"
    f.write_bytes(b"PAR1")

    from config.storage_config import StorageSettings
    from storage.gcs_client import GCSStorageManager

    mgr = GCSStorageManager(StorageSettings(GCS_BUCKET_NAME=None, LOCAL_CACHE_DIR=str(tmp_path / "cache")))
    # Point candidates via monkeypatch on resolve internals — call with a path that exists in CLSA data if present
    # Create under expected CLSA_EQD/data relative layout by writing into LOCAL only after miss:
    with pytest.raises(FileNotFoundError):
        mgr.resolve_dataset_path("definitely_missing_xyz.parquet")

    # upload/download ledger local fallback
    uri = mgr.upload_qis_ledger("run-1", {"position_pnl_ledger": [{"t": 1}], "trade_blotter": []})
    assert uri.startswith("file://")
    blob = mgr.download_qis_ledger(uri)
    assert blob["position_pnl_ledger"][0]["t"] == 1


def test_attach_cache_meta_optional_fields():
    from api.v1.qis_results_store import attach_cache_meta

    out = attach_cache_meta(
        {"strategy_id": "x", "_pg_meta": {"run_id": "abc", "data_watermark": "2024-01-01"}},
        hit=True,
        source="db",
        source_key="src",
    )
    assert "_pg_meta" not in out
    assert out["_cache"]["cache_hit"] is True
    assert out["_cache"]["run_id"] == "abc"
    assert out["_cache"]["data_watermark"] == "2024-01-01"


def test_pg_ledger_miss_does_not_open_sqlite(monkeypatch, tmp_path: Path):
    """When Postgres is on, ledger miss must not fall through to empty local sqlite."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@localhost/testdb")
    monkeypatch.setenv("ENABLE_LOCAL_FALLBACK", "false")
    monkeypatch.delenv("GCS_BUCKET_NAME", raising=False)

    import importlib

    import config.storage_config as sc
    from storage.qis_hot_cache import reset_all_storage_caches

    reset_all_storage_caches()
    importlib.reload(sc)
    import api.v1.qis_results_store as qrs

    importlib.reload(qrs)

    def _boom(*_a, **_k):
        raise AssertionError("sqlite connect must not run in PG mode")

    monkeypatch.setattr(qrs, "connect", _boom)
    monkeypatch.setattr(
        qrs,
        "_pg_ledger_rows",
        lambda *a, **k: {},  # PG-on miss sentinel (empty bundle)
    )

    assert qrs.ledger_dates("csi300_vol_rv", 252, 1e8, "IO-IF", "both", "iv", "sig", src_key="wm") == []
    day = qrs.ledger_day(
        "csi300_vol_rv", 252, 1e8, "IO-IF", "both", "iv", "sig", "2024-01-02", src_key="wm"
    )
    assert day == {"rows": [], "blotter": []}
    assert qrs.ledger_aggregate(
        "csi300_vol_rv", 252, 1e8, "IO-IF", "both", "iv", "sig", src_key="wm"
    ) == []
