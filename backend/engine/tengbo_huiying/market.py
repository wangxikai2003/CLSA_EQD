"""Load IF/IM next-month futures panels + MO put chain from cffex_vol + spot."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import pandas as pd

try:
    from data_paths import cffex_vol as _dp_cffex
    from data_paths import index_spot as _dp_index_spot
except Exception:  # pragma: no cover
    _dp_cffex = None
    _dp_index_spot = None

ROOT = Path(__file__).resolve().parents[3]


def _cffex_path() -> Path:
    if _dp_cffex is not None:
        try:
            return _dp_cffex()
        except FileNotFoundError:
            pass
    for p in (ROOT / "data" / "cffex_vol.sqlite", ROOT.parent / "data" / "cffex_vol.sqlite"):
        if p.exists() and p.stat().st_size > 0:
            return p
    raise FileNotFoundError("cffex_vol.sqlite")


def _spot_path() -> Path:
    if _dp_index_spot is not None:
        try:
            return _dp_index_spot()
        except FileNotFoundError:
            pass
    for p in (ROOT / "data" / "index_spot.parquet", ROOT.parent / "data" / "index_spot.parquet"):
        if p.exists() and p.stat().st_size > 0:
            return p
    raise FileNotFoundError("index_spot.parquet")


def load_spot(code: str) -> pd.Series:
    path = _spot_path()
    df = pd.read_parquet(path)
    col_code = "wind_code" if "wind_code" in df.columns else "code"
    col_date = "trade_date" if "trade_date" in df.columns else "date"
    col_px = "close" if "close" in df.columns else "px"
    sub = df[df[col_code] == code][[col_date, col_px]].copy()
    if sub.empty:
        raise ValueError(f"spot missing for {code}")
    sub[col_date] = pd.to_datetime(sub[col_date]).dt.strftime("%Y-%m-%d")
    s = sub.set_index(col_date)[col_px].astype(float).sort_index()
    return s[~s.index.duplicated(keep="last")]


def _load_futures_raw(product: str, fut_root: str) -> pd.DataFrame:
    db = _cffex_path()
    con = sqlite3.connect(str(db))
    try:
        df = pd.read_sql_query(
            "SELECT trade_date, wind_code, contract_ym, settle, close "
            "FROM futures_eod WHERE product=? AND upper(wind_code) LIKE ?",
            con,
            params=(product, f"{fut_root.upper()}%"),
        )
    finally:
        con.close()
    if df.empty:
        raise ValueError(f"no futures for product={product} root={fut_root}")
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    df["settle"] = pd.to_numeric(df["settle"], errors="coerce")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["px"] = df["settle"].fillna(df["close"])
    return df.dropna(subset=["px"])


def build_contract_ladder(fut: pd.DataFrame, roll_early_days: int = 3) -> pd.DataFrame:
    """Daily next-month (2nd listed) contract; optional early roll shift."""
    last = (
        fut.groupby("wind_code", as_index=False)["trade_date"]
        .max()
        .rename(columns={"trade_date": "last_trade_date"})
    )
    fut = fut.merge(last, on="wind_code", how="left")
    rows = []
    for d, g in fut.groupby("trade_date", sort=True):
        alive = g.sort_values(["last_trade_date", "wind_code"]).reset_index(drop=True)
        if len(alive) < 2:
            continue
        nxt = alive.iloc[1]
        rows.append(
            {
                "date": d,
                "held_code": nxt["wind_code"],
                "held_px": float(nxt["px"]),
                "front_code": alive.iloc[0]["wind_code"],
                "front_px": float(alive.iloc[0]["px"]),
            }
        )
    ladder = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    if ladder.empty:
        raise ValueError("empty contract ladder")

    if roll_early_days > 0:
        shifted_code = ladder["held_code"].shift(-roll_early_days).ffill()
        code_px = fut.set_index(["trade_date", "wind_code"])["px"]
        held_code: List[str] = []
        held_px: List[float] = []
        for i, row in ladder.iterrows():
            code = str(shifted_code.iloc[i]) if pd.notna(shifted_code.iloc[i]) else str(row["held_code"])
            try:
                px = float(code_px.loc[(row["date"], code)])
            except Exception:
                code = str(row["held_code"])
                px = float(row["held_px"])
            held_code.append(code)
            held_px.append(px)
        ladder["held_code"] = held_code
        ladder["held_px"] = held_px
    return ladder


@dataclass
class SleeveMarket:
    key: str
    spot: pd.Series
    ladder: pd.DataFrame
    panel: pd.DataFrame
    multiplier: float
    margin: float
    jc_ratio: list


@dataclass
class OptionMarket:
    puts: pd.DataFrame
    multiplier: float
    fut_leg: str


def load_sleeve(
    *,
    key: str,
    spot_code: str,
    opt_product: str,
    fut_root: str,
    multiplier: float,
    margin: float,
    jc_ratio: list,
    roll_early_days: int,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> SleeveMarket:
    fut = _load_futures_raw(opt_product, fut_root)
    spot = load_spot(spot_code)
    ladder = build_contract_ladder(fut, roll_early_days=roll_early_days)
    if start:
        ladder = ladder[ladder["date"] >= start]
        spot = spot[spot.index >= start]
    if end:
        ladder = ladder[ladder["date"] <= end]
        spot = spot[spot.index <= end]
    if ladder.empty:
        raise ValueError(f"no ladder rows for {key} after date filter")
    return SleeveMarket(
        key=key,
        spot=spot,
        ladder=ladder.reset_index(drop=True),
        panel=fut,
        multiplier=float(multiplier),
        margin=float(margin),
        jc_ratio=list(jc_ratio),
    )


def load_puts(
    *,
    opt_product: str,
    spot_code: str,
    multiplier: float,
    fut_leg: str,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> OptionMarket:
    db = _cffex_path()
    con = sqlite3.connect(str(db))
    try:
        df = pd.read_sql_query(
            "SELECT trade_date, wind_code, expiry, strike, mid_price "
            "FROM option_iv WHERE product=? AND upper(cp) IN ('P','PUT')",
            con,
            params=(opt_product,),
        )
    finally:
        con.close()
    if df.empty:
        raise ValueError(f"no puts for {opt_product}")
    df["date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    df["expiry"] = pd.to_datetime(df["expiry"]).dt.strftime("%Y-%m-%d")
    df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
    df["close"] = pd.to_numeric(df["mid_price"], errors="coerce")
    df = df.dropna(subset=["strike", "close"])
    spot = load_spot(spot_code)
    spot_df = spot.rename("spot").rename_axis("date").reset_index()
    df = df.merge(spot_df, on="date", how="inner")
    if start:
        df = df[df["date"] >= start]
    if end:
        df = df[df["date"] <= end]
    if df.empty:
        raise ValueError("empty put panel after filter")
    return OptionMarket(
        puts=df.reset_index(drop=True),
        multiplier=float(multiplier),
        fut_leg=fut_leg,
    )


def source_key() -> str:
    cffex = _cffex_path()
    spot = _spot_path()
    return f"db:{cffex.stat().st_mtime_ns}|spot:{spot.stat().st_mtime_ns}"
