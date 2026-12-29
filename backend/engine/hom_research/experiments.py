"""Experiment storage and jobs for HOM Research.

Locally results go to sqlite and run in background threads. With Cloud SQL and
GCS configured, ``cloud_store`` persists them and jobs run inside a request.
"""
from __future__ import annotations

import gc
import gzip
import json
import os
import sqlite3
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

import data_paths
from engine.hom_research import cloud_store
from engine.hom_research.analytics import clean, records
from engine.hom_research.backtest import POSITION_COLS, run_experiment
from engine.hom_research.config import COST_MODE_LABELS, build_config, config_hash, normalize_strategy

DEFAULT_DB = data_paths.ROOT / "data" / "hom_research.sqlite"

LEG_COLS = (
    "leg", "vintage_id", "strategy_id", "underlying", "contract", "cp", "strike", "bucket", "open_date",
    "expiry", "exit_date", "entry_dte", "lots", "raw_weight", "multiplier", "entry_mark", "entry_price",
    "entry_estimated", "entry_iv", "entry_forward", "entry_delta", "entry_gamma", "entry_vega", "entry_theta",
    "entry_oi", "entry_volume", "exit_date_actual", "exit_mark", "exit_price", "exit_reason", "exit_dte",
    "exit_stale_mark", "last_mark", "realized_pnl", "unrealized_pnl", "option_mtm", "total_cost", "net_pnl",
)
POS_DB = ("date", "vintage_id", *POSITION_COLS[1:])

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS experiments (
  id TEXT PRIMARY KEY, strategy_id TEXT NOT NULL, name TEXT, universe TEXT, direction TEXT,
  config_hash TEXT, status TEXT, progress REAL, stage TEXT, error TEXT,
  created_at TEXT, finished_at TEXT, saved INTEGER DEFAULT 1,
  config_json TEXT, metrics_json TEXT, summary BLOB
);
CREATE INDEX IF NOT EXISTS ix_exp_strategy ON experiments(strategy_id, created_at);
CREATE TABLE IF NOT EXISTS vintages (
  exp_id TEXT, vintage_id TEXT, open_date TEXT, exit_date TEXT, payload TEXT,
  PRIMARY KEY (exp_id, vintage_id)
);
CREATE TABLE IF NOT EXISTS legs (exp_id TEXT, {", ".join(f"{c}" for c in LEG_COLS)},
  PRIMARY KEY (exp_id, leg));
CREATE INDEX IF NOT EXISTS ix_legs_vintage ON legs(exp_id, vintage_id);
CREATE INDEX IF NOT EXISTS ix_legs_contract ON legs(exp_id, contract);
CREATE TABLE IF NOT EXISTS positions (exp_id TEXT, {", ".join(POS_DB)});
CREATE INDEX IF NOT EXISTS ix_pos_date ON positions(exp_id, date);
CREATE INDEX IF NOT EXISTS ix_pos_vintage ON positions(exp_id, vintage_id);
"""

_INIT: set = set()
_INIT_LOCK = threading.Lock()
_RUN_LOCK = threading.Lock()
_JOBS: Dict[str, threading.Thread] = {}


def db_path() -> Path:
    return Path(os.environ.get("HOM_RESEARCH_DB") or DEFAULT_DB)


def _cloud() -> Optional[cloud_store.CloudStore]:
    return cloud_store.get(_SCHEMA) if cloud_store.enabled() else None


@contextmanager
def connect(exp_id: Optional[str] = None):
    cloud = _cloud()
    if cloud is not None:
        if exp_id is None:
            raise RuntimeError("cloud ledger access needs an experiment id")
        with cloud.ledger(exp_id) as conn:
            yield conn
        return
    path = db_path()
    with _INIT_LOCK:
        if str(path) not in _INIT or not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path), timeout=30)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            # Jobs left running by a previous process cannot finish any more.
            conn.execute(
                "UPDATE experiments SET status='error', error='interrupted' "
                "WHERE status IN ('queued','running')"
            )
            conn.commit()
            conn.close()
            _INIT.add(str(path))
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _now() -> str:
    if cloud_store.enabled():
        return cloud_store.now_text()
    return datetime.now().isoformat(timespec="seconds")


def _cell(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (float, np.floating)):
        return float(v) if np.isfinite(v) else None
    if isinstance(v, (bool, np.bool_)):
        return int(v)
    if isinstance(v, np.integer):
        return int(v)
    return v


def headline(summary: Dict[str, Any]) -> Dict[str, Any]:
    p = summary["performance"]
    a = summary["attribution"]["accounting"]
    keys = ("total_return", "annualized_return", "annualized_vol", "sharpe", "sortino", "max_drawdown",
            "calmar", "win_rate", "profit_factor", "start", "end", "n_days", "final_nav")
    out = {k: p.get(k) for k in keys}
    out.update({k: a.get(k) for k in ("option_mtm", "futures_mtm", "fees", "spread_slippage", "total_pnl")})
    out["weight_method"] = summary["weights"]["method"]
    out["execution_mode"] = summary["execution"]["mode"]
    out["cost_mode"] = summary["config"]["costs"].get("mode", "default")
    out["runtime_sec"] = summary.get("runtime_sec")
    t = summary.get("theoretical")
    if t:
        out["theoretical_total_return"] = t["performance"]["total_return"]
        out["theoretical_sharpe"] = t["performance"]["sharpe"]
    return out


def create(cfg: Dict[str, Any], name: Optional[str] = None, saved: bool = True) -> str:
    exp_id = uuid.uuid4().hex[:12]
    label = name or f"{cfg['universe']} {cfg['direction']} {cfg['construction']['weight_method']}"
    mode = cfg["costs"].get("mode", "default")
    if not name and mode != "default":
        label += f" {COST_MODE_LABELS[mode]}"
    cloud = _cloud()
    if cloud is not None:
        cloud.create(exp_id, cfg, label, config_hash(cfg), saved)
        return exp_id
    with connect() as c:
        c.execute(
            "INSERT INTO experiments (id, strategy_id, name, universe, direction, config_hash, status, progress,"
            " stage, created_at, saved, config_json) VALUES (?,?,?,?,?,?,'queued',0,'queued',?,?,?)",
            (exp_id, cfg["strategy_id"], label, cfg["universe"], cfg["direction"], config_hash(cfg), _now(),
             int(saved), json.dumps(cfg)),
        )
    return exp_id


def _update(exp_id: str, **kw: Any) -> None:
    cloud = _cloud()
    if cloud is not None:
        cloud.update(exp_id, **kw)
        return
    cols = ", ".join(f"{k}=?" for k in kw)
    with connect() as c:
        c.execute(f"UPDATE experiments SET {cols} WHERE id=?", (*kw.values(), exp_id))


def store_result(exp_id: str, result: Dict[str, Any]) -> None:
    summary, actual, mkt = result["summary"], result["actual"], result["market"]
    blob = gzip.compress(json.dumps(summary, ensure_ascii=False).encode(), compresslevel=5)
    legs: pd.DataFrame = actual["legs"]
    vins: pd.DataFrame = actual["vintages"]
    pos: pd.DataFrame = actual["positions"]
    metrics = json.dumps(clean(headline(summary)))
    cloud = _cloud()
    if cloud is not None:
        cloud.save_result(exp_id, blob, metrics, lambda c: _write_ledger(c, exp_id, legs, vins, pos, mkt))
        return
    with connect() as c:
        for t in ("vintages", "legs", "positions"):
            c.execute(f"DELETE FROM {t} WHERE exp_id=?", (exp_id,))
        _write_ledger(c, exp_id, legs, vins, pos, mkt)
        c.execute(
            "UPDATE experiments SET status='done', progress=1, stage='done', finished_at=?, metrics_json=?,"
            " summary=?, error=NULL WHERE id=?",
            (_now(), metrics, blob, exp_id),
        )


def _write_ledger(c: sqlite3.Connection, exp_id: str, legs: pd.DataFrame, vins: pd.DataFrame,
                  pos: pd.DataFrame, mkt) -> None:
    if len(vins):
        recs = records(vins)
        c.executemany(
            "INSERT INTO vintages VALUES (?,?,?,?,?)",
            [(exp_id, r["vintage_id"], r["open_date"], r["exit_date"], json.dumps(r)) for r in recs],
        )
    if len(legs):
        frame = legs.reindex(columns=list(LEG_COLS))
        rows = [(exp_id, *(_cell(v) for v in row)) for row in frame.itertuples(index=False, name=None)]
        c.executemany(f"INSERT INTO legs VALUES ({','.join('?' * (len(LEG_COLS) + 1))})", rows)
        if len(pos):
            dates = np.asarray(mkt.dates, dtype=object)[pos["date_i"].to_numpy(np.int64)]
            leg_ids = pos["leg"].to_numpy(np.int64)
            vid = legs["vintage_id"].to_numpy(object)[leg_ids]
            vals = pos[list(POSITION_COLS[2:])].round(6).to_numpy().tolist()
            c.executemany(
                f"INSERT INTO positions VALUES ({','.join('?' * (len(POS_DB) + 1))})",
                ((exp_id, dt, vv, li, *rest) for dt, vv, li, rest in
                 zip(dates.tolist(), vid.tolist(), leg_ids.tolist(), vals)),
            )


def execute(exp_id: str, cfg: Dict[str, Any], market=None) -> None:
    last = [-1.0]
    beat = [time.time()]
    cloud = _cloud()

    def progress(p: float, stage: str) -> None:
        stale = cloud is not None and time.time() - beat[0] > 30
        if p - last[0] >= 0.05 or p >= 1.0 or stale:
            last[0] = max(last[0], p)
            beat[0] = time.time()
            _update(exp_id, progress=float(min(p, 0.98)), stage=stage)

    if cloud is None:
        _RUN_LOCK.acquire()
    else:
        while not _RUN_LOCK.acquire(timeout=30):
            _update(exp_id, stage="waiting")
    try:
        _update(exp_id, status="running", stage="starting")
        try:
            if cloud is not None:
                _make_room()
            res = run_experiment(cfg, market=market, progress=progress)
            res.pop("theoretical", None)
            _update(exp_id, stage="saving")
            store_result(exp_id, res)
            del res
        except Exception as exc:  # surfaced through the status endpoint
            traceback.print_exc()
            _update(exp_id, status="error", stage="error", error=f"{type(exc).__name__}: {exc}", finished_at=_now())
        finally:
            _JOBS.pop(exp_id, None)
            if cloud is not None:
                from engine.hom_research import data

                data.trim_caches()
                gc.collect()
    finally:
        _RUN_LOCK.release()


def _memory_headroom() -> Optional[int]:
    """Bytes left under the container limit, or None when unknown."""
    for root, lim, used, inactive in (
            ("/sys/fs/cgroup", "memory.max", "memory.current", "inactive_file"),
            ("/sys/fs/cgroup/memory", "memory.limit_in_bytes", "memory.usage_in_bytes", "total_inactive_file")):
        try:
            base = Path(root)
            cap = (base / lim).read_text().strip()
            if cap == "max" or int(cap) > 1 << 50:
                return None
            stat = dict(ln.split() for ln in (base / "memory.stat").read_text().splitlines() if " " in ln)
            in_use = int((base / used).read_text().strip()) - int(stat.get(inactive, 0))
            return int(cap) - in_use
        except (OSError, ValueError):
            continue
    return None


def _make_room() -> None:
    need = 700 * 1024 * 1024
    free = _memory_headroom()
    if free is None or free >= need:
        return
    from engine.hom_research import data, research

    research.clear_cache()
    data.clear_memory()
    gc.collect()
    free = _memory_headroom()
    if free is not None and free < need:
        raise MemoryError("服务内存不足，暂时无法运行 HOM Research 回测，请稍后重试")


def run_pending(exp_id: str) -> None:
    """Run a queued cloud experiment inside the caller's request."""
    cloud = _cloud()
    if cloud is None:
        return
    st = cloud.status(exp_id)
    if st is None or st["status"] != "queued":
        return
    if cloud.claim(exp_id):
        execute(exp_id, st["config"])


def submit(strategy_id: str, overrides: Optional[Dict[str, Any]] = None, name: Optional[str] = None,
           saved: bool = True, market=None, background: bool = True) -> str:
    cfg = build_config(strategy_id, overrides)
    exp_id = create(cfg, name, saved)
    cloud = _cloud()
    if cloud is not None:
        if not background and cloud.claim(exp_id):
            execute(exp_id, cfg, market)
        return exp_id
    if background:
        th = threading.Thread(target=execute, args=(exp_id, cfg, market), daemon=True, name=f"homr-{exp_id}")
        _JOBS[exp_id] = th
        th.start()
    else:
        execute(exp_id, cfg, market)
    return exp_id


def _row_meta(r: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": r["id"], "strategy_id": r["strategy_id"], "name": r["name"], "universe": r["universe"],
        "direction": r["direction"], "config_hash": r["config_hash"], "status": r["status"],
        "progress": r["progress"], "stage": r["stage"], "error": r["error"], "created_at": r["created_at"],
        "finished_at": r["finished_at"], "saved": bool(r["saved"]),
        "cost_mode": r["cost_mode"] or "default",
        "metrics": json.loads(r["metrics_json"]) if r["metrics_json"] else None,
    }


_META = ("id, strategy_id, name, universe, direction, config_hash, status, progress, stage, error,"
         " created_at, finished_at, saved, metrics_json, json_extract(config_json, '$.costs.mode') AS cost_mode")


def status(exp_id: str) -> Optional[Dict[str, Any]]:
    cloud = _cloud()
    if cloud is not None:
        return cloud.status(exp_id)
    with connect() as c:
        r = c.execute(f"SELECT {_META}, config_json FROM experiments WHERE id=?", (exp_id,)).fetchone()
    if r is None:
        return None
    out = _row_meta(r)
    out["config"] = json.loads(r["config_json"])
    return out


def list_experiments(strategy_id: Optional[str] = None, limit: int = 100, saved_only: bool = False):
    cloud = _cloud()
    if cloud is not None:
        return cloud.list(normalize_strategy(strategy_id) if strategy_id else None, limit, saved_only)
    q = f"SELECT {_META} FROM experiments"
    where, args = [], []
    if strategy_id:
        where.append("strategy_id=?")
        args.append(normalize_strategy(strategy_id))
    if saved_only:
        where.append("saved=1")
    if where:
        q += " WHERE " + " AND ".join(where)
    q += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
    args.append(int(limit))
    with connect() as c:
        return [_row_meta(r) for r in c.execute(q, args).fetchall()]


def get_summary(exp_id: str) -> Optional[Dict[str, Any]]:
    cloud = _cloud()
    if cloud is not None:
        return cloud.summary(exp_id)
    with connect() as c:
        r = c.execute("SELECT summary, name FROM experiments WHERE id=?", (exp_id,)).fetchone()
    if r is None or r["summary"] is None:
        return None
    out = json.loads(gzip.decompress(r["summary"]))
    out["id"], out["name"] = exp_id, r["name"]
    return out


def update_meta(exp_id: str, name: Optional[str] = None, saved: Optional[bool] = None) -> bool:
    cloud = _cloud()
    if cloud is not None:
        return cloud.update_meta(exp_id, name, saved)
    kw: Dict[str, Any] = {}
    if name is not None:
        kw["name"] = name
    if saved is not None:
        kw["saved"] = int(saved)
    if status(exp_id) is None:
        return False
    if kw:
        _update(exp_id, **kw)
    return True


def delete(exp_id: str) -> bool:
    st = status(exp_id)
    if st is None:
        return False
    if st["status"] in ("queued", "running"):
        raise ValueError("cannot delete a running experiment")
    cloud = _cloud()
    if cloud is not None:
        return cloud.delete(exp_id)
    with connect() as c:
        for t in ("vintages", "legs", "positions"):
            c.execute(f"DELETE FROM {t} WHERE exp_id=?", (exp_id,))
        c.execute("DELETE FROM experiments WHERE id=?", (exp_id,))
    return True


def vintages(exp_id: str, offset: int = 0, limit: int = 200, date: Optional[str] = None) -> Dict[str, Any]:
    with connect(exp_id) as c:
        if date:
            rows = c.execute(
                "SELECT payload FROM vintages WHERE exp_id=? AND vintage_id IN"
                " (SELECT DISTINCT vintage_id FROM positions WHERE exp_id=? AND date=?) ORDER BY open_date",
                (exp_id, exp_id, date),
            ).fetchall()
            total = len(rows)
            rows = rows[offset: offset + limit]
        else:
            total = c.execute("SELECT COUNT(*) FROM vintages WHERE exp_id=?", (exp_id,)).fetchone()[0]
            rows = c.execute("SELECT payload FROM vintages WHERE exp_id=? ORDER BY open_date LIMIT ? OFFSET ?",
                             (exp_id, limit, offset)).fetchall()
    return {"total": total, "items": [json.loads(r[0]) for r in rows]}


# Legs closed today keep their realised daily P&L but no end-of-day exposure.
_LIVE = "COALESCE(l.exit_date_actual, '') <> p.date"
_EOD_CONTRACT_COLS = ", ".join(
    [f"COUNT(DISTINCT CASE WHEN {_LIVE} THEN p.vintage_id END) AS vintages", "MAX(p.mark) AS mark",
     f"SUM(CASE WHEN {_LIVE} THEN l.lots ELSE 0 END) AS lots"]
    + [f"SUM(CASE WHEN {_LIVE} THEN p.{k} ELSE 0 END) AS {k}"
       for k in ("market_value", "dollar_delta", "gamma", "vega", "theta", "unrealized_pnl")])


def positions(exp_id: str, date: Optional[str] = None, vintage_id: Optional[str] = None,
              contract: Optional[str] = None, offset: int = 0, limit: int = 500) -> Dict[str, Any]:
    where, args = ["p.exp_id=?"], [exp_id]
    if date:
        where.append("p.date=?")
        args.append(date)
    if vintage_id:
        where.append("p.vintage_id=?")
        args.append(vintage_id)
    if contract:
        where.append("l.contract=?")
        args.append(contract)
    if not (date or vintage_id or contract):
        raise ValueError("provide date, vintage_id or contract")
    cond = " AND ".join(where)
    base = f"FROM positions p JOIN legs l ON l.exp_id=p.exp_id AND l.leg=p.leg WHERE {cond}"
    with connect(exp_id) as c:
        total = c.execute(f"SELECT COUNT(*) {base}", args).fetchone()[0]
        rows = c.execute(
            f"SELECT p.*, l.contract, l.cp, l.strike, l.bucket, l.lots, l.multiplier, l.expiry, l.open_date,"
            f" l.exit_date, l.entry_price, l.entry_mark, l.exit_reason, l.exit_date_actual, l.total_cost {base}"
            " ORDER BY p.date, l.open_date, l.strike LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()
        agg = None
        if date:
            agg = [dict(r) for r in c.execute(
                f"SELECT l.contract, l.cp, l.strike, l.expiry, {_EOD_CONTRACT_COLS},"
                f" SUM(p.daily_pnl) AS daily_pnl"
                f" {base} GROUP BY l.contract ORDER BY l.expiry, l.strike, l.cp", args)]
    items = [{k: r[k] for k in r.keys() if k != "exp_id"} for r in rows]
    return {"total": total, "items": items, "by_contract": agg}


def legs(exp_id: str, vintage_id: Optional[str] = None, contract: Optional[str] = None, limit: int = 500):
    q, args = "SELECT * FROM legs WHERE exp_id=?", [exp_id]
    if vintage_id:
        q += " AND vintage_id=?"
        args.append(vintage_id)
    if contract:
        q += " AND contract=?"
        args.append(contract)
    q += " ORDER BY leg LIMIT ?"
    args.append(limit)
    with connect(exp_id) as c:
        rows = c.execute(q, args).fetchall()
    return [{k: r[k] for k in r.keys() if k != "exp_id"} for r in rows]


def weights(exp_id: str, date: Optional[str] = None) -> Optional[Dict[str, Any]]:
    s = get_summary(exp_id)
    if s is None:
        return None
    w = s["weights"]
    snaps = w.get("snapshots") or []
    pick = None
    if snaps:
        pick = snaps[-1] if not date else min(snaps, key=lambda x: abs(
            (datetime.fromisoformat(x["date"]) - datetime.fromisoformat(date[:10])).days))
    t = s.get("theoretical")
    return {
        "id": exp_id, "method": w["method"], "definition": w["definition"], "kernel": w["kernel"],
        "order": w["order"], "available_dates": [x["date"] for x in snaps], "snapshot": pick,
        "selection": w["selection"], "replication_note": s["replication_note"],
        "comparison": {
            "actual": {"performance": {k: v for k, v in s["performance"].items() if not isinstance(v, dict)},
                       "exposure": s["exposure"]["average"]},
            "theoretical": None if not t else {
                "performance": {k: v for k, v in t["performance"].items() if not isinstance(v, dict)},
                "exposure": t["exposure"]["average"], "corr_with_actual": t["corr_with_actual"]},
        },
    }
