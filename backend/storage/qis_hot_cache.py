"""L1 (TTL memory) + L2 (Cloud SQL) QIS hot-cache with stampede protection."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from cachetools import TTLCache
from sqlalchemy import text

from config.storage_config import get_storage_settings, reset_storage_settings_cache
from storage.cache_key import (
    compute_data_watermark,
    make_cache_key,
    strategy_params_from_dims,
    universe_code_from_strategy,
)
from storage.gcs_client import get_gcs_manager, reset_gcs_manager

# L1 process-local cache
_L1: TTLCache = TTLCache(maxsize=100, ttl=900)
_LEDGER_L1: TTLCache = TTLCache(maxsize=32, ttl=300)

_POLL_INTERVAL_S = 0.25
# Wait nearly the Cloud Run request budget so followers share one compute
# instead of stampeding (Vol RV OTM4 cold start can exceed several minutes).
_POLL_TIMEOUT_S = 540.0
# Only reclaim a RUNNING claim if the writer is almost certainly dead.
_STALE_RUNNING_S = 900.0


class QisCacheStillRunning(Exception):
    """Another worker holds RUNNING for this cache_key; caller should 503+retry."""

    def __init__(self, cache_key: str, waited_s: float) -> None:
        self.cache_key = cache_key
        self.waited_s = waited_s
        super().__init__(
            f"QIS cache still RUNNING for {cache_key[:16]}… after {waited_s:.0f}s"
        )


def reset_l1_caches() -> None:
    _L1.clear()
    _LEDGER_L1.clear()


def reset_all_storage_caches() -> None:
    reset_l1_caches()
    reset_storage_settings_cache()
    reset_gcs_manager()
    try:
        from db.session import reset_engines

        reset_engines()
    except Exception:
        pass


def _use_postgres() -> bool:
    settings = get_storage_settings()
    return bool(settings.use_postgres)


def _engine_version() -> str:
    return get_storage_settings().ENGINE_VERSION


def _advisory_key(cache_key: str) -> int:
    # signed 64-bit for pg_advisory_xact_lock
    h = hashlib.sha256(cache_key.encode("utf-8")).digest()[:8]
    return int.from_bytes(h, "big", signed=True)


def dims_to_cache_key(
    *,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    data_watermark: str,
    extra: Optional[Dict[str, Any]] = None,
) -> Tuple[str, dict, str]:
    params = strategy_params_from_dims(
        strategy_id=strategy_id,
        z_window=z_window,
        initial_nav=initial_nav,
        tenor_pair=tenor_pair,
        side_mode=side_mode,
        spread_mode=spread_mode,
        signal_mode=signal_mode,
        extra=extra,
    )
    wm = compute_data_watermark(fallback_source_key=data_watermark)
    key = make_cache_key(params, wm, _engine_version())
    return key, params, wm


def _extract_nav_rows(payload: Dict[str, Any]) -> List[dict]:
    nav = payload.get("nav") or payload.get("nav_daily") or []
    rows: List[dict] = []
    if not isinstance(nav, list):
        return rows
    prev = None
    for pt in nav:
        if not isinstance(pt, dict):
            continue
        d = str(pt.get("d") or pt.get("trade_date") or "")[:10]
        if not d:
            continue
        try:
            nav_v = float(pt.get("nav"))
        except (TypeError, ValueError):
            continue
        daily_pnl = None
        if prev is not None:
            daily_pnl = nav_v - prev
        rows.append(
            {
                "trade_date": d,
                "nav": nav_v,
                "daily_pnl": daily_pnl,
                "delta_pnl": pt.get("delta_pnl"),
                "gamma_pnl": pt.get("gamma_pnl"),
                "vega_pnl": pt.get("vega_pnl"),
                "theta_pnl": pt.get("theta_pnl"),
                "regime_state": pt.get("regime_state"),
            }
        )
        prev = nav_v
    return rows


def _summary_dates(payload: Dict[str, Any], nav_rows: List[dict]) -> Tuple[date, date]:
    summary = payload.get("summary") or {}
    start_s = str(summary.get("start") or (nav_rows[0]["trade_date"] if nav_rows else "1970-01-01"))[:10]
    end_s = str(summary.get("end") or (nav_rows[-1]["trade_date"] if nav_rows else "1970-01-01"))[:10]
    try:
        start = date.fromisoformat(start_s)
    except ValueError:
        start = date(1970, 1, 1)
    try:
        end = date.fromisoformat(end_s)
    except ValueError:
        end = start
    return start, end


def _payload_from_row(
    row: Any,
    nav_rows: List[dict],
    *,
    include_ledger: bool = False,
) -> Dict[str, Any]:
    mapping = dict(row._mapping) if hasattr(row, "_mapping") else dict(row)
    payload = mapping.get("payload_json") or {}
    if isinstance(payload, str):
        payload = json.loads(payload)
    payload = dict(payload or {})
    if nav_rows and "nav" not in payload:
        payload["nav"] = [
            {"d": r["trade_date"], "nav": r["nav"], "sos": 0.0} for r in nav_rows
        ]
    if include_ledger and mapping.get("ledger_gcs_uri"):
        uri = mapping["ledger_gcs_uri"]
        if uri in _LEDGER_L1:
            ledger_blob = _LEDGER_L1[uri]
        else:
            mgr = get_gcs_manager()
            ledger_blob = mgr.download_qis_ledger(uri)
            _LEDGER_L1[uri] = ledger_blob
        if isinstance(ledger_blob, dict):
            if "position_pnl_ledger" in ledger_blob:
                payload["position_pnl_ledger"] = ledger_blob["position_pnl_ledger"]
            if "trade_blotter" in ledger_blob:
                payload["trade_blotter"] = ledger_blob["trade_blotter"]
        elif isinstance(ledger_blob, list):
            payload["position_pnl_ledger"] = ledger_blob
    return payload


def _touch_hit(conn, run_id: str) -> None:
    conn.execute(
        text(
            """
            UPDATE qis_backtest_runs
               SET hit_count = hit_count + 1,
                   last_accessed_at = NOW()
             WHERE run_id = :run_id
            """
        ),
        {"run_id": run_id},
    )


def _fetch_ready(conn, cache_key: str) -> Optional[Any]:
    return conn.execute(
        text(
            """
            SELECT run_id, cache_key, data_watermark, engine_version, params_json,
                   summary_metrics, ledger_gcs_uri, status, payload_json, hit_count
              FROM qis_backtest_runs
             WHERE cache_key = :ck AND status = 'READY'
             ORDER BY created_at DESC
             LIMIT 1
            """
        ),
        {"ck": cache_key},
    ).fetchone()


def _fetch_nav(conn, run_id: str) -> List[dict]:
    rows = conn.execute(
        text(
            """
            SELECT trade_date, nav, daily_pnl, delta_pnl, gamma_pnl, vega_pnl, theta_pnl, regime_state
              FROM qis_daily_nav
             WHERE run_id = :rid
             ORDER BY trade_date
            """
        ),
        {"rid": run_id},
    ).fetchall()
    out = []
    for r in rows:
        m = dict(r._mapping)
        td = m["trade_date"]
        out.append(
            {
                "trade_date": td.isoformat() if hasattr(td, "isoformat") else str(td)[:10],
                "nav": float(m["nav"]),
                "daily_pnl": m["daily_pnl"],
                "delta_pnl": m["delta_pnl"],
                "gamma_pnl": m["gamma_pnl"],
                "vega_pnl": m["vega_pnl"],
                "theta_pnl": m["theta_pnl"],
                "regime_state": m["regime_state"],
            }
        )
    return out


def _status_for_key(conn, cache_key: str) -> Optional[str]:
    row = conn.execute(
        text(
            """
            SELECT status FROM qis_backtest_runs
             WHERE cache_key = :ck
             ORDER BY
               CASE status WHEN 'READY' THEN 0 WHEN 'RUNNING' THEN 1 ELSE 2 END,
               created_at DESC
             LIMIT 1
            """
        ),
        {"ck": cache_key},
    ).fetchone()
    return None if row is None else str(row[0])


def _poll_ready(cache_key: str, timeout_s: float = _POLL_TIMEOUT_S) -> Optional[Dict[str, Any]]:
    from db.session import get_sync_engine

    engine = get_sync_engine()
    t0 = time.monotonic()
    deadline = t0 + timeout_s
    while time.monotonic() < deadline:
        with engine.begin() as conn:
            row = _fetch_ready(conn, cache_key)
            if row is not None:
                nav = _fetch_nav(conn, str(row._mapping["run_id"]))
                _touch_hit(conn, str(row._mapping["run_id"]))
                payload = _payload_from_row(row, nav)
                meta = {
                    "run_id": str(row._mapping["run_id"]),
                    "data_watermark": str(row._mapping["data_watermark"]),
                    "cache_key": cache_key,
                }
                payload["_pg_meta"] = meta
                _L1[cache_key] = payload
                return payload
            st = _status_for_key(conn, cache_key)
            if st == "FAILED" or st is None:
                return None
        time.sleep(_POLL_INTERVAL_S)
    waited = time.monotonic() - t0
    # Reclaim only if RUNNING looks abandoned; otherwise tell caller to retry
    # without starting a second engine (avoids OTM4 600s stampede).
    with engine.begin() as conn:
        row = conn.execute(
            text(
                """
                SELECT EXTRACT(EPOCH FROM (NOW() - COALESCE(created_at, NOW()))) AS age_s
                  FROM qis_backtest_runs
                 WHERE cache_key = :ck AND status = 'RUNNING'
                 ORDER BY created_at ASC
                 LIMIT 1
                """
            ),
            {"ck": cache_key},
        ).fetchone()
        age_s = float(row[0]) if row is not None and row[0] is not None else 0.0
        if age_s >= _STALE_RUNNING_S:
            conn.execute(
                text(
                    """
                    UPDATE qis_backtest_runs
                       SET status = 'FAILED', last_accessed_at = NOW()
                     WHERE cache_key = :ck AND status = 'RUNNING'
                    """
                ),
                {"ck": cache_key},
            )
            _L1.pop(cache_key, None)
            return None
    raise QisCacheStillRunning(cache_key, waited)


def pg_get_cached(
    *,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    src_key: str,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    include_ledger: bool = False,
    claim_on_miss: bool = True,
) -> Optional[Dict[str, Any]]:
    """L1 → L2 READY hit; RUNNING → poll; miss → optional RUNNING claim then None."""
    if not _use_postgres():
        return None

    cache_key, params, wm = dims_to_cache_key(
        strategy_id=strategy_id,
        z_window=z_window,
        initial_nav=initial_nav,
        tenor_pair=tenor_pair,
        side_mode=side_mode,
        spread_mode=spread_mode,
        signal_mode=signal_mode,
        data_watermark=src_key,
    )

    if cache_key in _L1 and not include_ledger:
        hit = dict(_L1[cache_key])
        hit["_pg_meta"] = {
            **(hit.get("_pg_meta") or {}),
            "cache_key": cache_key,
            "data_watermark": wm,
            "l1": True,
        }
        return hit

    from db.session import get_sync_engine

    engine = get_sync_engine()
    st: Optional[str] = None
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _advisory_key(cache_key)})
        row = _fetch_ready(conn, cache_key)
        if row is not None:
            nav = _fetch_nav(conn, str(row._mapping["run_id"]))
            _touch_hit(conn, str(row._mapping["run_id"]))
            payload = _payload_from_row(row, nav, include_ledger=include_ledger)
            payload["_pg_meta"] = {
                "run_id": str(row._mapping["run_id"]),
                "data_watermark": str(row._mapping["data_watermark"]),
                "cache_key": cache_key,
            }
            _L1[cache_key] = {
                k: v
                for k, v in payload.items()
                if k not in ("position_pnl_ledger", "trade_blotter")
            }
            return payload

        st = _status_for_key(conn, cache_key)
        if st == "RUNNING":
            # release lock by ending transaction, then poll outside
            pass
        elif claim_on_miss:
            run_id = uuid.uuid4()
            start = date(1970, 1, 1)
            conn.execute(
                text(
                    """
                    INSERT INTO qis_backtest_runs (
                      run_id, cache_key, strategy_type, universe_code,
                      start_date, end_date, data_watermark, engine_version,
                      params_json, summary_metrics, status, hit_count
                    ) VALUES (
                      :run_id, :cache_key, :strategy_type, :universe_code,
                      :start_date, :end_date, :data_watermark, :engine_version,
                      CAST(:params_json AS jsonb), CAST(:summary_metrics AS jsonb),
                      'RUNNING', 0
                    )
                    """
                ),
                {
                    "run_id": str(run_id),
                    "cache_key": cache_key,
                    "strategy_type": str(strategy_id)[:48],
                    "universe_code": universe_code_from_strategy(strategy_id)[:32],
                    "start_date": start,
                    "end_date": start,
                    "data_watermark": wm[:128],
                    "engine_version": _engine_version()[:16],
                    "params_json": json.dumps(params),
                    "summary_metrics": json.dumps({}),
                },
            )
            return None

    if st == "RUNNING":
        return _poll_ready(cache_key)
    return None


def pg_put_cached(
    *,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    src_key: str,
    payload: Dict[str, Any],
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
) -> str:
    """Finalize RUNNING→READY (or insert READY) and upload ledger to GCS/local."""
    cache_key, params, wm = dims_to_cache_key(
        strategy_id=strategy_id,
        z_window=z_window,
        initial_nav=initial_nav,
        tenor_pair=tenor_pair,
        side_mode=side_mode,
        spread_mode=spread_mode,
        signal_mode=signal_mode,
        data_watermark=src_key,
    )

    clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
    ledger_rows = clean.pop("position_pnl_ledger", None)
    blotter_rows = clean.pop("trade_blotter", None)
    payload.pop("position_pnl_ledger", None)
    payload.pop("trade_blotter", None)
    if isinstance(clean.get("ledger"), dict):
        payload["ledger"] = clean["ledger"]

    nav_rows = _extract_nav_rows(clean)
    start, end = _summary_dates(clean, nav_rows)
    summary = clean.get("summary") or clean.get("metrics") or {}
    if not isinstance(summary, dict):
        summary = {"value": summary}

    from db.session import get_sync_engine
    import logging

    log = logging.getLogger("clsa.qis_hot_cache")
    engine = get_sync_engine()
    settings = get_storage_settings()

    # Resolve run_id first (short txn), upload ledger outside PG txn, then READY.
    run_id: Optional[str] = None
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _advisory_key(cache_key)})
        existing = conn.execute(
            text(
                """
                SELECT run_id, status FROM qis_backtest_runs
                 WHERE cache_key = :ck
                 ORDER BY
                   CASE status WHEN 'RUNNING' THEN 0 WHEN 'READY' THEN 1 ELSE 2 END,
                   created_at DESC
                 LIMIT 1
                """
            ),
            {"ck": cache_key},
        ).fetchone()
        if existing is not None:
            run_id = str(existing._mapping["run_id"])
        else:
            run_id = str(uuid.uuid4())

    mgr = get_gcs_manager()
    ledger_uri = None
    if ledger_rows is not None or blotter_rows is not None:
        if settings.use_postgres and not settings.use_gcs:
            log.warning(
                "QIS ledger upload with Postgres but no GCS_BUCKET_NAME — "
                "writing file:// URI (not visible across Cloud Run instances)"
            )
        ledger_uri = mgr.upload_qis_ledger(
            run_id,
            {
                "position_pnl_ledger": list(ledger_rows or []),
                "trade_blotter": list(blotter_rows or []),
            },
        )

    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _advisory_key(cache_key)})
        # Re-check in case another writer finished while we uploaded.
        existing = conn.execute(
            text(
                """
                SELECT run_id, status FROM qis_backtest_runs
                 WHERE cache_key = :ck
                 ORDER BY
                   CASE status WHEN 'RUNNING' THEN 0 WHEN 'READY' THEN 1 ELSE 2 END,
                   created_at DESC
                 LIMIT 1
                """
            ),
            {"ck": cache_key},
        ).fetchone()
        if existing is not None:
            run_id = str(existing._mapping["run_id"])

        if existing is not None:
            conn.execute(
                text(
                    """
                    UPDATE qis_backtest_runs SET
                      status = 'READY',
                      start_date = :start_date,
                      end_date = :end_date,
                      data_watermark = :data_watermark,
                      engine_version = :engine_version,
                      params_json = CAST(:params_json AS jsonb),
                      summary_metrics = CAST(:summary_metrics AS jsonb),
                      payload_json = CAST(:payload_json AS jsonb),
                      ledger_gcs_uri = COALESCE(:ledger_gcs_uri, ledger_gcs_uri),
                      hit_count = GREATEST(hit_count, 1),
                      last_accessed_at = NOW()
                    WHERE run_id = :run_id
                    """
                ),
                {
                    "run_id": run_id,
                    "start_date": start,
                    "end_date": end,
                    "data_watermark": wm[:128],
                    "engine_version": _engine_version()[:16],
                    "params_json": json.dumps(params),
                    "summary_metrics": json.dumps(summary, default=str),
                    "payload_json": json.dumps(clean, default=str),
                    "ledger_gcs_uri": ledger_uri,
                },
            )
            conn.execute(text("DELETE FROM qis_daily_nav WHERE run_id = :rid"), {"rid": run_id})
        else:
            conn.execute(
                text(
                    """
                    INSERT INTO qis_backtest_runs (
                      run_id, cache_key, strategy_type, universe_code,
                      start_date, end_date, data_watermark, engine_version,
                      params_json, summary_metrics, payload_json, ledger_gcs_uri,
                      status, hit_count
                    ) VALUES (
                      :run_id, :cache_key, :strategy_type, :universe_code,
                      :start_date, :end_date, :data_watermark, :engine_version,
                      CAST(:params_json AS jsonb), CAST(:summary_metrics AS jsonb),
                      CAST(:payload_json AS jsonb), :ledger_gcs_uri,
                      'READY', 1
                    )
                    """
                ),
                {
                    "run_id": run_id,
                    "cache_key": cache_key,
                    "strategy_type": str(strategy_id)[:48],
                    "universe_code": universe_code_from_strategy(strategy_id)[:32],
                    "start_date": start,
                    "end_date": end,
                    "data_watermark": wm[:128],
                    "engine_version": _engine_version()[:16],
                    "params_json": json.dumps(params),
                    "summary_metrics": json.dumps(summary, default=str),
                    "payload_json": json.dumps(clean, default=str),
                    "ledger_gcs_uri": ledger_uri,
                },
            )

        if nav_rows:
            conn.execute(
                text(
                    """
                    INSERT INTO qis_daily_nav (
                      run_id, trade_date, nav, daily_pnl, delta_pnl, gamma_pnl,
                      vega_pnl, theta_pnl, regime_state
                    ) VALUES (
                      :run_id, :trade_date, :nav, :daily_pnl, :delta_pnl, :gamma_pnl,
                      :vega_pnl, :theta_pnl, :regime_state
                    )
                    ON CONFLICT (run_id, trade_date) DO UPDATE SET
                      nav = EXCLUDED.nav,
                      daily_pnl = EXCLUDED.daily_pnl
                    """
                ),
                [
                    {
                        "run_id": run_id,
                        "trade_date": r["trade_date"],
                        "nav": r["nav"],
                        "daily_pnl": r["daily_pnl"],
                        "delta_pnl": r["delta_pnl"],
                        "gamma_pnl": r["gamma_pnl"],
                        "vega_pnl": r["vega_pnl"],
                        "theta_pnl": r["theta_pnl"],
                        "regime_state": r["regime_state"],
                    }
                    for r in nav_rows
                ],
            )

    stored = dict(clean)
    stored["_pg_meta"] = {
        "run_id": run_id,
        "data_watermark": wm,
        "cache_key": cache_key,
    }
    _L1[cache_key] = stored
    return run_id or ""


def pg_mark_failed(
    *,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    src_key: str,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
) -> None:
    if not _use_postgres():
        return
    cache_key, _, wm = dims_to_cache_key(
        strategy_id=strategy_id,
        z_window=z_window,
        initial_nav=initial_nav,
        tenor_pair=tenor_pair,
        side_mode=side_mode,
        spread_mode=spread_mode,
        signal_mode=signal_mode,
        data_watermark=src_key,
    )
    from db.session import get_sync_engine

    engine = get_sync_engine()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE qis_backtest_runs
                   SET status = 'FAILED', last_accessed_at = NOW()
                 WHERE cache_key = :ck AND status = 'RUNNING'
                """
            ),
            {"ck": cache_key},
        )
    _L1.pop(cache_key, None)


def pg_list_cached() -> list:
    if not _use_postgres():
        return []
    from db.session import get_sync_engine

    engine = get_sync_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT strategy_type, params_json, data_watermark, created_at,
                       pg_column_size(payload_json) AS bytes, status, cache_key, run_id
                  FROM qis_backtest_runs
                 WHERE status = 'READY'
                 ORDER BY created_at DESC
                 LIMIT 500
                """
            )
        ).fetchall()
    out = []
    for r in rows:
        m = dict(r._mapping)
        params = m.get("params_json") or {}
        if isinstance(params, str):
            params = json.loads(params)
        out.append(
            {
                "strategy_id": params.get("strategy_id") or m["strategy_type"],
                "z_window": params.get("z_window"),
                "initial_nav": params.get("initial_nav"),
                "tenor_pair": params.get("tenor_pair"),
                "side_mode": params.get("side_mode"),
                "spread_mode": params.get("spread_mode"),
                "signal_mode": params.get("signal_mode"),
                "source_key": m["data_watermark"],
                "updated_at": m["created_at"].isoformat()
                if hasattr(m["created_at"], "isoformat")
                else str(m["created_at"]),
                "bytes": m["bytes"],
                "run_id": str(m["run_id"]),
                "cache_key": m["cache_key"],
            }
        )
    return out


def pg_find_ready_by_params(
    *,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    src_key: Optional[str] = None,
) -> Optional[Any]:
    from db.session import get_sync_engine

    engine = get_sync_engine()
    with engine.connect() as conn:
        if src_key:
            cache_key, _, _ = dims_to_cache_key(
                strategy_id=strategy_id,
                z_window=z_window,
                initial_nav=initial_nav,
                tenor_pair=tenor_pair,
                side_mode=side_mode,
                spread_mode=spread_mode,
                signal_mode=signal_mode,
                data_watermark=src_key,
            )
            return _fetch_ready(conn, cache_key)
        return conn.execute(
            text(
                """
                SELECT run_id, cache_key, data_watermark, engine_version, params_json,
                       summary_metrics, ledger_gcs_uri, status, payload_json, hit_count
                  FROM qis_backtest_runs
                 WHERE status = 'READY'
                   AND params_json->>'strategy_id' = :sid
                   AND (params_json->>'z_window')::int = :zw
                   AND ABS((params_json->>'initial_nav')::float - :nav) < 1e-6
                   AND params_json->>'tenor_pair' = :tenor
                   AND params_json->>'side_mode' = :side
                   AND params_json->>'spread_mode' = :spread
                   AND params_json->>'signal_mode' = :signal
                 ORDER BY created_at DESC
                 LIMIT 1
                """
            ),
            {
                "sid": strategy_id,
                "zw": int(z_window),
                "nav": float(initial_nav),
                "tenor": str(tenor_pair),
                "side": str(side_mode),
                "spread": str(spread_mode),
                "signal": str(signal_mode),
            },
        ).fetchone()


def pg_ledger_bundle(
    *,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    src_key: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Download ledger/blotter for a READY run (lazy GCS)."""
    if not _use_postgres():
        return None
    row = pg_find_ready_by_params(
        strategy_id=strategy_id,
        z_window=z_window,
        initial_nav=initial_nav,
        tenor_pair=tenor_pair,
        side_mode=side_mode,
        spread_mode=spread_mode,
        signal_mode=signal_mode,
        src_key=src_key,
    )
    if row is None or not row._mapping.get("ledger_gcs_uri"):
        return None
    uri = row._mapping["ledger_gcs_uri"]
    if uri in _LEDGER_L1:
        blob = _LEDGER_L1[uri]
    else:
        blob = get_gcs_manager().download_qis_ledger(uri)
        _LEDGER_L1[uri] = blob
    if isinstance(blob, dict):
        return blob
    return {"position_pnl_ledger": blob, "trade_blotter": []}


def pg_get_run_by_id(run_id: str) -> Optional[Dict[str, Any]]:
    """Load READY/FAILED run header + daily NAV by UUID (read-only)."""
    if not _use_postgres() or not run_id:
        return None
    from db.session import get_sync_engine

    engine = get_sync_engine()
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT run_id, cache_key, strategy_type, universe_code,
                       start_date, end_date, data_watermark, engine_version,
                       params_json, summary_metrics, status, payload_json
                  FROM qis_backtest_runs
                 WHERE run_id = CAST(:rid AS uuid)
                 LIMIT 1
                """
            ),
            {"rid": str(run_id)},
        ).mappings().fetchone()
        if row is None:
            return None
        nav = _fetch_nav(conn, str(row["run_id"]))
        params = row["params_json"]
        summary = row["summary_metrics"]
        payload = row["payload_json"]
        if isinstance(params, str):
            import json as _json

            params = _json.loads(params)
        if isinstance(summary, str):
            import json as _json

            summary = _json.loads(summary)
        if isinstance(payload, str):
            import json as _json

            payload = _json.loads(payload)
        return {
            "run_id": str(row["run_id"]),
            "cache_key": row["cache_key"],
            "strategy_type": row["strategy_type"],
            "universe_code": row["universe_code"],
            "start_date": str(row["start_date"]),
            "end_date": str(row["end_date"]),
            "data_watermark": row["data_watermark"],
            "engine_version": row["engine_version"],
            "params": params or {},
            "summary": summary or {},
            "status": row["status"],
            "payload": payload or {},
            "nav_rows": nav,
        }
