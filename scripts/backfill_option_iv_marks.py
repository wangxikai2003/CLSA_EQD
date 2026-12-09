"""Backfill option_iv mark rows that were dropped when IV failed.

Historical build_vol_db skipped quotes with no Black-76 IV (deep ITM below
discounted intrinsic). Vol RV / HOM / ledger then kept yesterday's mid and
booked zero overnight PnL. This script inserts those Wind closes with iv=NULL
so MTM can mark to close without rebuilding SVI.

Usage:
  python pipeline/backfill_option_iv_marks.py
  python pipeline/backfill_option_iv_marks.py --db CLSA_EQD/data/cffex_vol.sqlite
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
# Repo root is CLSA_EQD; raw parquets live in sibling vol_trading/data
REPO = ROOT.parent
sys.path.insert(0, str(REPO / "pipeline"))

from build_vol_db import load_fut, load_opt, option_ym, rate_on  # noqa: E402
from vol_lib import implied_vol  # noqa: E402

DATA = REPO / "data" if (REPO / "data" / "300_index_option.parquet").exists() else ROOT / "data"
RATE_CODE = "SHIBORON.IR"

INDEX_PRODUCTS = [
    {
        "product": "IO",
        "opt_file": "300_index_option.parquet",
        "fut_file": "300_index_future.parquet",
        "fut_prefix": "IF",
    },
    {
        "product": "HO",
        "opt_file": "50_index_option.parquet",
        "fut_file": "50_index_future.parquet",
        "fut_prefix": "IH",
    },
    {
        "product": "MO",
        "opt_file": "1000_index_option.parquet",
        "fut_file": "1000_index_future.parquet",
        "fut_prefix": "IM",
    },
]


def _load_rates(conn: sqlite3.Connection) -> pd.Series:
    df = pd.read_sql(
        "SELECT trade_date, rate FROM rates_eod WHERE wind_code=?",
        conn,
        params=(RATE_CODE,),
    )
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df.set_index("trade_date")["rate"].sort_index()


def backfill_product(conn: sqlite3.Connection, cfg: dict, rate_series: pd.Series) -> int:
    product = cfg["product"]
    opt_path = DATA / cfg["opt_file"]
    fut_path = DATA / cfg["fut_file"]
    if not opt_path.exists() or not fut_path.exists():
        print(f"  skip {product}: missing parquet")
        return 0

    opt = load_opt(opt_path)
    fut = load_fut(fut_path)
    fut_map = {
        (pd.Timestamp(r.trade_date).strftime("%Y-%m-%d"), str(r.contract_ym)): float(r.close)
        for r in fut.itertuples(index=False)
        if pd.notna(r.close) and r.close > 0
    }
    fut_by_day: dict[str, list[tuple[str, float]]] = {}
    for (td, ym), s in fut_map.items():
        fut_by_day.setdefault(td, []).append((ym, s))

    existing = pd.read_sql(
        "SELECT trade_date, wind_code FROM option_iv WHERE product=?",
        conn,
        params=(product,),
    )
    have = set(zip(existing["trade_date"].astype(str), existing["wind_code"].astype(str)))

    rows = []
    for r in opt.itertuples(index=False):
        price = r.close
        if price is None or not (pd.notna(price) and np.isfinite(price) and float(price) > 0):
            continue
        price = float(price)
        td = pd.Timestamp(r.trade_date)
        td_s = td.strftime("%Y-%m-%d")
        key = (td_s, str(r.wind_code))
        if key in have:
            continue
        T = (pd.Timestamp(r.expiry) - td).days / 365.0
        if T <= 1e-6:
            continue
        ym = str(r.contract_ym)
        F = fut_map.get((td_s, ym))
        if F is None:
            cands = fut_by_day.get(td_s) or []
            if not cands:
                continue
            try:
                ymi = int(ym) if str(ym).isdigit() else 0
            except Exception:
                ymi = 0
            F = min(cands, key=lambda x: abs(int(x[0]) - ymi))[1]
        r_day = float(rate_on(rate_series, td))
        iv = implied_vol(price, F, float(r.strike), T, r_day, r.cp)
        if iv is not None and np.isfinite(iv) and iv > 0:
            # Should already be in DB if IV solves — still insert if somehow missing.
            iv_val = float(iv)
        else:
            iv_val = None
        k = float(np.log(float(r.strike) / F))
        rows.append(
            (
                product,
                td_s,
                str(r.wind_code),
                pd.Timestamp(r.expiry).strftime("%Y-%m-%d"),
                float(T),
                float(r.strike),
                str(r.cp),
                float(F),
                price,
                iv_val,
                k,
                r_day,
            )
        )

    if not rows:
        print(f"  {product}: nothing to backfill")
        return 0
    conn.executemany(
        "INSERT OR REPLACE INTO option_iv VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    n_null = sum(1 for x in rows if x[9] is None)
    print(f"  {product}: inserted {len(rows):,} mark rows ({n_null:,} with iv=NULL)")
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--db",
        type=Path,
        default=ROOT / "data" / "cffex_vol.sqlite",
        help="Target cffex_vol.sqlite",
    )
    ap.add_argument("--also-repo-data", action="store_true", help="Also copy/patch data/cffex_vol.sqlite")
    args = ap.parse_args()
    db = args.db
    if not db.exists():
        raise SystemExit(f"missing db: {db}")

    print(f"Backfilling marks into {db}")
    conn = sqlite3.connect(db)
    rates = _load_rates(conn)
    total = 0
    for cfg in INDEX_PRODUCTS:
        total += backfill_product(conn, cfg, rates)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    conn.close()
    print(f"Done. total inserted={total:,}")

    if args.also_repo_data:
        dest = DATA / "cffex_vol.sqlite"
        if dest.resolve() != db.resolve():
            import shutil

            shutil.copy2(db, dest)
            print(f"Copied -> {dest}")


if __name__ == "__main__":
    main()
