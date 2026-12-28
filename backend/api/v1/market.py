"""Market intelligence endpoints: yield curve, vol cone, T-quote, RV/IV, moments."""
from __future__ import annotations

import math
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/v1/market", tags=["market"])

ROOT = Path(__file__).resolve().parents[3]  # CLSA_EQD
REPO = ROOT.parent  # vol_trading
_DB_CANDIDATES = [
    ROOT / "data" / "cffex_vol.sqlite",
    Path("/app/data/cffex_vol.sqlite"),
]
_RATES_CANDIDATES = [
    ROOT / "data" / "rates_eod.parquet",
    Path("/app/data/rates_eod.parquet"),
    REPO / "data" / "rates_eod.parquet",
]

try:
    from data_paths import cffex_vol as _dp_cffex, rates_eod as _dp_rates
except Exception:  # pragma: no cover
    _dp_cffex = _dp_rates = None  # type: ignore


def _db() -> Path:
    if _dp_cffex is not None:
        try:
            return _dp_cffex()
        except FileNotFoundError:
            pass
    for p in _DB_CANDIDATES:
        if p.exists():
            return p
    raise HTTPException(503, "cffex_vol.sqlite not found")


def _rates_path() -> Path:
    if _dp_rates is not None:
        p = _dp_rates()
        if p is not None and p.exists():
            return p
    for p in _RATES_CANDIDATES:
        if p.exists():
            return p
    raise HTTPException(503, "rates_eod.parquet not found")


# Preset curves: China money-market + 10Y; US SOFR term structure
_MARKET_PRESETS = {
    "CN": [
        "SHIBORON.IR",
        "SHIBOR1W.IR",
        "SHIBOR1M.IR",
        "SHIBOR3M.IR",
        "SHIBOR6M.IR",
        "SHIBOR1Y.IR",
        "TB10Y.WI",
    ],
    "US": [
        "SOFR.IR",
        "SOFR1M.IR",
        "SOFR3M.IR",
        "SOFR6M.IR",
        "SOFR12M.IR",
    ],
}

_TENOR_MAP = {
    "SHIBORON.IR": 1 / 365,
    "SHIBOR1W.IR": 7 / 365,
    "SHIBOR1M.IR": 1 / 12,
    "SHIBOR3M.IR": 0.25,
    "SHIBOR6M.IR": 0.5,
    "SHIBOR1Y.IR": 1.0,
    "TB10Y.WI": 10.0,
    "CGB1Y.WI": 1.0,
    "CGB5Y.WI": 5.0,
    "CGB10Y.WI": 10.0,
    "SOFR.IR": 1 / 365,
    "SOFR1M.IR": 1 / 12,
    "SOFR3M.IR": 0.25,
    "SOFR6M.IR": 0.5,
    "SOFR12M.IR": 1.0,
}

_TENOR_SHORT = {
    "SHIBORON.IR": "ON",
    "SHIBOR1W.IR": "1W",
    "SHIBOR1M.IR": "1M",
    "SHIBOR3M.IR": "3M",
    "SHIBOR6M.IR": "6M",
    "SHIBOR1Y.IR": "1Y",
    "TB10Y.WI": "10Y",
    "CGB1Y.WI": "CGB1Y",
    "CGB5Y.WI": "CGB5Y",
    "CGB10Y.WI": "CGB10Y",
    "SOFR.IR": "SOFR",
    "SOFR1M.IR": "1M",
    "SOFR3M.IR": "3M",
    "SOFR6M.IR": "6M",
    "SOFR12M.IR": "12M",
}


@router.get("/yield-curve")
def yield_curve(
    market: str = Query("CN", description="CN|US preset; ignored if codes set"),
    codes: Optional[str] = Query(None, description="comma wind codes; overrides market"),
    asof: Optional[str] = None,
    history: str = Query("1W,1M,1Y", description="comma offsets to overlay"),
):
    df_all = pd.read_parquet(_rates_path())
    available = sorted({str(c) for c in df_all["wind_code"].unique()})
    mkt = (market or "CN").upper()
    if codes and codes.strip():
        code_list = [c.strip() for c in codes.split(",") if c.strip()]
        mkt = "CUSTOM"
    else:
        code_list = list(_MARKET_PRESETS.get(mkt, _MARKET_PRESETS["CN"]))

    df = df_all[df_all["wind_code"].isin(code_list)].copy()
    if df.empty:
        raise HTTPException(404, f"no rates for codes={code_list}")
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    if asof:
        asof_ts = pd.Timestamp(asof)
    else:
        asof_ts = df["trade_date"].max()

    def curve_at(ts: pd.Timestamp) -> List[Dict[str, Any]]:
        pts = []
        for code in code_list:
            g = df[df["wind_code"] == code]
            sub = g[g["trade_date"] <= ts]
            if sub.empty:
                continue
            row = sub.loc[sub["trade_date"].idxmax()]
            rate = float(row["rate"])
            rate_pct = float(row["rate"]) * 100.0
            pts.append(
                {
                    "code": code,
                    "label": _TENOR_SHORT.get(code, code.split(".")[0]),
                    "tenor_years": _TENOR_MAP.get(code, 1.0),
                    "rate": rate,
                    "rate_pct": rate_pct,
                    "trade_date": pd.Timestamp(row["trade_date"]).strftime("%Y-%m-%d"),
                }
            )
        pts.sort(key=lambda x: x["tenor_years"])
        return pts

    offsets = {
        "Current": asof_ts,
        "1W": asof_ts - pd.Timedelta(days=7),
        "1M": asof_ts - pd.Timedelta(days=30),
        "1Y": asof_ts - pd.Timedelta(days=365),
    }
    want = {"Current"} | {h.strip() for h in history.split(",") if h.strip()}
    series = {k: curve_at(v) for k, v in offsets.items() if k in want or k == "Current"}

    cur = {p["code"]: p["rate"] for p in series.get("Current", [])}
    spreads: Dict[str, float] = {}
    if mkt == "CN" or "TB10Y.WI" in cur:
        if "TB10Y.WI" in cur and "SHIBOR1Y.IR" in cur:
            spreads["10Y−1Y"] = (cur["TB10Y.WI"] - cur["SHIBOR1Y.IR"]) * 1e4
        if "SHIBOR1Y.IR" in cur and "SHIBOR3M.IR" in cur:
            spreads["1Y−3M"] = (cur["SHIBOR1Y.IR"] - cur["SHIBOR3M.IR"]) * 1e4
        if "SHIBOR3M.IR" in cur and "SHIBORON.IR" in cur:
            spreads["3M−ON"] = (cur["SHIBOR3M.IR"] - cur["SHIBORON.IR"]) * 1e4
    if mkt == "US" or "SOFR12M.IR" in cur:
        if "SOFR12M.IR" in cur and "SOFR3M.IR" in cur:
            spreads["12M−3M"] = (cur["SOFR12M.IR"] - cur["SOFR3M.IR"]) * 1e4
        if "SOFR3M.IR" in cur and "SOFR.IR" in cur:
            spreads["3M−SOFR"] = (cur["SOFR3M.IR"] - cur["SOFR.IR"]) * 1e4
        if "SOFR6M.IR" in cur and "SOFR1M.IR" in cur:
            spreads["6M−1M"] = (cur["SOFR6M.IR"] - cur["SOFR1M.IR"]) * 1e4

    return {
        "asof": asof_ts.strftime("%Y-%m-%d"),
        "market": mkt,
        "codes": code_list,
        "curves": series,
        "spreads": spreads,
        "presets": {k: v for k, v in _MARKET_PRESETS.items()},
        "available_codes": available,
    }


_TENOR_LABELS = {
    10: "10D",
    20: "1M",
    30: "1M",
    60: "2M",
    90: "3M",
    180: "6M",
    252: "1Y",
    270: "9M",
}


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _black76_greeks(F: float, K: float, t: float, sigma: float, cp: str) -> Dict[str, Optional[float]]:
    """Forward Black-76 delta / gamma (undiscounted)."""
    t = max(t, 1e-8)
    sigma = max(sigma, 1e-8)
    F = max(F, 1e-12)
    K = max(K, 1e-12)
    vol_sqrt = sigma * math.sqrt(t)
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * t) / vol_sqrt
    d2 = d1 - vol_sqrt
    gamma = _norm_pdf(d1) / (F * vol_sqrt)
    if cp == "C":
        delta = _norm_cdf(d1)
    else:
        delta = _norm_cdf(d1) - 1.0
    return {"delta": delta, "gamma": gamma, "d1": d1, "d2": d2}


@router.get("/products")
def market_products():
    from engine.market_catalog import list_products

    return {"products": list_products()}


@router.get("/surface")
def market_surface(
    product: str = Query("IO"),
    date: Optional[str] = None,
    side: str = Query("otm"),
):
    try:
        from engine.market_catalog import build_surface

        return build_surface(product, date, side)
    except KeyError as ex:
        raise HTTPException(400, str(ex)) from ex
    except FileNotFoundError as ex:
        raise HTTPException(404, str(ex)) from ex


@router.get("/moments")
def market_moments(
    products: Optional[str] = Query(None, description="comma product ids; default all available"),
    window: int = Query(63, description="21|63|126|252|504|756"),
):
    from engine.market_moments import moments_payload

    ids = [x.strip() for x in products.split(",") if x.strip()] if products else None
    return moments_payload(ids, window=window)


@router.get("/rv-iv-predict")
def rv_iv_predict(
    product: str = Query("IO", description="catalog product id"),
    mode: str = Query("rv", description="rv = from realized; bench = from benchmark IV"),
    source: str = Query("futures", description="futures near-month close | spot index"),
    benchmark: Optional[str] = Query(None, description="benchmark product for mode=bench; default IO"),
):
    """
    Port of research/exo_rv_iv into Market Data.
    Returns Mid/Bid/Offer vol quotes (%) plus chart series.
    """
    try:
        from engine.rv_iv_predict import PRODUCT_META, run_predict
    except Exception as ex:  # pragma: no cover
        raise HTTPException(500, f"rv_iv_predict engine unavailable: {ex}") from ex
    prod = product.strip()
    if prod.upper() in PRODUCT_META:
        prod = prod.upper()
    if prod not in PRODUCT_META:
        raise HTTPException(400, f"product must be one of {list(PRODUCT_META)}")
    try:
        return run_predict(prod, mode=mode, source=source, benchmark=benchmark)
    except FileNotFoundError as ex:
        raise HTTPException(503, str(ex)) from ex
    except ValueError as ex:
        raise HTTPException(400, str(ex)) from ex
    except Exception as ex:
        raise HTTPException(500, f"rv-iv-predict failed: {ex}") from ex


@router.get("/vol-cone")
def vol_cone(
    product: str = Query("IO"),
    windows: str = Query("10,20,30,60,90,180,252"),
):
    """Realized-vol cone + IV term + recent RV for Buy/Sell Vega overlays."""
    from engine.market_catalog import build_surface, load_close_series

    wins = [int(x) for x in windows.split(",") if x.strip()]
    try:
        px, _src = load_close_series(product)
    except KeyError as ex:
        raise HTTPException(400, str(ex)) from ex
    except FileNotFoundError as ex:
        raise HTTPException(404, str(ex)) from ex
    if px.empty:
        raise HTTPException(404, f"No prices for {product}")
    daily = px.sort_index()
    rets = np.log(daily).diff().dropna()

    cone = []
    for w in wins:
        if len(rets) < w + 5:
            continue
        rv = rets.rolling(w).std() * math.sqrt(252)
        rv = rv.dropna()
        # near-20 trading day mean of this window's RV series
        recent = float(rv.iloc[-20:].mean()) if len(rv) >= 5 else float(rv.iloc[-1])
        days = int(w)
        tenor = _TENOR_LABELS.get(days, f"{days}D")
        cone.append(
            {
                "window": days,
                "days": days,
                "tenor": tenor,
                "label": tenor,
                "min": float(rv.min()),
                "p25": float(rv.quantile(0.25)),
                "median": float(rv.median()),
                "p75": float(rv.quantile(0.75)),
                "max": float(rv.max()),
                "current_rv": float(rv.iloc[-1]),
                "recent_rv": recent,
                # band helpers for stacked areas (frontend)
                "band_core": float(rv.quantile(0.75) - rv.quantile(0.25)),
                "band_low": float(rv.quantile(0.25) - rv.min()),
                "band_high": float(rv.max() - rv.quantile(0.75)),
            }
        )

    date = None
    iv_term = []
    try:
        surf = build_surface(product)
        date = surf.get("trade_date")
        for sl in surf.get("slices") or []:
            ttm = float(sl.get("ttm") or 0)
            atm = sl.get("atm_iv")
            if atm is None:
                continue
            days = int(round(ttm * 365))
            iv_term.append(
                {
                    "ttm": ttm,
                    "days": days,
                    "tenor": _TENOR_LABELS.get(days, f"{days}D"),
                    "atm_iv": float(atm),
                }
            )
    except Exception:
        iv_term = []
    # Map current IV onto cone windows (nearest days)
    for c in cone:
        if iv_term:
            nearest = min(iv_term, key=lambda x: abs(x["days"] - c["days"]))
            c["current_iv"] = nearest["atm_iv"]
            # trading hint vs quantile bands
            if nearest["atm_iv"] > c["p75"]:
                c["signal"] = "Sell Vega"
            elif nearest["atm_iv"] < c["p25"]:
                c["signal"] = "Buy Vega"
            else:
                c["signal"] = None
        else:
            c["current_iv"] = None
            c["signal"] = None

    return {
        "product": product,
        "asof": date,
        "cone": cone,
        "current_iv_term": iv_term,
        "axis_labels": ["days", "tenor"],
    }


@router.get("/tquote")
def tquote(
    product: str = Query("IO"),
    date: Optional[str] = None,
    expiry: Optional[str] = None,
):
    try:
        from engine.market_catalog import build_tquote

        return build_tquote(product, date, expiry)
    except KeyError as ex:
        raise HTTPException(400, str(ex)) from ex
    except FileNotFoundError as ex:
        raise HTTPException(404, str(ex)) from ex


@router.get("/dollar-gamma/products")
def dollar_gamma_products():
    from engine.dollar_gamma import list_products

    return {"products": list_products()}


@router.get("/dollar-gamma")
def dollar_gamma(
    product: str = Query("IO", description="HO|IO|MO|AU|CU|SC|GC|CL|ES"),
    date: Optional[str] = Query(None, description="YYYY-MM-DD; default latest option_iv date"),
):
    """Strike × expiry dollar gamma. Calls positive, puts negative (GEX)."""
    try:
        from engine.dollar_gamma import build_dollar_gamma
    except Exception as ex:  # pragma: no cover
        raise HTTPException(500, f"dollar gamma engine unavailable: {ex}") from ex
    try:
        return build_dollar_gamma(product, date)
    except KeyError as ex:
        raise HTTPException(400, str(ex)) from ex
    except FileNotFoundError as ex:
        raise HTTPException(503, str(ex)) from ex
