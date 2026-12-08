#!/usr/bin/env python3
"""Upload local market files to GCS and migrate qis_results.sqlite → Cloud SQL.

Usage:
  DATABASE_URL=postgresql+psycopg://... \\
  GCS_BUCKET_NAME=clsa-eqd-data \\
  PYTHONPATH=backend python scripts/migrate_local_to_gcp.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DATA = ROOT / "data"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

MARKET_GLOBS = (
    "*.parquet",
    "commodity_*.sqlite",
    "cffex_vol.sqlite",
    "overseas_vol.sqlite",
    "qis_results.sqlite",
)


def _iter_market_files() -> list[Path]:
    files: list[Path] = []
    if not DATA.is_dir():
        return files
    seen = set()
    for pattern in MARKET_GLOBS:
        for p in DATA.glob(pattern):
            if p.is_file() and p.name not in seen:
                seen.add(p.name)
                files.append(p)
    return sorted(files)


def upload_market(dry_run: bool) -> int:
    from config.storage_config import get_storage_settings
    from storage.gcs_client import get_gcs_manager

    settings = get_storage_settings()
    if not settings.use_gcs:
        print("GCS_BUCKET_NAME unset; skipping market upload.")
        return 0
    mgr = get_gcs_manager(settings)
    n = 0
    for path in _iter_market_files():
        rel = path.name
        print(f"  upload market/{rel} ({path.stat().st_size / 1e6:.1f} MB)")
        if not dry_run:
            mgr.upload_market_file(rel, path)
        n += 1
    return n


def migrate_qis(dry_run: bool) -> int:
    from config.storage_config import get_storage_settings
    from storage.cache_key import (
        compute_data_watermark,
        make_cache_key,
        strategy_params_from_dims,
        universe_code_from_strategy,
    )
    from storage.gcs_client import get_gcs_manager
    from storage.qis_hot_cache import _extract_nav_rows, _summary_dates

    settings = get_storage_settings()
    if not settings.use_postgres:
        print("DATABASE_URL unset; skipping QIS sqlite → Postgres migration.")
        return 0

    sqlite_path = DATA / "qis_results.sqlite"
    if not sqlite_path.exists():
        print(f"No {sqlite_path}; nothing to migrate.")
        return 0

    from db.session import get_sync_engine
    from sqlalchemy import text
    import uuid

    conn_lite = sqlite3.connect(str(sqlite_path))
    rows = conn_lite.execute(
        """
        SELECT strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode,
               signal_mode, source_key, payload
          FROM qis_backtest_cache
        """
    ).fetchall()
    print(f"Migrating {len(rows)} QIS cache rows…")
    engine = get_sync_engine()
    mgr = get_gcs_manager(settings)
    migrated = 0
    for (
        strategy_id,
        z_window,
        initial_nav,
        tenor_pair,
        side_mode,
        spread_mode,
        signal_mode,
        source_key,
        payload_s,
    ) in rows:
        payload = json.loads(payload_s)
        # Pull side-table ledgers if present (older sqlite caches may lack these tables).
        tables = {
            r[0]
            for r in conn_lite.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        ledger_rows = []
        blotter_rows = []
        if "qis_position_ledger" in tables:
            ledger_rows = conn_lite.execute(
                """
                SELECT * FROM qis_position_ledger
                 WHERE strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=?
                   AND side_mode=? AND spread_mode=? AND signal_mode=?
                """,
                (
                    strategy_id,
                    z_window,
                    initial_nav,
                    tenor_pair,
                    side_mode,
                    spread_mode,
                    signal_mode,
                ),
            ).fetchall()
        if "qis_trade_blotter" in tables:
            blotter_rows = conn_lite.execute(
                """
                SELECT * FROM qis_trade_blotter
                 WHERE strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=?
                   AND side_mode=? AND spread_mode=? AND signal_mode=?
                 ORDER BY seq
                """,
                (
                    strategy_id,
                    z_window,
                    initial_nav,
                    tenor_pair,
                    side_mode,
                    spread_mode,
                    signal_mode,
                ),
            ).fetchall()
        ledger_dicts = []
        if ledger_rows:
            cols = [d[0] for d in conn_lite.execute("SELECT * FROM qis_position_ledger LIMIT 0").description]
            ledger_dicts = [dict(zip(cols, r)) for r in ledger_rows]
        blotter_dicts = []
        if blotter_rows:
            cols = [d[0] for d in conn_lite.execute("SELECT * FROM qis_trade_blotter LIMIT 0").description]
            blotter_dicts = [dict(zip(cols, r)) for r in blotter_rows]

        params = strategy_params_from_dims(
            strategy_id=strategy_id,
            z_window=int(z_window),
            initial_nav=float(initial_nav),
            tenor_pair=str(tenor_pair),
            side_mode=str(side_mode),
            spread_mode=str(spread_mode),
            signal_mode=str(signal_mode),
        )
        wm = compute_data_watermark(fallback_source_key=str(source_key))
        cache_key = make_cache_key(params, wm, settings.ENGINE_VERSION)
        nav_rows = _extract_nav_rows(payload)
        start, end = _summary_dates(payload, nav_rows)
        run_id = str(uuid.uuid4())
        ledger_uri = None
        if ledger_dicts or blotter_dicts:
            if not dry_run:
                ledger_uri = mgr.upload_qis_ledger(
                    run_id,
                    {
                        "position_pnl_ledger": ledger_dicts,
                        "trade_blotter": blotter_dicts,
                    },
                )
            else:
                ledger_uri = f"gs://dry-run/{run_id}/ledger.json.gz"

        print(f"  {strategy_id} / {signal_mode} → {cache_key[:12]}…")
        if dry_run:
            migrated += 1
            continue

        summary = payload.get("summary") or payload.get("metrics") or {}
        with engine.begin() as conn:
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
                    ON CONFLICT DO NOTHING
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
                    "engine_version": settings.ENGINE_VERSION[:16],
                    "params_json": json.dumps(params),
                    "summary_metrics": json.dumps(summary, default=str),
                    "payload_json": json.dumps(payload, default=str),
                    "ledger_gcs_uri": ledger_uri,
                },
            )
            # Partial unique is on READY cache_key — use DELETE+INSERT if conflict
            existing = conn.execute(
                text(
                    "SELECT run_id FROM qis_backtest_runs WHERE cache_key=:ck AND status='READY'"
                ),
                {"ck": cache_key},
            ).fetchone()
            if existing and str(existing[0]) != run_id:
                # already migrated
                conn.execute(text("DELETE FROM qis_backtest_runs WHERE run_id=:r"), {"r": run_id})
            elif nav_rows:
                for r in nav_rows:
                    conn.execute(
                        text(
                            """
                            INSERT INTO qis_daily_nav (
                              run_id, trade_date, nav, daily_pnl
                            ) VALUES (:run_id, :trade_date, :nav, :daily_pnl)
                            ON CONFLICT (run_id, trade_date) DO NOTHING
                            """
                        ),
                        {
                            "run_id": run_id,
                            "trade_date": r["trade_date"],
                            "nav": r["nav"],
                            "daily_pnl": r["daily_pnl"],
                        },
                    )
        migrated += 1

    conn_lite.close()
    return migrated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print("==> Market files → GCS")
    n_mkt = upload_market(args.dry_run)
    print(f"    {n_mkt} files")
    print("==> qis_results.sqlite → Postgres + GCS ledgers")
    n_qis = migrate_qis(args.dry_run)
    print(f"    {n_qis} rows")
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
