"""Market Data product catalog across CFFEX, SHFE/INE, overseas, HK/US spots, OPRA."""
from __future__ import annotations

import math
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import pandas as pd

# id is the Market UI key. db_product is sqlite option_iv/futures_eod.product.
CATALOG: list[dict[str, Any]] = [
    {"id": "HO", "label": "HO 上证50", "group": "cn_equity", "group_label": "A股", "db_product": "HO", "kind": "option", "spot": "000016.SH", "corr": "SSE50", "bench": "IO"},
    {"id": "IO", "label": "IO 沪深300", "group": "cn_equity", "group_label": "A股", "db_product": "IO", "kind": "option", "spot": "000300.SH", "corr": "SHSZ300", "bench": "IO"},
    {"id": "MO", "label": "MO 中证1000", "group": "cn_equity", "group_label": "A股", "db_product": "MO", "kind": "option", "spot": "000852.SH", "corr": "CSI1000", "bench": "IO"},
    {"id": "HSI", "label": "HSI 恒生", "group": "hk_equity", "group_label": "港股", "kind": "spot", "corr": "HSI", "bench": "HSI"},
    {"id": "HSCEI", "label": "HSCEI 国企", "group": "hk_equity", "group_label": "港股", "kind": "spot", "corr": "HSCEI", "bench": "HSI"},
    {"id": "HSTECH", "label": "HSTECH 恒生科技", "group": "hk_equity", "group_label": "港股", "kind": "spot", "corr": "HSTECH", "bench": "HSI"},
    {"id": "700.HK", "label": "700.HK 腾讯", "group": "hk_equity", "group_label": "港股", "kind": "spot", "corr": "700.HK", "bench": "HSI"},
    {"id": "ES", "label": "ES 标普期货", "group": "us_equity", "group_label": "美股", "db_product": "ES", "kind": "option", "corr": "SPX", "bench": "ES"},
    {"id": "SPX", "label": "SPX 标普现货", "group": "us_equity", "group_label": "美股", "kind": "spot", "corr": "SPX", "bench": "ES"},
    {"id": "NDX", "label": "NDX 纳指现货", "group": "us_equity", "group_label": "美股", "kind": "spot", "corr": "NDX", "bench": "ES"},
    {"id": "AAPL", "label": "AAPL", "group": "us_equity", "group_label": "美股", "kind": "opra", "opra": "AAPL", "corr": "AAPL.US", "bench": "ES"},
    {"id": "AU", "label": "AU 沪金", "group": "shfe", "group_label": "上期所/上海能源", "db_product": "AU", "kind": "option", "bench": "AU"},
    {"id": "CU", "label": "CU 沪铜", "group": "shfe", "group_label": "上期所/上海能源", "db_product": "CU", "kind": "option", "bench": "CU"},
    {"id": "AG", "label": "AG 沪银", "group": "shfe", "group_label": "上期所/上海能源", "db_product": "AG", "kind": "futures", "bench": "AU"},
    {"id": "RU", "label": "RU 橡胶", "group": "shfe", "group_label": "上期所/上海能源", "db_product": "RU", "kind": "futures", "bench": "AU"},
    {"id": "SC", "label": "SC 原油", "group": "shfe", "group_label": "上期所/上海能源", "db_product": "SC", "kind": "option", "bench": "SC"},
    {"id": "GC", "label": "GC COMEX 金", "group": "overseas_cmdty", "group_label": "欧美商品", "db_product": "GC", "kind": "option", "bench": "GC"},
    {"id": "CL", "label": "CL NYMEX 原油", "group": "overseas_cmdty", "group_label": "欧美商品", "db_product": "CL", "kind": "option", "bench": "CL"},
]

_BY_ID = {p["id"]: p for p in CATALOG}

DG_MULTIPLIER = {
    "HO": 100.0,
    "IO": 100.0,
    "MO": 100.0,
    "AU": 1000.0,
    "CU": 5.0,
    "SC": 1000.0,
    "GC": 100.0,
    "CL": 1000.0,
    "ES": 50.0,
}


def get_spec(product: str) -> dict[str, Any]:
    pid = (product or "IO").strip()
    if pid.upper() in _BY_ID:
        return _BY_ID[pid.upper()]
    if pid in _BY_ID:
        return _BY_ID[pid]
    raise KeyError(f"unknown market product {product}")


def _exists(path: Optional[Path]) -> bool:
    return path is not None and path.exists() and path.stat().st_size > 0


def resolve_vol_db(product: str) -> Optional[Path]:
    spec = get_spec(product)
    dbp = spec.get("db_product")
    if not dbp or spec["kind"] not in ("option",):
        return None
    from data_paths import cffex_vol, commodity_vol_for, resolve

    if spec["group"] == "cn_equity":
        try:
            return cffex_vol()
        except FileNotFoundError:
            return None
    path = commodity_vol_for(str(dbp))
    if _exists(path):
        return path
    extract = resolve(f"commodity_vol_{str(dbp).lower()}.sqlite")
    if _exists(extract):
        return extract
    overseas = resolve("overseas_vol.sqlite")
    if _exists(overseas):
        return overseas
    return None


def resolve_fut_db(product: str) -> Optional[Path]:
    spec = get_spec(product)
    dbp = spec.get("db_product")
    if not dbp:
        return None
    vol = resolve_vol_db(product)
    if vol is not None:
        return vol
    from data_paths import commodity_db, cffex_vol, resolve

    if spec["group"] == "cn_equity":
        try:
            return cffex_vol()
        except FileNotFoundError:
            return None
    cmd = commodity_db()
    if _exists(cmd):
        return cmd
    overseas = resolve("overseas_vol.sqlite")
    if _exists(overseas):
        return overseas
    return None


def _corr_panel() -> Optional[Path]:
    from data_paths import resolve

    return resolve("corr_mark_cmds_panel.parquet")


def _us_eod() -> Optional[Path]:
    from data_paths import resolve

    return resolve("us_equity_eod_corr.parquet")


def _spot_path() -> Optional[Path]:
    from data_paths import index_spot

    return index_spot()


def _opra_available(underlying: str) -> bool:
    try:
        from storage.us_equity_options_paths import UNIVERSES, opra_file_available

        uni = "us_index" if str(underlying).upper() in ("SPX", ".SPX", "NDX", ".NDX") else "ndx30"
        meta = UNIVERSES[uni]
        return opra_file_available(meta["eod"]) and opra_file_available(meta["meta"])
    except Exception:
        return False


@lru_cache(maxsize=1)
def _corr_symbols() -> frozenset[str]:
    path = _corr_panel()
    if not _exists(path):
        return frozenset()
    try:
        df = pd.read_parquet(path, columns=["symbol"])
        return frozenset(df["symbol"].astype(str))
    except Exception:
        return frozenset()


@lru_cache(maxsize=1)
def _us_tickers() -> frozenset[str]:
    path = _us_eod()
    if not _exists(path):
        return frozenset()
    try:
        df = pd.read_parquet(path, columns=["BB_TICKER"])
        return frozenset(df["BB_TICKER"].astype(str))
    except Exception:
        return frozenset()


def _has_option_rows(product: str) -> bool:
    db = resolve_vol_db(product)
    spec = get_spec(product)
    dbp = spec.get("db_product")
    if db is None or not dbp:
        return False
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        hit = conn.execute(
            "SELECT 1 FROM option_iv WHERE product=? LIMIT 1", (dbp,)
        ).fetchone()
        conn.close()
        return bool(hit)
    except Exception:
        return False


def _has_fut_rows(product: str) -> bool:
    db = resolve_fut_db(product)
    spec = get_spec(product)
    dbp = spec.get("db_product")
    if db is None or not dbp:
        return False
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        hit = conn.execute(
            "SELECT 1 FROM futures_eod WHERE product=? LIMIT 1", (dbp,)
        ).fetchone()
        conn.close()
        return bool(hit)
    except Exception:
        return False


def _has_corr_symbol(symbol: str) -> bool:
    return symbol in _corr_symbols()


def _has_us_ticker(bb: str) -> bool:
    return bb in _us_tickers()


def capabilities(product: str) -> dict[str, bool]:
    spec = get_spec(product)
    kind = spec["kind"]
    has_opt = kind == "option" and _has_option_rows(product)
    has_fut = kind in ("option", "futures") and _has_fut_rows(product)
    has_spot = False
    if spec.get("spot") and _exists(_spot_path()):
        has_spot = True
    if spec.get("corr") and _has_corr_symbol(str(spec["corr"])):
        has_spot = True
    if spec["id"] == "AAPL" and _has_us_ticker("AAPL UW"):
        has_spot = True
    has_opra = kind == "opra" and _opra_available(str(spec.get("opra") or spec["id"]))
    has_px = has_fut or has_spot
    return {
        "surface": has_opt,
        "tquote": has_opt or has_opra,
        "cone": has_px,
        "rviv": has_px,
        "dgamma": spec["id"] in DG_MULTIPLIER and has_opt,
        "moments": has_px,
    }


def list_products() -> list[dict[str, Any]]:
    out = []
    for spec in CATALOG:
        caps = capabilities(spec["id"])
        out.append(
            {
                "id": spec["id"],
                "label": spec["label"],
                "group": spec["group"],
                "group_label": spec["group_label"],
                "kind": spec["kind"],
                "available": any(caps.values()),
                "caps": caps,
            }
        )
    return out


def _norm_dates(s: pd.Series) -> pd.Series:
    raw = s.astype(str).str.replace("-", "", regex=False).str[:8]
    return pd.to_datetime(raw, format="%Y%m%d", errors="coerce")


def load_close_series(product: str, source: str = "auto") -> tuple[pd.Series, str]:
    spec = get_spec(product)
    src = (source or "auto").lower()
    if src in ("auto", "futures") and spec.get("db_product") and spec["kind"] in ("option", "futures"):
        db = resolve_fut_db(product)
        if db is not None:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            fut = pd.read_sql(
                """
                SELECT trade_date, contract_ym, close FROM futures_eod
                 WHERE product=? AND close IS NOT NULL AND close > 0
                 ORDER BY trade_date, contract_ym
                """,
                conn,
                params=(spec["db_product"],),
            )
            conn.close()
            if not fut.empty:
                daily = (
                    fut.sort_values(["trade_date", "contract_ym"])
                    .groupby("trade_date", as_index=False)
                    .first()
                )
                daily["trade_date"] = pd.to_datetime(daily["trade_date"])
                px = daily.sort_values("trade_date").set_index("trade_date")["close"].astype(float)
                if src != "spot":
                    return px, f"futures_eod {spec['db_product']} near-month close"
    if src in ("auto", "spot", "futures"):
        if spec.get("spot"):
            path = _spot_path()
            if _exists(path):
                df = pd.read_parquet(path)
                sub = df[df["wind_code"] == spec["spot"]].copy()
                if not sub.empty:
                    sub["trade_date"] = pd.to_datetime(sub["trade_date"])
                    px = sub.sort_values("trade_date").set_index("trade_date")["close"].astype(float)
                    return px, f"index_spot {spec['spot']}"
        if spec.get("corr"):
            path = _corr_panel()
            if _exists(path):
                df = pd.read_parquet(path, columns=["symbol", "trade_date", "adj_close", "close"])
                sub = df[df["symbol"].astype(str) == str(spec["corr"])].copy()
                if not sub.empty:
                    sub["dt"] = _norm_dates(sub["trade_date"])
                    col = "adj_close" if sub["adj_close"].notna().any() else "close"
                    sub = sub.dropna(subset=["dt", col]).sort_values("dt")
                    px = sub.set_index("dt")[col].astype(float)
                    px = px[~px.index.duplicated(keep="last")]
                    return px, f"corr_panel {spec['corr']}"
        if spec["id"] == "AAPL":
            path = _us_eod()
            if _exists(path):
                df = pd.read_parquet(path)
                sub = df[df["BB_TICKER"].astype(str) == "AAPL UW"].copy()
                if not sub.empty:
                    sub["dt"] = _norm_dates(sub["TRADE_DATE"])
                    col = "ADJCLOSE_FORWARD" if "ADJCLOSE_FORWARD" in sub.columns and sub["ADJCLOSE_FORWARD"].notna().any() else "CLOSE_PRICE"
                    sub = sub.dropna(subset=["dt", col]).sort_values("dt")
                    px = sub.set_index("dt")[col].astype(float)
                    px = px[~px.index.duplicated(keep="last")]
                    return px, "us_equity_eod AAPL UW"
    raise FileNotFoundError(f"no close series for {product}")


def latest_option_date(product: str, date: Optional[str] = None) -> str:
    spec = get_spec(product)
    db = resolve_vol_db(product)
    if db is None:
        raise FileNotFoundError(f"no option db for {product}")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dbp = spec["db_product"]
    if date:
        hit = conn.execute(
            "SELECT MAX(trade_date) FROM option_iv WHERE product=? AND trade_date<=?",
            (dbp, date),
        ).fetchone()[0]
    else:
        hit = conn.execute(
            "SELECT MAX(trade_date) FROM option_iv WHERE product=?",
            (dbp,),
        ).fetchone()[0]
    conn.close()
    if not hit:
        raise FileNotFoundError(f"no option_iv for {product}")
    return str(hit)


def load_option_iv(product: str, date: Optional[str] = None) -> tuple[pd.DataFrame, str]:
    spec = get_spec(product)
    db = resolve_vol_db(product)
    if db is None:
        raise FileNotFoundError(f"no option db for {product}")
    trade_date = latest_option_date(product, date)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    df = pd.read_sql(
        """
        SELECT wind_code, expiry, ttm, strike, cp, iv, forward, mid_price, log_moneyness, r
          FROM option_iv WHERE product=? AND trade_date=?
        """,
        conn,
        params=(spec["db_product"], trade_date),
    )
    conn.close()
    if df.empty:
        raise FileNotFoundError(f"no option_iv for {product} {trade_date}")
    return df, trade_date


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def build_surface(product: str, date: Optional[str] = None, side: str = "otm") -> dict[str, Any]:
    spec = get_spec(product)
    db = resolve_vol_db(product)
    if db is None:
        raise FileNotFoundError(f"no option db for {product}")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    dbp = spec["db_product"]
    slices_out: list[dict[str, Any]] = []
    trade_date = None
    if _table_exists(conn, "surface_meta") and _table_exists(conn, "svi_slices"):
        if date:
            trade_date = date
        else:
            row = conn.execute(
                """SELECT trade_date FROM surface_meta
                    WHERE product=? AND n_slices>0 ORDER BY trade_date DESC LIMIT 1""",
                (dbp,),
            ).fetchone()
            trade_date = row["trade_date"] if row else None
        if trade_date:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(svi_slices)").fetchall()}
            q = "SELECT * FROM svi_slices WHERE product=? AND trade_date=?"
            args: list[Any] = [dbp, trade_date]
            if "side" in cols:
                q += " AND side=?"
                args.append(side)
            q += " ORDER BY ttm"
            rows = conn.execute(q, args).fetchall()
            for r in rows:
                ttm = float(r["ttm"])
                jw_v = float(r["jw_v"]) if "jw_v" in r.keys() and r["jw_v"] is not None else None
                atm = math.sqrt(max(jw_v, 0.0)) if jw_v is not None else None
                slices_out.append(
                    {
                        "expiry": r["expiry"] if "expiry" in r.keys() else None,
                        "ttm": ttm,
                        "forward": float(r["forward"]) if "forward" in r.keys() and r["forward"] is not None else None,
                        "n_quotes": int(r["n_quotes"]) if "n_quotes" in r.keys() and r["n_quotes"] is not None else None,
                        "raw": {
                            "a": float(r["a"]),
                            "b": float(r["b"]),
                            "rho": float(r["rho"]),
                            "m": float(r["m"]),
                            "sigma": float(r["sigma"]),
                        },
                        "jw": {
                            "v": jw_v,
                            "psi": float(r["jw_psi"]) if "jw_psi" in r.keys() and r["jw_psi"] is not None else None,
                            "p": float(r["jw_p"]) if "jw_p" in r.keys() and r["jw_p"] is not None else None,
                            "c": float(r["jw_c"]) if "jw_c" in r.keys() and r["jw_c"] is not None else None,
                            "vtild": float(r["jw_vtild"]) if "jw_vtild" in r.keys() and r["jw_vtild"] is not None else None,
                        },
                        "w_atm": jw_v,
                        "rmse": float(r["rmse"]) if "rmse" in r.keys() and r["rmse"] is not None else None,
                        "atm_iv": atm,
                    }
                )
    conn.close()

    iv_df, iv_date = load_option_iv(product, date or trade_date)
    trade_date = iv_date
    if side == "call":
        iv_df = iv_df[iv_df["cp"] == "C"]
    elif side == "put":
        iv_df = iv_df[iv_df["cp"] == "P"]

    market_points = []
    points = []
    for r in iv_df.itertuples():
        if r.iv is None or (isinstance(r.iv, float) and math.isnan(r.iv)):
            continue
        k = float(r.log_moneyness) if r.log_moneyness is not None and not (isinstance(r.log_moneyness, float) and math.isnan(r.log_moneyness)) else (
            math.log(float(r.strike) / float(r.forward)) if r.forward else 0.0
        )
        pt = {
            "strike": float(r.strike),
            "ttm": float(r.ttm) if r.ttm is not None else None,
            "iv": float(r.iv),
            "cp": r.cp,
            "expiry": r.expiry,
            "k": k,
        }
        market_points.append(pt)
        points.append({"strike": pt["strike"], "ttm": pt["ttm"], "iv": pt["iv"]})

    if not slices_out:
        for expiry, g in iv_df.groupby("expiry"):
            g = g.dropna(subset=["iv", "strike"])
            if g.empty:
                continue
            fwd = float(g["forward"].median()) if g["forward"].notna().any() else float(g["strike"].median())
            ttm = float(g["ttm"].median()) if g["ttm"].notna().any() else 0.1
            atm_row = g.iloc[(g["strike"] - fwd).abs().argmin()]
            slices_out.append(
                {
                    "expiry": str(expiry),
                    "ttm": ttm,
                    "forward": fwd,
                    "n_quotes": int(len(g)),
                    "raw": None,
                    "jw": None,
                    "w_atm": None,
                    "rmse": None,
                    "atm_iv": float(atm_row["iv"]),
                }
            )
        slices_out.sort(key=lambda x: x["ttm"] or 0)

    # fill missing expiry on SVI slices from nearest option expiry by ttm
    if slices_out and any(s.get("expiry") in (None, "") for s in slices_out):
        exp_ttm = (
            iv_df.dropna(subset=["expiry", "ttm"])
            .groupby("expiry")["ttm"]
            .median()
            .to_dict()
        )
        for s in slices_out:
            if s.get("expiry"):
                continue
            if not exp_ttm:
                continue
            s["expiry"] = min(exp_ttm, key=lambda e: abs(float(exp_ttm[e]) - float(s["ttm"] or 0)))
            if s.get("forward") is None:
                sub = iv_df[iv_df["expiry"] == s["expiry"]]
                if not sub.empty and sub["forward"].notna().any():
                    s["forward"] = float(sub["forward"].median())

    spot = None
    if slices_out and slices_out[0].get("forward"):
        spot = float(slices_out[0]["forward"])
    elif not iv_df.empty and iv_df["forward"].notna().any():
        spot = float(iv_df["forward"].median())

    return {
        "product": spec["id"],
        "trade_date": trade_date,
        "side": side,
        "spot": spot,
        "n_slices": len(slices_out),
        "n_iv": len(market_points),
        "slices": slices_out,
        "points": points,
        "market_points": market_points,
        "matrix": None,
        "model": "JW-SVI" if any(s.get("raw") for s in slices_out) else "market-iv",
    }


def build_tquote(product: str, date: Optional[str] = None, expiry: Optional[str] = None) -> dict[str, Any]:
    spec = get_spec(product)
    if spec["kind"] == "opra":
        return _opra_tquote(spec, date, expiry)
    df, trade_date = load_option_iv(product, date)
    expiries = sorted({str(x) for x in df["expiry"].dropna().unique()})
    if not expiry and expiries:
        expiry = expiries[0]
    if expiry:
        df = df[df["expiry"].astype(str) == str(expiry)]
    if df.empty:
        raise FileNotFoundError(f"no tquote rows for {product} {trade_date} {expiry}")
    spot = float(df["forward"].median()) if df["forward"].notna().any() else float(df["strike"].median())
    ttm = float(df["ttm"].median()) if df["ttm"].notna().any() else 0.25
    by_k: dict[float, dict[str, Any]] = {}
    for r in df.itertuples():
        k = float(r.strike)
        slot = by_k.setdefault(k, {"strike": k, "call": None, "put": None})
        mid = float(r.mid_price) if r.mid_price is not None and not pd.isna(r.mid_price) else None
        iv = float(r.iv) if r.iv is not None and not pd.isna(r.iv) else None
        greeks = {"delta": None, "gamma": None}
        if iv is not None:
            from api.v1.market import _black76_greeks

            greeks = _black76_greeks(spot, k, float(r.ttm or ttm), iv, str(r.cp))
        tick = max(abs(mid or 0) * 0.005, 0.2) if mid is not None else None
        bid = (mid - tick) if mid is not None and tick is not None else mid
        ask = (mid + tick) if mid is not None and tick is not None else mid
        cell = {
            "bid": bid,
            "ask": ask,
            "mid": mid,
            "spread": (ask - bid) if bid is not None and ask is not None else None,
            "iv": iv,
            "delta": greeks.get("delta"),
            "gamma": greeks.get("gamma"),
            "oi": None,
            "volume": None,
            "source": "close",
        }
        if str(r.cp).upper().startswith("C"):
            slot["call"] = cell
        else:
            slot["put"] = cell
    board = sorted(by_k.values(), key=lambda x: x["strike"])
    atm = min(board, key=lambda x: abs(x["strike"] - spot))["strike"] if board else None
    return {
        "product": spec["id"],
        "trade_date": trade_date,
        "expiry": expiry,
        "expiries": expiries,
        "spot": spot,
        "atm_strike": atm,
        "ttm": ttm,
        "board": board,
        "source": "close",
    }


def _opra_tquote(spec: dict[str, Any], date: Optional[str], expiry: Optional[str]) -> dict[str, Any]:
    from engine.us_equity_option_service import list_dates, load_chain

    und = str(spec.get("opra") or spec["id"])
    dates = list_dates(und)
    if not dates:
        raise FileNotFoundError(f"no OPRA dates for {und}")
    if date:
        want = str(date).replace("-", "")[:8]
        le = [d for d in dates if d <= want]
        trade_date = le[-1] if le else dates[-1]
    else:
        trade_date = dates[-1]
    chain = load_chain(und, trade_date)
    quotes = chain.get("quotes") or []
    expiries = [str(x) for x in (chain.get("expiries") or [])]
    if not expiry and expiries:
        expiry = expiries[0]
    if expiry:
        exp_n = str(expiry).replace("-", "")[:8]
        quotes = [q for q in quotes if str(q.get("expiry") or "").replace("-", "")[:8] == exp_n]
        expiry = exp_n
    strikes = [float(q["strike"]) for q in quotes if q.get("strike") is not None]
    spot = float(pd.Series(strikes).median()) if strikes else 0.0
    by_k: dict[float, dict[str, Any]] = {}
    for q in quotes:
        if q.get("strike") is None:
            continue
        k = float(q["strike"])
        slot = by_k.setdefault(k, {"strike": k, "call": None, "put": None})
        bid = q.get("bid")
        ask = q.get("ask")
        mid = q.get("mid")
        cell = {
            "bid": None if bid is None else float(bid),
            "ask": None if ask is None else float(ask),
            "mid": None if mid is None else float(mid),
            "spread": (float(ask) - float(bid)) if bid is not None and ask is not None else None,
            "iv": None,
            "delta": None,
            "gamma": None,
            "oi": q.get("oi"),
            "volume": q.get("volume"),
            "source": "opra",
        }
        if q.get("cp") == "C":
            slot["call"] = cell
        else:
            slot["put"] = cell
    board = sorted(by_k.values(), key=lambda x: x["strike"])
    atm = min(board, key=lambda x: abs(x["strike"] - spot))["strike"] if board else None
    pretty = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:8]}"
    return {
        "product": spec["id"],
        "trade_date": pretty,
        "expiry": expiry,
        "expiries": expiries,
        "spot": spot,
        "atm_strike": atm,
        "ttm": None,
        "board": board,
        "source": "opra",
    }


def latest_atm_iv_pct(product: str) -> Optional[float]:
    try:
        surf = build_surface(product)
    except Exception:
        return None
    slices = surf.get("slices") or []
    if not slices:
        return None
    best = min(slices, key=lambda s: abs(float(s.get("ttm") or 0) * 365 - 63))
    atm = best.get("atm_iv")
    if atm is None:
        return None
    return float(atm) * 100.0 if float(atm) < 3 else float(atm)


def atm_iv_history(product: str, windows: tuple[int, ...] = (21, 42, 63, 126)) -> pd.DataFrame:
    spec = get_spec(product)
    db = resolve_vol_db(product)
    if db is None:
        return pd.DataFrame()
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dbp = spec["db_product"]
    rows = pd.DataFrame()
    if _table_exists(conn, "svi_slices"):
        try:
            rows = pd.read_sql(
                """
                SELECT trade_date, ttm, jw_v FROM svi_slices
                 WHERE product=? AND jw_v IS NOT NULL AND jw_v > 0
                 ORDER BY trade_date, ttm
                """,
                conn,
                params=(dbp,),
            )
        except Exception:
            rows = pd.DataFrame()
    if rows.empty:
        iv = pd.read_sql(
            """
            SELECT trade_date, ttm, strike, forward, iv FROM option_iv
             WHERE product=? AND iv IS NOT NULL AND iv > 0 AND forward IS NOT NULL
            """,
            conn,
            params=(dbp,),
        )
        conn.close()
        if iv.empty:
            return pd.DataFrame()
        iv["dist"] = (iv["strike"] - iv["forward"]).abs()
        atm = iv.sort_values(["trade_date", "ttm", "dist"]).groupby(["trade_date", "ttm"], as_index=False).first()
        atm["atm_iv"] = atm["iv"] * 100.0
        rows = atm[["trade_date", "ttm", "atm_iv"]]
    else:
        conn.close()
        rows["atm_iv"] = rows["jw_v"].clip(lower=0).pow(0.5) * 100.0
    rows["trade_date"] = pd.to_datetime(rows["trade_date"])
    rows["days"] = (rows["ttm"] * 365.0).round().astype(int)
    out: dict[str, pd.Series] = {}
    for w in windows:
        pick = (
            rows.assign(dist=(rows["days"] - w).abs())
            .sort_values(["trade_date", "dist"])
            .groupby("trade_date", as_index=True)
            .first()
        )
        out[f"IV_{w}_BM"] = pick["atm_iv"]
    return pd.DataFrame(out)
