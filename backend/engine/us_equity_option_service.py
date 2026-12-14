"""Read-only US equity / index option chains from CMDS OPRA parquet."""
from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any, Optional

import pyarrow.parquet as pq

from storage.us_equity_options_paths import (
    DEFAULT_UNIVERSES,
    UNIVERSES,
    resolve_universe_files,
)

_lock = threading.Lock()
_meta_cache: dict[str, Any] = {}


def _norm_date(d: str) -> str:
    s = str(d).strip().replace("-", "")[:8]
    if len(s) != 8 or not s.isdigit():
        raise ValueError(f"bad trade_date={d}")
    return s


def _norm_underlying(u: str) -> str:
    s = (u or "").strip().upper()
    if not s:
        raise ValueError("underlying required")
    if s in ("SPX", ".SPX"):
        return ".SPX"
    if s in ("NDX", ".NDX"):
        return ".NDX"
    if "." not in s and s.isalpha():
        return f"{s}.O"
    return s


def list_universes() -> list[dict[str, Any]]:
    out = []
    for uid in DEFAULT_UNIVERSES:
        spec = UNIVERSES[uid]
        try:
            files = resolve_universe_files(uid)
            available = True
            paths = {"eod": str(files["eod"]), "meta": str(files["meta"])}
        except Exception as e:
            available = False
            paths = {"error": str(e)}
        out.append(
            {
                "id": spec["id"],
                "label": spec["label"],
                "available": available,
                "paths": paths,
            }
        )
    return out


def _load_meta(universe: str):
    with _lock:
        if universe in _meta_cache:
            return _meta_cache[universe]
        files = resolve_universe_files(universe)
        table = pq.read_table(
            files["meta"],
            columns=["UNDERLYING", "RIC", "STRIKE_PRICE", "PUT_CALL_FLAG", "EXPIRATION_DATE"],
        )
        _meta_cache[universe] = table
        return table


def universe_for_underlying(underlying: str) -> str:
    u = _norm_underlying(underlying)
    if u.startswith("."):
        return "us_index"
    return "ndx30"


def list_underlyings(universe: str = "ndx30") -> list[dict[str, Any]]:
    key = (universe or "ndx30").strip().lower()
    if key not in UNIVERSES:
        raise KeyError(key)
    table = _load_meta(key)
    values = sorted({str(x) for x in table.column("UNDERLYING").to_pylist() if x})
    return [{"underlying": v, "product": _product_id(v), "universe": key} for v in values]


def _product_id(underlying: str) -> str:
    u = _norm_underlying(underlying)
    if u == ".SPX":
        return "SPX"
    if u == ".NDX":
        return "NDX"
    return u.split(".", 1)[0]


@lru_cache(maxsize=64)
def _dates_for_underlying_cached(universe: str, underlying: str) -> tuple[str, ...]:
    files = resolve_universe_files(universe)
    table = pq.read_table(
        files["eod"],
        columns=["TRADE_DATE"],
        filters=[("UNDERLYING", "=", underlying)],
    )
    if table.num_rows == 0:
        return tuple()
    dates = sorted(
        {
            _norm_date(str(x))
            for x in table.column("TRADE_DATE").to_pylist()
            if x is not None
        }
    )
    return tuple(dates)


def list_dates(underlying: str, universe: Optional[str] = None) -> list[str]:
    u = _norm_underlying(underlying)
    uni = (universe or universe_for_underlying(u)).strip().lower()
    return list(_dates_for_underlying_cached(uni, u))


def load_chain(
    underlying: str,
    trade_date: str,
    *,
    universe: Optional[str] = None,
    limit: int = 5000,
) -> dict[str, Any]:
    u = _norm_underlying(underlying)
    d = _norm_date(trade_date)
    uni = (universe or universe_for_underlying(u)).strip().lower()
    files = resolve_universe_files(uni)
    cols = [
        "SEC_ID",
        "TRADE_DATE",
        "UNDERLYING",
        "RIC",
        "STRIKE_PRICE",
        "PUT_CALL_FLAG",
        "EXPIRATION_DATE",
        "BID_PRICE",
        "ASK_PRICE",
        "MID_PRICE",
        "CLOSE_PRICE",
        "VOLUME",
        "OPEN_INTEREST",
    ]
    table = pq.read_table(
        files["eod"],
        columns=cols,
        filters=[
            ("UNDERLYING", "=", u),
            ("TRADE_DATE", "=", d),
        ],
    )
    n = table.num_rows
    if n == 0:
        raise FileNotFoundError(f"no chain for {u} on {d}")
    if n > limit:
        table = table.slice(0, limit)
    rows = table.to_pylist()
    quotes = []
    for r in rows:
        cp = str(r.get("PUT_CALL_FLAG") or "").upper()
        if cp.startswith("C"):
            cp = "C"
        elif cp.startswith("P"):
            cp = "P"
        bid = r.get("BID_PRICE")
        ask = r.get("ASK_PRICE")
        mid = r.get("MID_PRICE")
        close = r.get("CLOSE_PRICE")
        if mid is None and bid is not None and ask is not None:
            try:
                mid = (float(bid) + float(ask)) / 2.0
            except Exception:
                mid = None
        exp = r.get("EXPIRATION_DATE")
        quotes.append(
            {
                "ric": r.get("RIC"),
                "sec_id": r.get("SEC_ID"),
                "strike": r.get("STRIKE_PRICE"),
                "cp": cp,
                "expiry": _norm_date(str(exp)) if exp is not None else None,
                "bid": bid,
                "ask": ask,
                "mid": mid,
                "close": close,
                "volume": r.get("VOLUME"),
                "oi": r.get("OPEN_INTEREST"),
            }
        )
    expiries = sorted({q["expiry"] for q in quotes if q.get("expiry")})
    return {
        "universe": uni,
        "underlying": u,
        "product": _product_id(u),
        "trade_date": d,
        "n_quotes": len(quotes),
        "truncated": n > limit,
        "expiries": expiries,
        "quotes": quotes,
        "source": "cmds_opra",
        "note": "EOD quotes; IV/Greeks not included (use WRDS overlay later)",
    }
