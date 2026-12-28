"""Dollar gamma (GEX sign) for CFFEX index, SHFE/INE and overseas listed options."""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import pandas as pd

# Multipliers: CFFEX index pts → CNY; AU = 1000 g; CU = 5 t.
PRODUCT_META: dict[str, dict[str, Any]] = {
    "HO": {"multiplier": 100.0, "family": "cffex", "label": "上证50"},
    "IO": {"multiplier": 100.0, "family": "cffex", "label": "沪深300"},
    "MO": {"multiplier": 100.0, "family": "cffex", "label": "中证1000"},
    "AU": {"multiplier": 1000.0, "family": "commodity", "label": "沪金"},
    "CU": {"multiplier": 5.0, "family": "commodity", "label": "沪铜"},
    "SC": {"multiplier": 1000.0, "family": "commodity", "label": "原油"},
    "GC": {"multiplier": 100.0, "family": "overseas", "label": "COMEX金"},
    "CL": {"multiplier": 1000.0, "family": "overseas", "label": "NYMEX原油"},
    "ES": {"multiplier": 50.0, "family": "overseas", "label": "标普期货"},
}
PRODUCTS = tuple(PRODUCT_META.keys())


def cash_gamma_1pct(
    F: float,
    K: float,
    t: float,
    sigma: float,
    r: float = 0.0,
    *,
    multiplier: float = 100.0,
) -> float:
    """One contract, 1% move: γ_F · m · F² · 0.01. Call and put share |γ|."""
    from engine.black76 import black76_greeks, report_greeks

    g = black76_greeks(F, K, t, sigma, r, "C")["gamma"]
    return float(
        report_greeks(
            delta=0.0,
            gamma=g,
            vega=0.0,
            theta=0.0,
            underlier=F,
            multiplier=multiplier,
        )["cash_gamma_1pct_delta"]
    )


def signed_dollar_gamma(
    *,
    F: float,
    K: float,
    t: float,
    sigma: float,
    cp: str,
    oi: float,
    r: float = 0.0,
    multiplier: float = 100.0,
) -> Optional[float]:
    """GEX sign: calls positive, puts negative. None when inputs are unusable."""
    side = (cp or "").upper()[:1]
    if side not in ("C", "P"):
        return None
    try:
        F, K, t, sigma, oi, multiplier = (
            float(F),
            float(K),
            float(t),
            float(sigma),
            float(oi),
            float(multiplier),
        )
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(x) for x in (F, K, t, sigma, oi, multiplier)):
        return None
    if F <= 0 or K <= 0 or t <= 0 or sigma <= 0 or oi < 0 or multiplier <= 0:
        return None
    unit = cash_gamma_1pct(F, K, t, sigma, r, multiplier=multiplier)
    sign = 1.0 if side == "C" else -1.0
    return sign * unit * oi


def aggregate_rows(rows: list[dict[str, Any]], *, multiplier: float) -> dict[str, Any]:
    """Sum signed dollar gamma by expiry × strike and by strike."""
    cells: dict[tuple[str, float], dict[str, float]] = {}
    skipped_iv = 0
    skipped_oi = 0
    used = 0
    for row in rows:
        if row.get("iv") is None or (isinstance(row.get("iv"), float) and math.isnan(row["iv"])):
            skipped_iv += 1
            continue
        if row.get("oi") is None or (isinstance(row.get("oi"), float) and math.isnan(row["oi"])):
            skipped_oi += 1
            continue
        val = signed_dollar_gamma(
            F=row["forward"],
            K=row["strike"],
            t=row["ttm"],
            sigma=row["iv"],
            cp=row["cp"],
            oi=row["oi"],
            r=float(row.get("r") or 0.0),
            multiplier=multiplier,
        )
        if val is None:
            skipped_iv += 1
            continue
        used += 1
        expiry = str(row["expiry"])
        strike = float(row["strike"])
        slot = cells.setdefault(
            (expiry, strike),
            {"call": 0.0, "put": 0.0, "net": 0.0, "call_oi": 0.0, "put_oi": 0.0},
        )
        side = str(row["cp"]).upper()[:1]
        if side == "C":
            slot["call"] += val
            slot["call_oi"] += float(row["oi"])
        else:
            slot["put"] += val
            slot["put_oi"] += float(row["oi"])
        slot["net"] += val

    cell_rows = [
        {
            "expiry": expiry,
            "strike": strike,
            "call": slot["call"],
            "put": slot["put"],
            "net": slot["net"],
            "call_oi": slot["call_oi"],
            "put_oi": slot["put_oi"],
        }
        for (expiry, strike), slot in sorted(cells.items(), key=lambda x: (x[0][0], x[0][1]))
    ]
    by_k: dict[float, dict[str, float]] = defaultdict(lambda: {"call": 0.0, "put": 0.0, "net": 0.0})
    for c in cell_rows:
        b = by_k[c["strike"]]
        b["call"] += c["call"]
        b["put"] += c["put"]
        b["net"] += c["net"]
    by_strike = [
        {"strike": k, "call": v["call"], "put": v["put"], "net": v["net"]}
        for k, v in sorted(by_k.items())
    ]
    expiries = sorted({c["expiry"] for c in cell_rows})
    strikes = sorted({c["strike"] for c in cell_rows})
    return {
        "cells": cell_rows,
        "by_strike": by_strike,
        "expiries": expiries,
        "strikes": strikes,
        "n_used": used,
        "n_skipped_no_iv": skipped_iv,
        "n_skipped_no_oi": skipped_oi,
    }


def _resolve_vol_db(product: str) -> Path:
    from data_paths import cffex_vol, commodity_vol_for, resolve
    from engine.market_catalog import resolve_vol_db

    meta = PRODUCT_META[product]
    if meta["family"] == "cffex":
        return cffex_vol()
    catalog_path = resolve_vol_db(product)
    if catalog_path is not None:
        return catalog_path
    name = f"commodity_vol_{product.lower()}.sqlite"
    path = resolve(name)
    if path is not None:
        return path
    fallback = commodity_vol_for(product)
    if fallback is not None:
        return fallback
    raise FileNotFoundError(name)


def _oi_map(product: str, trade_date: str) -> dict[str, float]:
    from data_paths import resolve

    # Prefer unified sidecar; fall back to CFFEX-only file for index products.
    candidates = ["option_oi.parquet", "cffex_option_oi.parquet"]
    path = None
    for name in candidates:
        path = resolve(name)
        if path is not None:
            break
    if path is None:
        raise FileNotFoundError("option_oi.parquet / cffex_option_oi.parquet")
    df = pd.read_parquet(
        path,
        columns=["product", "trade_date", "wind_code", "oi"],
    )
    # filters= may fail on older engines / mixed schemas — filter in pandas
    mask = (df["product"].astype(str).str.upper() == product) & (
        df["trade_date"].astype(str).str[:10] == trade_date
    )
    df = df.loc[mask]
    out: dict[str, float] = {}
    for code, oi in zip(df["wind_code"].astype(str), df["oi"]):
        if oi is None or (isinstance(oi, float) and math.isnan(oi)):
            continue
        out[str(code)] = float(oi)
    return out


def list_products() -> list[dict[str, Any]]:
    out = []
    for pid, meta in PRODUCT_META.items():
        available = True
        try:
            _resolve_vol_db(pid)
        except Exception:
            available = False
        out.append(
            {
                "id": pid,
                "label": meta["label"],
                "family": meta["family"],
                "multiplier": meta["multiplier"],
                "available": available,
            }
        )
    return out


def build_dollar_gamma(product: str, trade_date: Optional[str] = None) -> dict[str, Any]:
    import sqlite3

    prod = (product or "IO").upper()
    if prod not in PRODUCT_META:
        raise KeyError(f"product must be one of {PRODUCTS}")
    meta = PRODUCT_META[prod]
    multiplier = float(meta["multiplier"])
    db = _resolve_vol_db(prod)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        if not trade_date:
            trade_date = conn.execute(
                "SELECT MAX(trade_date) FROM option_iv WHERE product=?",
                (prod,),
            ).fetchone()[0]
        else:
            hit = conn.execute(
                "SELECT 1 FROM option_iv WHERE product=? AND trade_date=? LIMIT 1",
                (prod, trade_date),
            ).fetchone()
            if not hit:
                trade_date = conn.execute(
                    "SELECT MAX(trade_date) FROM option_iv WHERE product=? AND trade_date<=?",
                    (prod, trade_date),
                ).fetchone()[0]
        if not trade_date:
            raise FileNotFoundError(f"no option_iv for {prod}")
        rows_db = conn.execute(
            """
            SELECT wind_code, expiry, ttm, strike, cp, forward, iv, r
              FROM option_iv
             WHERE product=? AND trade_date=?
            """,
            (prod, trade_date),
        ).fetchall()
    finally:
        conn.close()
    if not rows_db:
        raise FileNotFoundError(f"no option_iv for {prod} on {trade_date}")
    oi_map = _oi_map(prod, trade_date)
    payload_rows = []
    forwards = []
    for r in rows_db:
        if r["forward"] is not None:
            forwards.append(float(r["forward"]))
        oi = oi_map.get(str(r["wind_code"]))
        payload_rows.append(
            {
                "wind_code": r["wind_code"],
                "expiry": r["expiry"],
                "ttm": r["ttm"],
                "strike": r["strike"],
                "cp": r["cp"],
                "forward": r["forward"],
                "iv": r["iv"],
                "r": r["r"],
                "oi": oi,
            }
        )
    agg = aggregate_rows(payload_rows, multiplier=multiplier)
    spot = float(pd.Series(forwards).median()) if forwards else None
    return {
        "product": prod,
        "label": meta["label"],
        "trade_date": trade_date,
        "multiplier": multiplier,
        "convention": "gex_call_plus_put_minus",
        "formula": f"sign * γ * {multiplier:g} * F^2 * 0.01 * OI",
        "note": "Calls positive, puts negative (dealer-style GEX). Unit is cash gamma for a 1% move.",
        "spot": spot,
        "n_quotes": len(payload_rows),
        "products": list_products(),
        **agg,
    }
