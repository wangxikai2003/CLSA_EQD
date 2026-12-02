"""Map local WRDS / CMDS panels onto the canonical VRP engine schema."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def _bb_to_ticker(bb: Any) -> str:
    s = str(bb).strip()
    # e.g. "AAPL UW" → "AAPL"
    return s.split()[0].upper() if s else ""


def normalize_wrds_options(df: pd.DataFrame) -> pd.DataFrame:
    """WRDS OptionMetrics EOD → canonical options_df."""
    out = df.copy()
    colmap = {
        "date": "quote_date",
        "exdate": "expiration",
        "cp_flag": "option_type",
        "strike_price": "strike",
        "best_bid": "bid",
        "best_offer": "ask",
        "impl_volatility": "iv",
        "open_interest": "open_interest",
        "volume": "volume",
    }
    for src, dst in colmap.items():
        if src in out.columns and dst not in out.columns:
            out = out.rename(columns={src: dst})
    if "ticker" not in out.columns and "req_underlying" in out.columns:
        out["ticker"] = out["req_underlying"].astype(str).str.upper()
    out["quote_date"] = pd.to_datetime(out["quote_date"]).dt.date
    out["expiration"] = pd.to_datetime(out["expiration"]).dt.date
    out["option_type"] = out["option_type"].astype(str).str.upper().str[0]
    # WRDS strike often stored as strike*1000
    strike = pd.to_numeric(out["strike"], errors="coerce")
    if strike.median(skipna=True) > 500:  # heuristic
        out["strike"] = strike / 1000.0
    else:
        out["strike"] = strike
    out["bid"] = pd.to_numeric(out.get("bid"), errors="coerce")
    out["ask"] = pd.to_numeric(out.get("ask"), errors="coerce")
    out["mid"] = (out["bid"] + out["ask"]) / 2.0
    out["iv"] = pd.to_numeric(out.get("iv"), errors="coerce")
    keep = [
        "quote_date",
        "ticker",
        "expiration",
        "strike",
        "option_type",
        "bid",
        "ask",
        "mid",
        "iv",
        "volume",
        "open_interest",
    ]
    for c in keep:
        if c not in out.columns:
            out[c] = np.nan
    return out[keep]


def normalize_stock_panel(df: pd.DataFrame) -> pd.DataFrame:
    """CMDS / local equity EOD → canonical stock_prices_df."""
    out = df.copy()
    rename = {
        "trade_date": "quote_date",
        "TRADE_DATE": "quote_date",
        "bb_ticker": "ticker",
        "BB_TICKER": "ticker",
        "CLOSE_PRICE": "close",
        "ADJCLOSE_FORWARD": "adj_close",
        "adjclose_forward": "adj_close",
    }
    out = out.rename(columns={k: v for k, v in rename.items() if k in out.columns})
    if "ticker" in out.columns:
        out["ticker"] = out["ticker"].map(_bb_to_ticker)
    out["quote_date"] = pd.to_datetime(out["quote_date"]).dt.date
    out["close"] = pd.to_numeric(out.get("close"), errors="coerce")
    if "adj_close" not in out.columns or out["adj_close"].isna().all():
        out["adj_close"] = out["close"]
    else:
        out["adj_close"] = pd.to_numeric(out["adj_close"], errors="coerce")
        out["adj_close"] = out["adj_close"].fillna(out["close"])
    return out[["quote_date", "ticker", "close", "adj_close"]].dropna(subset=["quote_date", "ticker"])


def normalize_events(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["ticker"] = out["ticker"].astype(str).str.upper()
    out["ead_date"] = pd.to_datetime(out["ead_date"]).dt.date
    out["ead_timing"] = out.get("ead_timing", "UNKNOWN")
    out["ead_timing"] = out["ead_timing"].astype(str).str.upper()
    if "ex_div_date" in out.columns:
        out["ex_div_date"] = pd.to_datetime(out["ex_div_date"], errors="coerce").dt.date
    else:
        out["ex_div_date"] = pd.NaT
    return out
