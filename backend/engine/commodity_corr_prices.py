"""Front-month commodity futures closes for realized correlation.

Correlation needs one price per product per day. Contract tapes are rolled into a
return-spliced continuous series so a roll does not print a fake jump.
"""

from __future__ import annotations

import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

# Public symbols match the Market Data commodity catalog.
# expiry:
#   delivery — last trade falls in the delivery month (most metals, ags, COMEX gold)
#   prior    — last trade falls in the month before delivery (INE SC, NYMEX CL)
COMMODITY_CATALOG: tuple[dict[str, str], ...] = (
    {"symbol": "CU", "name": "沪铜", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "AU", "name": "黄金", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "AG", "name": "白银", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "RU", "name": "橡胶", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "SC", "name": "原油", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "prior"},
    {"symbol": "M", "name": "豆粕", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "I", "name": "铁矿", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "C", "name": "玉米", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "SR", "name": "白糖", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "CF", "name": "棉花", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "MA", "name": "甲醇", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "TA", "name": "PTA", "market": "CN", "subregion": "CH", "currency": "CNY", "source": "cn", "expiry": "delivery"},
    {"symbol": "GC", "name": "COMEX黄金", "market": "US", "subregion": "US", "currency": "USD", "source": "gc", "expiry": "delivery"},
    {"symbol": "CL", "name": "NYMEX原油", "market": "US", "subregion": "US", "currency": "USD", "source": "cl", "expiry": "prior"},
)

COMMODITY_BY_SYMBOL = {row["symbol"]: row for row in COMMODITY_CATALOG}

_CONTINUOUS_CODE = re.compile(r"(?i)(?:c\d+|v\d+|cvoi\d*|voi\d*|continuous)$")
_YM = re.compile(r"^\d{4}$")

MIN_OBS = 60


def _resolve(name: str) -> Path | None:
    try:
        from data_paths import resolve

        p = resolve(name)
        if p is not None and p.exists() and p.stat().st_size > 0:
            return p
    except Exception:
        return None
    return None


def _db_for(source: str) -> Path | None:
    if source == "cn":
        try:
            from data_paths import commodity_db

            p = commodity_db()
            if p is not None and p.exists() and p.stat().st_size > 0:
                return p
        except Exception:
            pass
        return _resolve("commodity_fut.sqlite") or _resolve("commodity_vol.sqlite")
    if source == "gc":
        for name in ("commodity_vol_gc.sqlite", "overseas_vol.sqlite", "commodity_vol.sqlite"):
            p = _resolve(name)
            if p is not None:
                return p
        return None
    if source == "cl":
        for name in ("commodity_vol_cl.sqlite", "overseas_vol.sqlite", "commodity_vol.sqlite"):
            p = _resolve(name)
            if p is not None:
                return p
        return None
    return None


def _read_product(db: Path, product: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        df = pd.read_sql(
            "SELECT trade_date, wind_code, contract_ym, close FROM futures_eod "
            "WHERE product = ? AND close IS NOT NULL AND close > 0",
            con,
            params=[product],
        )
    finally:
        con.close()
    return df


def _listed_contracts(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    out["trade_date"] = pd.to_datetime(out["trade_date"])
    out["contract_ym"] = out["contract_ym"].astype(str).str.strip()
    out["wind_code"] = out["wind_code"].astype(str)
    out["close"] = pd.to_numeric(out["close"], errors="coerce")
    out = out[out["contract_ym"].map(lambda s: bool(_YM.match(s)))]
    out = out[~out["wind_code"].map(lambda s: bool(_CONTINUOUS_CODE.search(s)))]
    out = out[out["close"].notna() & (out["close"] > 0)]
    return out


def _front_mask(trade_date: pd.Timestamp, contract_ym: str, expiry: str) -> bool:
    year = 2000 + int(contract_ym[:2])
    month = int(contract_ym[2:])
    if month < 1 or month > 12:
        return False
    trade_ym = trade_date.year * 100 + trade_date.month
    contract_key = year * 100 + month
    if expiry == "prior":
        return contract_key > trade_ym
    return contract_key >= trade_ym


def front_continuous(df: pd.DataFrame, expiry: str = "delivery") -> pd.Series:
    """Return-spliced front close, indexed by trade date.

    The held contract is the nearest unexpired listed month. On a roll day the
    return uses the new contract's own previous close when that print exists.
    """
    listed = _listed_contracts(df)
    if listed.empty:
        return pd.Series(dtype=float)

    by_day: dict[pd.Timestamp, dict[str, float]] = {}
    for row in listed.itertuples(index=False):
        day = pd.Timestamp(row.trade_date).normalize()
        ym = str(row.contract_ym)
        if not _front_mask(day, ym, expiry):
            continue
        by_day.setdefault(day, {})[ym] = float(row.close)

    dates = sorted(by_day)
    if not dates:
        return pd.Series(dtype=float)

    level = None
    prev_front: str | None = None
    prev_day: pd.Timestamp | None = None
    out_dates: list[pd.Timestamp] = []
    out_px: list[float] = []
    for day in dates:
        book = by_day[day]
        front = min(book)
        px = book[front]
        if level is None:
            level = px
        else:
            assert prev_day is not None
            prev_book = by_day[prev_day]
            if prev_front is not None and front == prev_front and prev_front in prev_book and prev_book[prev_front] > 0:
                level = level * (px / prev_book[prev_front])
            elif front in prev_book and prev_book[front] > 0:
                level = level * (px / prev_book[front])
            # else: keep the level; missing overlap is not a tradable return
        out_dates.append(day)
        out_px.append(float(level))
        prev_front = front
        prev_day = day
    return pd.Series(out_px, index=pd.DatetimeIndex(out_dates), name="close")


def _series_for(spec: dict[str, str], db_override: Path | None = None) -> pd.Series:
    db = db_override or _db_for(spec["source"])
    if db is None:
        return pd.Series(dtype=float)
    try:
        raw = _read_product(db, spec["symbol"])
    except Exception:
        return pd.Series(dtype=float)
    return front_continuous(raw, expiry=spec["expiry"])


@lru_cache(maxsize=1)
def commodity_price_panel() -> pd.DataFrame:
    """Panel rows compatible with corr_mark_cmds_panel (symbol/trade_date/close)."""
    rows: list[dict[str, Any]] = []
    for spec in COMMODITY_CATALOG:
        series = _series_for(spec)
        if len(series) < MIN_OBS:
            continue
        for day, px in series.items():
            price = float(px)
            rows.append(
                {
                    "symbol": spec["symbol"],
                    "asset_type": "CMD",
                    "bb_ticker": spec["symbol"],
                    "wind_code": spec["symbol"],
                    "sec_id": "",
                    "trade_date": pd.Timestamp(day),
                    "open": price,
                    "close": price,
                    "adj_open": price,
                    "adj_close": price,
                    "adj_source": "front_continuous",
                }
            )
    if not rows:
        return pd.DataFrame(
            columns=[
                "symbol",
                "asset_type",
                "bb_ticker",
                "wind_code",
                "sec_id",
                "trade_date",
                "open",
                "close",
                "adj_open",
                "adj_close",
                "adj_source",
            ]
        )
    return pd.DataFrame(rows)


def available_commodities() -> list[dict[str, str]]:
    panel = commodity_price_panel()
    if panel.empty:
        return []
    counts = panel.groupby("symbol").size()
    out = []
    for spec in COMMODITY_CATALOG:
        if int(counts.get(spec["symbol"], 0)) >= MIN_OBS:
            out.append(dict(spec))
    return out


def clear_commodity_cache() -> None:
    commodity_price_panel.cache_clear()
