"""Persistent QIS backtest cache (SQLite local fallback + Cloud SQL/GCS tier)."""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[3]  # CLSA_EQD
REPO = ROOT.parent

_DB_CANDIDATES = [
    ROOT / "data" / "qis_results.sqlite",
    Path("/app/data/qis_results.sqlite"),
]

try:
    from data_paths import qis_results as _dp_qis
except Exception:  # pragma: no cover
    _dp_qis = None  # type: ignore

_DEFAULT_TENOR = "3M-6M"
_DEFAULT_SIDE = "both"
_DEFAULT_SPREAD = "iv"
_DEFAULT_SIGNAL = "quantile"


def _postgres_enabled() -> bool:
    try:
        from config.storage_config import get_storage_settings

        return bool(get_storage_settings().use_postgres)
    except Exception:
        return False


def _sqlite_fallback_allowed() -> bool:
    """SQLite QIS path only when Postgres is off and ENABLE_LOCAL_FALLBACK is on."""
    if _postgres_enabled():
        return False
    try:
        from config.storage_config import get_storage_settings

        return bool(get_storage_settings().ENABLE_LOCAL_FALLBACK)
    except Exception:
        return True

# Cross Calendar Carry sentinel PK fields (cost + engine + knobs in signal_mode).
CROSS_Z_WINDOW = 0
CROSS_TENOR = "listed-roll-v2"
CROSS_SIDE = "n/a"
CROSS_SPREAD = "n/a"
CROSS_ENGINE = "listed-roll-v2"
CROSS_OPEN_EVERY_N = 1
CROSS_N_ROLL = 2
CROSS_BUDGET_FRAC = 1.0 / 21.0
CROSS_SHORT_MIN_DTE = 5


def cost_sig(
    slippage: float = 0.0,
    fee: float = 0.0,
    engine: str = CROSS_ENGINE,
    *,
    open_every_n: int = CROSS_OPEN_EVERY_N,
    n_roll: int = CROSS_N_ROLL,
    budget_frac: float = CROSS_BUDGET_FRAC,
    short_min_dte: int = CROSS_SHORT_MIN_DTE,
) -> str:
    """Stable carry fingerprint; used as signal_mode so knobs do not collide."""
    return (
        f"{float(slippage):.8g}|{float(fee):.8g}|{engine}"
        f"|oe{int(open_every_n)}|nr{int(n_roll)}"
        f"|bf{float(budget_frac):.6g}|dte{int(short_min_dte)}"
    )


def attach_cache_meta(
    payload: Dict[str, Any],
    *,
    hit: bool,
    source: str,
    source_key: str,
    persisted: bool = False,
    tenor_pair: str = _DEFAULT_TENOR,
    side_mode: str = _DEFAULT_SIDE,
    spread_mode: str = _DEFAULT_SPREAD,
    signal_mode: str = _DEFAULT_SIGNAL,
    db: Optional[str] = None,
    run_id: Optional[str] = None,
    data_watermark: Optional[str] = None,
    cache_hit: Optional[bool] = None,
) -> Dict[str, Any]:
    pg_meta = {}
    clean_payload = payload
    if isinstance(payload, dict) and "_pg_meta" in payload:
        clean_payload = {k: v for k, v in payload.items() if k != "_pg_meta"}
        pg_meta = payload.get("_pg_meta") or {}
    meta: Dict[str, Any] = {
        "hit": bool(hit),
        "cache_hit": bool(hit if cache_hit is None else cache_hit),
        "source": source,
        "source_key": source_key,
        "tenor_pair": tenor_pair,
        "side_mode": side_mode,
        "spread_mode": spread_mode,
        "signal_mode": signal_mode,
    }
    wm = data_watermark or pg_meta.get("data_watermark") or source_key
    rid = run_id or pg_meta.get("run_id")
    if wm is not None:
        meta["data_watermark"] = wm
    if rid is not None:
        meta["run_id"] = str(rid)
    if persisted:
        meta["persisted"] = True
    if db:
        meta["db"] = db
    return {**clean_payload, "_cache": meta}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS qis_backtest_cache (
  strategy_id TEXT NOT NULL,
  z_window INTEGER NOT NULL,
  initial_nav REAL NOT NULL,
  tenor_pair TEXT NOT NULL DEFAULT '3M-6M',
  side_mode TEXT NOT NULL DEFAULT 'both',
  spread_mode TEXT NOT NULL DEFAULT 'iv',
  signal_mode TEXT NOT NULL DEFAULT 'quantile',
  source_key TEXT NOT NULL,
  payload TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode)
);
CREATE INDEX IF NOT EXISTS idx_qis_cache_src ON qis_backtest_cache(source_key);

CREATE TABLE IF NOT EXISTS qis_position_ledger (
  strategy_id TEXT NOT NULL,
  z_window INTEGER NOT NULL,
  initial_nav REAL NOT NULL,
  tenor_pair TEXT NOT NULL,
  side_mode TEXT NOT NULL,
  spread_mode TEXT NOT NULL,
  signal_mode TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  ticker TEXT NOT NULL,
  asset_type TEXT,
  leg_role TEXT,
  multiplier REAL,
  prev_close REAL,
  close_price REAL,
  prev_pos REAL,
  trade_qty REAL,
  avg_trade_price REAL,
  curr_pos REAL,
  holding_pnl REAL,
  trading_pnl REAL,
  total_pnl REAL,
  eod_notional REAL,
  eod_hedge_pt_delta REAL,
  eod_delta REAL,
  eod_gamma REAL,
  eod_vega REAL,
  eod_theta REAL,
  strike REAL,
  cp TEXT,
  expiry TEXT,
  spot REAL,
  forward REAL,
  PRIMARY KEY (
    strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode,
    trade_date, ticker
  )
);
CREATE INDEX IF NOT EXISTS idx_qis_ledger_date ON qis_position_ledger(strategy_id, signal_mode, trade_date);

CREATE TABLE IF NOT EXISTS qis_trade_blotter (
  strategy_id TEXT NOT NULL,
  z_window INTEGER NOT NULL,
  initial_nav REAL NOT NULL,
  tenor_pair TEXT NOT NULL,
  side_mode TEXT NOT NULL,
  spread_mode TEXT NOT NULL,
  signal_mode TEXT NOT NULL,
  seq INTEGER NOT NULL,
  trade_date TEXT NOT NULL,
  ticker TEXT NOT NULL,
  asset_type TEXT,
  leg_role TEXT,
  action_type TEXT,
  vintage_id TEXT,
  qty REAL,
  trade_price REAL,
  notional REAL,
  multiplier REAL,
  PRIMARY KEY (
    strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode, seq
  )
);
CREATE INDEX IF NOT EXISTS idx_qis_blotter_date ON qis_trade_blotter(strategy_id, signal_mode, trade_date, ticker);
"""


def results_db_path(create_parent: bool = True) -> Path:
    if _dp_qis is not None:
        try:
            p = _dp_qis()
            if create_parent:
                p.parent.mkdir(parents=True, exist_ok=True)
            return p
        except Exception:
            pass
    for p in _DB_CANDIDATES:
        if p.exists():
            return p
    # prefer local app data dir
    p = _DB_CANDIDATES[0]
    if create_parent:
        p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _migrate(conn: sqlite3.Connection) -> None:
    """Evolve PK: add tenor_pair → side_mode → spread_mode → signal_mode when missing."""
    cols = {
        r[1] for r in conn.execute("PRAGMA table_info(qis_backtest_cache)").fetchall()
    }
    if not cols:
        return
    if "tenor_pair" not in cols:
        conn.executescript(
            """
            CREATE TABLE qis_backtest_cache_v2 (
              strategy_id TEXT NOT NULL,
              z_window INTEGER NOT NULL,
              initial_nav REAL NOT NULL,
              tenor_pair TEXT NOT NULL DEFAULT '3M-6M',
              source_key TEXT NOT NULL,
              payload TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (strategy_id, z_window, initial_nav, tenor_pair)
            );
            INSERT INTO qis_backtest_cache_v2
              (strategy_id, z_window, initial_nav, tenor_pair, source_key, payload, updated_at)
            SELECT strategy_id, z_window, initial_nav, '3M-6M', source_key, payload, updated_at
              FROM qis_backtest_cache;
            DROP TABLE qis_backtest_cache;
            ALTER TABLE qis_backtest_cache_v2 RENAME TO qis_backtest_cache;
            CREATE INDEX IF NOT EXISTS idx_qis_cache_src ON qis_backtest_cache(source_key);
            """
        )
        conn.commit()
        cols = {
            r[1]
            for r in conn.execute("PRAGMA table_info(qis_backtest_cache)").fetchall()
        }
    if "side_mode" not in cols:
        conn.executescript(
            """
            CREATE TABLE qis_backtest_cache_v3 (
              strategy_id TEXT NOT NULL,
              z_window INTEGER NOT NULL,
              initial_nav REAL NOT NULL,
              tenor_pair TEXT NOT NULL DEFAULT '3M-6M',
              side_mode TEXT NOT NULL DEFAULT 'both',
              source_key TEXT NOT NULL,
              payload TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (strategy_id, z_window, initial_nav, tenor_pair, side_mode)
            );
            INSERT INTO qis_backtest_cache_v3
              (strategy_id, z_window, initial_nav, tenor_pair, side_mode,
               source_key, payload, updated_at)
            SELECT strategy_id, z_window, initial_nav, tenor_pair, 'both',
                   source_key, payload, updated_at
              FROM qis_backtest_cache;
            DROP TABLE qis_backtest_cache;
            ALTER TABLE qis_backtest_cache_v3 RENAME TO qis_backtest_cache;
            CREATE INDEX IF NOT EXISTS idx_qis_cache_src ON qis_backtest_cache(source_key);
            """
        )
        conn.commit()
        cols = {
            r[1]
            for r in conn.execute("PRAGMA table_info(qis_backtest_cache)").fetchall()
        }
    if "spread_mode" not in cols:
        conn.executescript(
            """
            CREATE TABLE qis_backtest_cache_v4 (
              strategy_id TEXT NOT NULL,
              z_window INTEGER NOT NULL,
              initial_nav REAL NOT NULL,
              tenor_pair TEXT NOT NULL DEFAULT '3M-6M',
              side_mode TEXT NOT NULL DEFAULT 'both',
              spread_mode TEXT NOT NULL DEFAULT 'iv',
              source_key TEXT NOT NULL,
              payload TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode)
            );
            INSERT INTO qis_backtest_cache_v4
              (strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode,
               source_key, payload, updated_at)
            SELECT strategy_id, z_window, initial_nav, tenor_pair, side_mode, 'iv',
                   source_key, payload, updated_at
              FROM qis_backtest_cache;
            DROP TABLE qis_backtest_cache;
            ALTER TABLE qis_backtest_cache_v4 RENAME TO qis_backtest_cache;
            CREATE INDEX IF NOT EXISTS idx_qis_cache_src ON qis_backtest_cache(source_key);
            """
        )
        conn.commit()
        cols = {
            r[1]
            for r in conn.execute("PRAGMA table_info(qis_backtest_cache)").fetchall()
        }
    if "signal_mode" in cols:
        return
    conn.executescript(
        """
        CREATE TABLE qis_backtest_cache_v5 (
          strategy_id TEXT NOT NULL,
          z_window INTEGER NOT NULL,
          initial_nav REAL NOT NULL,
          tenor_pair TEXT NOT NULL DEFAULT '3M-6M',
          side_mode TEXT NOT NULL DEFAULT 'both',
          spread_mode TEXT NOT NULL DEFAULT 'iv',
          signal_mode TEXT NOT NULL DEFAULT 'quantile',
          source_key TEXT NOT NULL,
          payload TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode)
        );
        INSERT INTO qis_backtest_cache_v5
          (strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode,
           source_key, payload, updated_at)
        SELECT strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, 'quantile',
               source_key, payload, updated_at
          FROM qis_backtest_cache;
        DROP TABLE qis_backtest_cache;
        ALTER TABLE qis_backtest_cache_v5 RENAME TO qis_backtest_cache;
        CREATE INDEX IF NOT EXISTS idx_qis_cache_src ON qis_backtest_cache(source_key);
        """
    )
    conn.commit()


def _migrate_ledger_cols(conn: sqlite3.Connection) -> None:
    """Add dual-track greek columns on existing qis_position_ledger tables."""
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(qis_position_ledger)").fetchall()}
    except sqlite3.Error:
        return
    if not cols:
        return
    for name in ("eod_hedge_pt_delta", "forward"):
        if name not in cols:
            conn.execute(f"ALTER TABLE qis_position_ledger ADD COLUMN {name} REAL")
    conn.commit()


def connect(create: bool = True) -> sqlite3.Connection:
    path = results_db_path(create_parent=create)
    conn = sqlite3.connect(str(path))
    if create:
        conn.executescript(_SCHEMA)
        conn.commit()
        _migrate(conn)
        _migrate_ledger_cols(conn)
    return conn


def source_key(equity_db: Path, spot: Optional[Path]) -> str:
    parts = [f"db:{equity_db.stat().st_mtime_ns}"]
    if spot and spot.exists():
        parts.append(f"spot:{spot.stat().st_mtime_ns}")
    return "|".join(parts)


def get_cached(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    src_key: str,
    tenor_pair: str = _DEFAULT_TENOR,
    side_mode: str = _DEFAULT_SIDE,
    spread_mode: str = _DEFAULT_SPREAD,
    signal_mode: str = _DEFAULT_SIGNAL,
) -> Optional[Dict[str, Any]]:
    if _postgres_enabled():
        from storage.qis_hot_cache import QisCacheStillRunning, pg_get_cached

        try:
            data = pg_get_cached(
                strategy_id=strategy_id,
                z_window=int(z_window),
                initial_nav=float(initial_nav),
                src_key=src_key,
                tenor_pair=str(tenor_pair),
                side_mode=str(side_mode),
                spread_mode=str(spread_mode),
                signal_mode=str(signal_mode),
            )
        except QisCacheStillRunning:
            raise
        if data is None:
            return None
        pg_meta = data.get("_pg_meta") or {}
        source = "memory" if pg_meta.get("l1") else "db"
        return attach_cache_meta(
            data,
            hit=True,
            source=source,
            source_key=src_key,
            tenor_pair=tenor_pair,
            side_mode=side_mode,
            spread_mode=spread_mode,
            signal_mode=signal_mode,
            run_id=pg_meta.get("run_id"),
            data_watermark=pg_meta.get("data_watermark") or src_key,
            db="postgresql",
        )

    if not _sqlite_fallback_allowed():
        return None

    path = results_db_path(create_parent=False)
    if not path.exists():
        return None
    conn = connect(create=True)
    try:
        row = conn.execute(
            """
            SELECT payload, source_key FROM qis_backtest_cache
             WHERE strategy_id=? AND z_window=? AND initial_nav=?
               AND tenor_pair=? AND side_mode=? AND spread_mode=? AND signal_mode=?
            """,
            (
                strategy_id,
                int(z_window),
                float(initial_nav),
                str(tenor_pair),
                str(side_mode),
                str(spread_mode),
                str(signal_mode),
            ),
        ).fetchone()
        if not row:
            return None
        payload_s, stored_src = row
        if stored_src != src_key:
            return None
        data = json.loads(payload_s)
        return attach_cache_meta(
            data,
            hit=True,
            source="db",
            source_key=stored_src,
            tenor_pair=tenor_pair,
            side_mode=side_mode,
            spread_mode=spread_mode,
            signal_mode=signal_mode,
            data_watermark=stored_src,
            db=str(path),
        )
    finally:
        conn.close()


def put_cached(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    src_key: str,
    payload: Dict[str, Any],
    tenor_pair: str = _DEFAULT_TENOR,
    side_mode: str = _DEFAULT_SIDE,
    spread_mode: str = _DEFAULT_SPREAD,
    signal_mode: str = _DEFAULT_SIGNAL,
) -> Path:
    if _postgres_enabled():
        from storage.qis_hot_cache import pg_put_cached

        try:
            run_id = pg_put_cached(
                strategy_id=strategy_id,
                z_window=int(z_window),
                initial_nav=float(initial_nav),
                src_key=src_key,
                payload=payload,
                tenor_pair=str(tenor_pair),
                side_mode=str(side_mode),
                spread_mode=str(spread_mode),
                signal_mode=str(signal_mode),
            )
        except Exception:
            mark_cache_failed(
                strategy_id,
                z_window,
                initial_nav,
                src_key,
                tenor_pair=tenor_pair,
                side_mode=side_mode,
                spread_mode=spread_mode,
                signal_mode=signal_mode,
            )
            raise
        return Path(f"postgresql://qis_backtest_runs/{run_id}")

    if not _sqlite_fallback_allowed():
        raise RuntimeError(
            "QIS sqlite fallback disabled (ENABLE_LOCAL_FALLBACK=false and no DATABASE_URL)"
        )

    path = results_db_path(create_parent=True)
    conn = connect(create=True)
    try:
        clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
        ledger_rows = clean.pop("position_pnl_ledger", None)
        blotter_rows = clean.pop("trade_blotter", None)
        payload.pop("position_pnl_ledger", None)
        payload.pop("trade_blotter", None)
        if isinstance(clean.get("ledger"), dict) and "position_pnl_ledger" not in clean:
            payload["ledger"] = clean["ledger"]
        conn.execute(
            """
            INSERT INTO qis_backtest_cache
              (strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode,
               source_key, payload, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode)
            DO UPDATE SET
              source_key=excluded.source_key,
              payload=excluded.payload,
              updated_at=excluded.updated_at
            """,
            (
                strategy_id,
                int(z_window),
                float(initial_nav),
                str(tenor_pair),
                str(side_mode),
                str(spread_mode),
                str(signal_mode),
                src_key,
                json.dumps(clean, ensure_ascii=False),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        if ledger_rows is not None or blotter_rows is not None:
            _replace_vol_rv_ledger(
                conn,
                strategy_id,
                int(z_window),
                float(initial_nav),
                str(tenor_pair),
                str(side_mode),
                str(spread_mode),
                str(signal_mode),
                list(ledger_rows or []),
                list(blotter_rows or []),
            )
        conn.commit()
    finally:
        conn.close()
    return path


def mark_cache_failed(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    src_key: str,
    tenor_pair: str = _DEFAULT_TENOR,
    side_mode: str = _DEFAULT_SIDE,
    spread_mode: str = _DEFAULT_SPREAD,
    signal_mode: str = _DEFAULT_SIGNAL,
) -> None:
    """Mark a RUNNING PG placeholder as FAILED so it never poisons the hot cache."""
    if not _postgres_enabled():
        return
    from storage.qis_hot_cache import pg_mark_failed

    pg_mark_failed(
        strategy_id=strategy_id,
        z_window=int(z_window),
        initial_nav=float(initial_nav),
        src_key=src_key,
        tenor_pair=str(tenor_pair),
        side_mode=str(side_mode),
        spread_mode=str(spread_mode),
        signal_mode=str(signal_mode),
    )


def list_cached() -> list:
    if _postgres_enabled():
        from storage.qis_hot_cache import pg_list_cached

        return pg_list_cached()
    path = results_db_path(create_parent=False)
    if not path.exists():
        return []
    conn = connect(create=True)
    try:
        rows = conn.execute(
            """
            SELECT strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode,
                   source_key, updated_at, length(payload) AS bytes
              FROM qis_backtest_cache
             ORDER BY strategy_id, tenor_pair, side_mode, spread_mode, signal_mode, z_window
            """
        ).fetchall()
        return [
            {
                "strategy_id": r[0],
                "z_window": r[1],
                "initial_nav": r[2],
                "tenor_pair": r[3],
                "side_mode": r[4],
                "spread_mode": r[5],
                "signal_mode": r[6],
                "source_key": r[7],
                "updated_at": r[8],
                "bytes": r[9],
            }
            for r in rows
        ]
    finally:
        conn.close()


_LEDGER_VALUE_COLS = (
    "asset_type",
    "leg_role",
    "multiplier",
    "prev_close",
    "close_price",
    "prev_pos",
    "trade_qty",
    "avg_trade_price",
    "curr_pos",
    "holding_pnl",
    "trading_pnl",
    "total_pnl",
    "eod_notional",
    "eod_hedge_pt_delta",
    "eod_delta",
    "eod_gamma",
    "eod_vega",
    "eod_theta",
    "strike",
    "cp",
    "expiry",
    "spot",
    "forward",
)


def _key_args(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
):
    return (
        strategy_id,
        int(z_window),
        float(initial_nav),
        str(tenor_pair),
        str(side_mode),
        str(spread_mode),
        str(signal_mode),
    )


def _replace_vol_rv_ledger(
    conn: sqlite3.Connection,
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    ledger_rows: list,
    blotter_rows: list,
) -> None:
    key = _key_args(strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode)
    where = (
        "strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=? "
        "AND side_mode=? AND spread_mode=? AND signal_mode=?"
    )
    conn.execute(f"DELETE FROM qis_position_ledger WHERE {where}", key)
    conn.execute(f"DELETE FROM qis_trade_blotter WHERE {where}", key)
    if ledger_rows:
        sql = (
            "INSERT INTO qis_position_ledger ("
            "strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode, "
            "trade_date, ticker, " + ", ".join(_LEDGER_VALUE_COLS) + ") VALUES ("
            + ",".join(["?"] * (9 + len(_LEDGER_VALUE_COLS)))
            + ")"
        )
        payload = []
        for rec in ledger_rows:
            payload.append(
                key
                + (
                    str(rec.get("trade_date") or "")[:10],
                    str(rec.get("ticker") or ""),
                )
                + tuple(rec.get(c) for c in _LEDGER_VALUE_COLS)
            )
        conn.executemany(sql, payload)
    if blotter_rows:
        sql = (
            "INSERT INTO qis_trade_blotter ("
            "strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode, "
            "seq, trade_date, ticker, asset_type, leg_role, action_type, vintage_id, qty, trade_price, "
            "notional, multiplier) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        )
        payload = []
        for i, rec in enumerate(blotter_rows):
            payload.append(
                key
                + (
                    int(i),
                    str(rec.get("trade_date") or "")[:10],
                    str(rec.get("ticker") or ""),
                    rec.get("asset_type"),
                    rec.get("leg_role"),
                    rec.get("action_type"),
                    rec.get("vintage_id"),
                    rec.get("qty"),
                    rec.get("trade_price"),
                    rec.get("notional"),
                    rec.get("multiplier"),
                )
            )
        conn.executemany(sql, payload)


def _rows_to_dicts(cur: sqlite3.Cursor) -> list:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _pg_ledger_rows(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    src_key: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Return GCS ledger bundle when Postgres is on.

    Distinguishes PG-miss (empty dict) from “use sqlite” (None) so production
    never silently opens an empty local sqlite after a PG chart hit.
    """
    if not _postgres_enabled():
        return None
    from storage.qis_hot_cache import pg_ledger_bundle

    bundle = pg_ledger_bundle(
        strategy_id=strategy_id,
        z_window=z_window,
        initial_nav=initial_nav,
        tenor_pair=tenor_pair,
        side_mode=side_mode,
        spread_mode=spread_mode,
        signal_mode=signal_mode,
        src_key=src_key,
    )
    if bundle is None:
        return {}
    return bundle


def call_skew_open_dates(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    src_key: Optional[str] = None,
) -> list:
    """Distinct OPEN_NEW_VINTAGE dates stored with one Call Skew cache row."""
    bundle = _pg_ledger_rows(
        strategy_id,
        z_window,
        initial_nav,
        tenor_pair,
        side_mode,
        spread_mode,
        signal_mode,
        src_key=src_key,
    )
    if bundle is not None:
        return sorted(
            {
                str(r.get("trade_date") or "")[:10]
                for r in (bundle.get("trade_blotter") or [])
                if str(r.get("action_type") or "") == "OPEN_NEW_VINTAGE"
                and str(r.get("trade_date") or "")[:10]
            }
        )

    if not _sqlite_fallback_allowed():
        return []

    path = results_db_path(create_parent=False)
    if not path.exists():
        return []
    conn = connect(create=True)
    try:
        key = _key_args(
            strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode
        )
        where = (
            "strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=? "
            "AND side_mode=? AND spread_mode=? AND signal_mode=? "
            "AND action_type='OPEN_NEW_VINTAGE'"
        )
        rows = conn.execute(
            f"SELECT DISTINCT trade_date FROM qis_trade_blotter WHERE {where} ORDER BY trade_date",
            key,
        ).fetchall()
        return [str(r[0])[:10] for r in rows if r and r[0]]
    finally:
        conn.close()


def ledger_dates(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    src_key: Optional[str] = None,
) -> list:
    bundle = _pg_ledger_rows(
        strategy_id,
        z_window,
        initial_nav,
        tenor_pair,
        side_mode,
        spread_mode,
        signal_mode,
        src_key=src_key,
    )
    if bundle is not None:
        dates = sorted(
            {
                str(r.get("trade_date") or "")[:10]
                for r in (bundle.get("position_pnl_ledger") or [])
                if r.get("trade_date")
            }
        )
        return dates

    if not _sqlite_fallback_allowed():
        return []

    conn = connect(create=True)
    try:
        key = _key_args(strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode)
        cur = conn.execute(
            """
            SELECT DISTINCT trade_date FROM qis_position_ledger
             WHERE strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=?
               AND side_mode=? AND spread_mode=? AND signal_mode=?
             ORDER BY trade_date
            """,
            key,
        )
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def ledger_day(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    trade_date: str,
    src_key: Optional[str] = None,
) -> Dict[str, Any]:
    day = str(trade_date)[:10]
    bundle = _pg_ledger_rows(
        strategy_id,
        z_window,
        initial_nav,
        tenor_pair,
        side_mode,
        spread_mode,
        signal_mode,
        src_key=src_key,
    )
    if bundle is not None:
        rows = [
            r
            for r in (bundle.get("position_pnl_ledger") or [])
            if str(r.get("trade_date") or "")[:10] == day
        ]
        blotter = [
            r
            for r in (bundle.get("trade_blotter") or [])
            if str(r.get("trade_date") or "")[:10] == day
        ]
        return {"rows": repair_stale_option_forwards(rows), "blotter": blotter}

    if not _sqlite_fallback_allowed():
        return {"rows": [], "blotter": []}

    conn = connect(create=True)
    try:
        key = _key_args(
            strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode
        ) + (day,)
        where = (
            "strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=? "
            "AND side_mode=? AND spread_mode=? AND signal_mode=? AND trade_date=?"
        )
        rows = _rows_to_dicts(
            conn.execute(
                f"SELECT * FROM qis_position_ledger WHERE {where} ORDER BY ticker",
                key,
            )
        )
        blotter = _rows_to_dicts(
            conn.execute(
                f"SELECT * FROM qis_trade_blotter WHERE {where} ORDER BY seq",
                key,
            )
        )
        return {"rows": repair_stale_option_forwards(rows), "blotter": blotter}
    finally:
        conn.close()


def ledger_aggregate(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    src_key: Optional[str] = None,
) -> list:
    bundle = _pg_ledger_rows(
        strategy_id,
        z_window,
        initial_nav,
        tenor_pair,
        side_mode,
        spread_mode,
        signal_mode,
        src_key=src_key,
    )
    if bundle is not None:
        from collections import defaultdict

        ledger = list(bundle.get("position_pnl_ledger") or [])
        sums: dict = defaultdict(
            lambda: {
                "holding_pnl": 0.0,
                "trading_pnl": 0.0,
                "total_pnl": 0.0,
                "trade_days": 0,
            }
        )
        last: dict = {}
        for rec in sorted(ledger, key=lambda r: str(r.get("trade_date") or "")):
            t = str(rec.get("ticker") or "")
            if not t:
                continue
            s = sums[t]
            for k in ("holding_pnl", "trading_pnl", "total_pnl"):
                try:
                    s[k] += float(rec.get(k) or 0.0)
                except (TypeError, ValueError):
                    pass
            try:
                if abs(float(rec.get("trade_qty") or 0.0)) > 1e-12:
                    s["trade_days"] += 1
            except (TypeError, ValueError):
                pass
            last[t] = rec
        out = []
        for t, s in sums.items():
            l = last.get(t) or {}
            out.append(
                {
                    "ticker": t,
                    "asset_type": l.get("asset_type"),
                    "leg_role": l.get("leg_role"),
                    "multiplier": l.get("multiplier"),
                    "curr_pos": l.get("curr_pos"),
                    "close_price": l.get("close_price"),
                    "strike": l.get("strike"),
                    "cp": l.get("cp"),
                    "expiry": l.get("expiry"),
                    **s,
                }
            )
        out.sort(key=lambda r: float(r.get("total_pnl") or 0.0))
        return out

    if not _sqlite_fallback_allowed():
        return []

    conn = connect(create=True)
    try:
        key = _key_args(strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode)
        cur = conn.execute(
            """
            WITH keyed AS (
              SELECT * FROM qis_position_ledger
               WHERE strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=?
                 AND side_mode=? AND spread_mode=? AND signal_mode=?
            ),
            sums AS (
              SELECT ticker,
                     SUM(holding_pnl) AS holding_pnl,
                     SUM(trading_pnl) AS trading_pnl,
                     SUM(total_pnl) AS total_pnl,
                     SUM(CASE WHEN ABS(COALESCE(trade_qty, 0)) > 1e-12 THEN 1 ELSE 0 END) AS trade_days
                FROM keyed
               GROUP BY ticker
            ),
            last AS (
              SELECT ticker, asset_type, leg_role, curr_pos, close_price, multiplier, expiry, cp, strike,
                     ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY trade_date DESC) AS rn
                FROM keyed
            )
            SELECT s.ticker, l.asset_type, l.leg_role, l.multiplier, l.curr_pos, l.close_price,
                   l.strike, l.cp, l.expiry,
                   s.holding_pnl, s.trading_pnl, s.total_pnl, s.trade_days
              FROM sums s
              JOIN last l ON l.ticker = s.ticker AND l.rn = 1
             ORDER BY s.total_pnl
            """,
            key,
        )
        return _rows_to_dicts(cur)
    finally:
        conn.close()


def _option_product_from_ticker(ticker: str) -> Optional[str]:
    t = str(ticker or "").upper()
    for p in ("IO", "HO", "MO", "AU", "SC", "CU", "CL", "ES", "GC"):
        if t.startswith(p):
            return p
    return None


def _vol_db_for_product(product: str) -> Optional[Path]:
    prod = str(product or "").upper()
    try:
        from data_paths import cffex_vol, commodity_vol_for, resolve

        if prod in ("IO", "HO", "MO"):
            p = cffex_vol()
            return Path(p) if p else None
        p = commodity_vol_for(prod)
        if p:
            return Path(p)
        alt = resolve(f"commodity_vol_{prod.lower()}.sqlite")
        return Path(alt) if alt else None
    except Exception:
        pass
    for cand in (
        ROOT / "data" / "cffex_vol.sqlite",
        ROOT / "data" / f"commodity_vol_{prod.lower()}.sqlite",
        REPO / "data" / "cffex_vol.sqlite",
    ):
        if cand.exists():
            if prod in ("IO", "HO", "MO") and "cffex" in cand.name:
                return cand
            if prod.lower() in cand.name:
                return cand
    if prod in ("IO", "HO", "MO"):
        p = ROOT / "data" / "cffex_vol.sqlite"
        return p if p.exists() else None
    return None


def repair_stale_option_forwards(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Replace open-day-frozen option F with same-day option_iv forward (same-month IF).

    Cached ledgers may still carry entry-day F per vintage; Dollar Δ = pt·F must use
    the mark-day expiry forward so same-expiry books flatten after hedge.
    """
    if not rows:
        return rows
    from collections import defaultdict

    needed: Dict[str, set] = defaultdict(set)  # product -> {(trade_date, expiry)}
    for r in rows:
        if str(r.get("asset_type") or "").upper() != "OPTION":
            continue
        prod = _option_product_from_ticker(str(r.get("ticker") or ""))
        d = str(r.get("trade_date") or "")[:10]
        exp = str(r.get("expiry") or "")[:10]
        if prod and d and exp:
            needed[prod].add((d, exp))
    if not needed:
        return rows

    fwd_map: Dict[tuple, float] = {}
    for prod, pairs in needed.items():
        db = _vol_db_for_product(prod)
        if db is None or not db.exists():
            continue
        dates = sorted({d for d, _ in pairs})
        try:
            conn = sqlite3.connect(str(db))
            try:
                qmarks = ",".join("?" * len(dates))
                cur = conn.execute(
                    f"""
                    SELECT trade_date, expiry, MAX(forward)
                      FROM option_iv
                     WHERE product=? AND trade_date IN ({qmarks})
                       AND forward IS NOT NULL AND forward > 0
                     GROUP BY trade_date, expiry
                    """,
                    (prod, *dates),
                )
                for td, exp, fwd in cur.fetchall():
                    try:
                        f = float(fwd)
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(f) and f > 0:
                        fwd_map[(prod, str(td)[:10], str(exp)[:10])] = f
            finally:
                conn.close()
        except Exception:
            continue

    if not fwd_map:
        return rows

    for r in rows:
        if str(r.get("asset_type") or "").upper() != "OPTION":
            # Futures marks already use the live close as forward.
            continue
        prod = _option_product_from_ticker(str(r.get("ticker") or ""))
        d = str(r.get("trade_date") or "")[:10]
        exp = str(r.get("expiry") or "")[:10]
        f = fwd_map.get((prod or "", d, exp))
        if f is None:
            continue
        try:
            old_f = float(r.get("forward"))
        except (TypeError, ValueError):
            old_f = float("nan")
        r["forward"] = f
        try:
            ht = float(r.get("eod_hedge_pt_delta"))
            if math.isfinite(ht):
                r["eod_delta"] = ht * f
        except (TypeError, ValueError):
            pass
        # Cash gamma was marked with the stored F (Γ_c ∝ F²). A repaired F
        # must rescale gamma too; otherwise the Greeks chart keeps the spike.
        try:
            g = float(r.get("eod_gamma"))
        except (TypeError, ValueError):
            g = float("nan")
        if (
            math.isfinite(g)
            and math.isfinite(old_f)
            and old_f > 0
            and f > 0
            and abs(old_f - f) > 1e-9
        ):
            r["eod_gamma"] = g * (f / old_f) ** 2
    return rows


def ledger_greeks_series(
    strategy_id: str,
    z_window: int,
    initial_nav: float,
    tenor_pair: str,
    side_mode: str,
    spread_mode: str,
    signal_mode: str,
    src_key: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Daily EOD greek totals split by Call / Put / Future.

    Dollar Δ uses hedge-pt × F (no ÷100) when both fields exist.
    """
    from collections import defaultdict

    bundle = _pg_ledger_rows(
        strategy_id,
        z_window,
        initial_nav,
        tenor_pair,
        side_mode,
        spread_mode,
        signal_mode,
        src_key=src_key,
    )
    ledger: List[Dict[str, Any]] = []
    if bundle is not None:
        ledger = list(bundle.get("position_pnl_ledger") or [])
    elif _sqlite_fallback_allowed():
        conn = connect(create=True)
        try:
            key = _key_args(
                strategy_id, z_window, initial_nav, tenor_pair, side_mode, spread_mode, signal_mode
            )
            ledger = _rows_to_dicts(
                conn.execute(
                    """
                    SELECT trade_date, asset_type, cp, eod_hedge_pt_delta, eod_delta,
                           eod_gamma, eod_vega, eod_theta, forward, expiry, ticker
                      FROM qis_position_ledger
                     WHERE strategy_id=? AND z_window=? AND initial_nav=? AND tenor_pair=?
                       AND side_mode=? AND spread_mode=? AND signal_mode=?
                     ORDER BY trade_date
                    """,
                    key,
                )
            )
        finally:
            conn.close()

    ledger = repair_stale_option_forwards(ledger)

    buckets = ("call", "put", "future")
    greek_keys = ("eod_delta", "eod_gamma", "eod_vega", "eod_theta")
    day_map: dict = defaultdict(
        lambda: {f"{b}_{g}": 0.0 for b in buckets for g in greek_keys}
    )

    def _f(x: Any) -> float:
        try:
            v = float(x)
        except (TypeError, ValueError):
            return 0.0
        return v if math.isfinite(v) else 0.0

    for rec in ledger:
        d = str(rec.get("trade_date") or "")[:10]
        if not d:
            continue
        asset = str(rec.get("asset_type") or "").upper()
        if asset == "FUTURE":
            bucket = "future"
        elif asset == "OPTION":
            side = str(rec.get("cp") or "").upper()[:1]
            if side == "C":
                bucket = "call"
            elif side == "P":
                bucket = "put"
            else:
                continue
        else:
            continue
        ht = _f(rec.get("eod_hedge_pt_delta"))
        fwd = _f(rec.get("forward"))
        dollar = ht * fwd if fwd > 0 else _f(rec.get("eod_delta"))
        vals = {
            "eod_delta": dollar,
            "eod_gamma": _f(rec.get("eod_gamma")),
            "eod_vega": _f(rec.get("eod_vega")),
            "eod_theta": _f(rec.get("eod_theta")),
        }
        slot = day_map[d]
        for g, v in vals.items():
            slot[f"{bucket}_{g}"] += v

    out: List[Dict[str, Any]] = []
    for d in sorted(day_map.keys()):
        slot = day_map[d]
        row: Dict[str, Any] = {"d": d}
        for g in greek_keys:
            c = float(slot[f"call_{g}"])
            p = float(slot[f"put_{g}"])
            f = float(slot[f"future_{g}"])
            row[f"call_{g}"] = c
            row[f"put_{g}"] = p
            row[f"future_{g}"] = f
            row[f"total_{g}"] = c + p + f
        out.append(row)
    return out
