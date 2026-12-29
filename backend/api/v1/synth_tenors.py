"""Synthetic constant-maturity futures + equity spot for spread / 期现 analysis.

Public product ids are Wind futures roots (IH/IF/IM, CU, …), not option roots (HO/IO/MO).
Bloomberg yellow-key generics (e.g. IHc1 Index, CUc1 Comdty) are exposed as `bbg`.
"""
from __future__ import annotations

import gzip
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(tags=["market"])

ROOT = Path(__file__).resolve().parents[3]  # CLSA_EQD
REPO = ROOT.parent
# Keep recent history only — full tape makes cold /synth-tenors >20s on 1 vCPU.
_HISTORY_YEARS = 5
_DISK_CACHE_CANDIDATES = [
    ROOT / "data" / "synth_tenors_cache.json.gz",
    Path("/app/data/synth_tenors_cache.json.gz"),
]

_MONTH = 365.25 / 12.0
_SYNTH_TENORS = {
    "3M": 3 * _MONTH,
    "6M": 6 * _MONTH,
    "9M": 9 * _MONTH,
    "18M": 18 * _MONTH,
}

# product = Wind futures root (API/UI key). db_key = sqlite futures_eod.product.
_UNIVERSE = [
    {
        "product": "IH",
        "db_key": "HO",
        "name": "上证50",
        "asset_class": "equity",
        "spot_code": "000016.SH",
        "wind_root": "IH",
        "bbg": "IHc1 Index",
        "exch": "CFE",
    },
    {
        "product": "IF",
        "db_key": "IO",
        "name": "沪深300",
        "asset_class": "equity",
        "spot_code": "000300.SH",
        "wind_root": "IF",
        "bbg": "IFc1 Index",
        "exch": "CFE",
    },
    {
        "product": "IM",
        "db_key": "MO",
        "name": "中证1000",
        "asset_class": "equity",
        "spot_code": "000852.SH",
        "wind_root": "IM",
        "bbg": "IMc1 Index",
        "exch": "CFE",
    },
    {
        "product": "CU",
        "db_key": "CU",
        "name": "沪铜",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "CU",
        "bbg": "CUc1 Comdty",
        "exch": "SHF",
    },
    {
        "product": "AU",
        "db_key": "AU",
        "name": "黄金",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "AU",
        "bbg": "AUc1 Comdty",
        "exch": "SHF",
    },
    {
        "product": "AG",
        "db_key": "AG",
        "name": "白银",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "AG",
        "bbg": "AGc1 Comdty",
        "exch": "SHF",
    },
    {
        "product": "RU",
        "db_key": "RU",
        "name": "橡胶",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "RU",
        "bbg": "RUc1 Comdty",
        "exch": "SHF",
    },
    {
        "product": "SC",
        "db_key": "SC",
        "name": "原油",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "SC",
        "bbg": "SCc1 Comdty",
        "exch": "INE",
    },
    {
        "product": "M",
        "db_key": "M",
        "name": "豆粕",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "M",
        "bbg": "DMc1 Comdty",
        "exch": "DCE",
    },
    {
        "product": "I",
        "db_key": "I",
        "name": "铁矿",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "I",
        "bbg": "IORc1 Comdty",
        "exch": "DCE",
    },
    {
        "product": "C",
        "db_key": "C",
        "name": "玉米",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "C",
        "bbg": "CSc1 Comdty",
        "exch": "DCE",
    },
    {
        "product": "SR",
        "db_key": "SR",
        "name": "白糖",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "SR",
        "bbg": "SBc1 Comdty",
        "exch": "CZC",
    },
    {
        "product": "CF",
        "db_key": "CF",
        "name": "棉花",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "CF",
        "bbg": "CTc1 Comdty",
        "exch": "CZC",
    },
    {
        "product": "MA",
        "db_key": "MA",
        "name": "甲醇",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "MA",
        "bbg": "MAc1 Comdty",
        "exch": "CZC",
    },
    {
        "product": "TA",
        "db_key": "TA",
        "name": "PTA",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "TA",
        "bbg": "TAc1 Comdty",
        "exch": "CZC",
    },
    {
        "product": "ES",
        "db_key": "ES",
        "name": "标普期货",
        "asset_class": "equity",
        "spot_code": None,
        "wind_root": "ES",
        "bbg": "ESc1 Index",
        "exch": "CME",
    },
    {
        "product": "GC",
        "db_key": "GC",
        "name": "COMEX黄金",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "GC",
        "bbg": "GCc1 Comdty",
        "exch": "CMX",
    },
    {
        "product": "CL",
        "db_key": "CL",
        "name": "NYMEX原油",
        "asset_class": "commodity",
        "spot_code": None,
        "wind_root": "CL",
        "bbg": "CLc1 Comdty",
        "exch": "NYM",
    },
]
_BY_PRODUCT = {u["product"]: u for u in _UNIVERSE}
_EQUITY_DB_KEYS = {u["db_key"] for u in _UNIVERSE if u["asset_class"] == "equity"}
_COMMODITY_DB_KEYS = {u["db_key"] for u in _UNIVERSE if u["asset_class"] == "commodity"}
_DB_TO_PUBLIC = {u["db_key"]: u["product"] for u in _UNIVERSE}
_SPOT_CODE = {u["product"]: u["spot_code"] for u in _UNIVERSE if u.get("spot_code")}

_DB_CANDIDATES = [ROOT / "data" / "cffex_vol.sqlite", Path("/app/data/cffex_vol.sqlite")]
_SPOT_CANDIDATES = [
    ROOT / "data" / "index_spot.parquet",
    Path("/app/data/index_spot.parquet"),
    REPO / "data" / "index_spot.parquet",
]
# Prefer slim futures-only deploy DB (~20MB) over full commodity_vol (~1.4G)
_COMMODITY_DB_CANDIDATES = [
    ROOT / "data" / "commodity_fut.sqlite",
    Path("/app/data/commodity_fut.sqlite"),
    ROOT / "data" / "commodity_vol.sqlite",
    Path("/app/data/commodity_vol.sqlite"),
    REPO / "data" / "commodity_vol.sqlite",
    Path("/tmp/commodity_fut.sqlite"),
    Path("/tmp/commodity_vol.sqlite"),
]

_cache: Dict[str, Any] = {"key": None, "payload": None}
_payload_lock = threading.Lock()


def _spot_path() -> Optional[Path]:
    from data_paths import index_spot

    p = index_spot()
    if p is not None and p.exists():
        return p
    return next((p for p in _SPOT_CANDIDATES if p.exists()), None)


def _equity_db() -> Path:
    try:
        from data_paths import cffex_vol

        return cffex_vol()
    except FileNotFoundError:
        pass
    for p in _DB_CANDIDATES:
        if p.exists():
            return p
    raise HTTPException(503, "cffex_vol.sqlite not found")


def _overseas_db() -> Optional[Path]:
    try:
        from data_paths import resolve

        for name in (
            "overseas_vol.sqlite",
            "commodity_vol_es.sqlite",
            "commodity_vol_gc.sqlite",
            "commodity_vol_cl.sqlite",
        ):
            p = resolve(name)
            if p is not None and p.exists() and p.stat().st_size > 0:
                return p
    except Exception:
        pass
    for p in (
        ROOT / "data" / "overseas_vol.sqlite",
        Path("/app/data/overseas_vol.sqlite"),
    ):
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def _commodity_db() -> Optional[Path]:
    try:
        from data_paths import commodity_db

        p = commodity_db()
        if p is not None and p.exists() and p.stat().st_size > 0:
            return p
    except Exception:
        pass
    for p in _COMMODITY_DB_CANDIDATES:
        if not p.exists() or p.stat().st_size <= 0:
            continue
        try:
            if getattr(p.stat(), "st_blocks", 1) == 0:
                continue
        except Exception:
            pass
        return p
    return None


def _third_friday(ym: str) -> pd.Timestamp:
    y = 2000 + int(ym[:2])
    m = int(ym[2:])
    days = pd.date_range(f"{y}-{m:02d}-01", periods=31, freq="D")
    days = days[days.month == m]
    fridays = days[days.weekday == 4]
    return fridays[2] if len(fridays) >= 3 else days[-1]


def _month_end(ym: str) -> pd.Timestamp:
    y = 2000 + int(ym[:2])
    m = int(ym[2:])
    days = pd.date_range(f"{y}-{m:02d}-01", periods=31, freq="D")
    return days[days.month == m][-1]


def _lerp_price(curve: List[tuple], target: float) -> Optional[Dict[str, Any]]:
    """Linear combo of two listed contracts to a constant-maturity target DTM.

    Curve points are (dtm, price, wind_code) with price = futures close (not settle).
    Response key remains `settle` for API backward compatibility (= interpolated close).
    """
    if len(curve) < 2:
        return None

    def _pair(t0, s0, c0, t1, s1, c1, extrapolated: bool):
        if t1 == t0:
            px, w0 = float(s0), 1.0
        else:
            w0 = (t1 - target) / (t1 - t0)
            px = w0 * float(s0) + (1.0 - w0) * float(s1)
        return {
            "settle": px,  # legacy key; value is close-based
            "leg0_code": c0,
            "leg1_code": c1,
            "leg0_dtm": float(t0),
            "leg1_dtm": float(t1),
            "weight0": float(w0),
            "extrapolated": extrapolated,
        }

    for i in range(len(curve) - 1):
        t0, s0, c0 = curve[i]
        t1, s1, c1 = curve[i + 1]
        if t0 <= target <= t1:
            return _pair(t0, s0, c0, t1, s1, c1, False)
    t0, s0, c0 = curve[0]
    t1, s1, c1 = curve[1]
    if target < t0 and (t0 - target) <= 120:
        return _pair(t0, s0, c0, t1, s1, c1, True)
    t0, s0, c0 = curve[-2]
    t1, s1, c1 = curve[-1]
    if target > t1 and (target - t1) <= 120:
        return _pair(t0, s0, c0, t1, s1, c1, True)
    return None


def _synth_from_futures(fut: pd.DataFrame, db_keys: Set[str], expiry_fn) -> Dict[str, Dict[str, List]]:
    """Return levels keyed by *public* Wind root (via _DB_TO_PUBLIC)."""
    tenor_keys = list(_SYNTH_TENORS.keys())
    public_keys = {_DB_TO_PUBLIC[k] for k in db_keys if k in _DB_TO_PUBLIC}
    levels = {p: {t: [] for t in tenor_keys} for p in public_keys}
    fut = fut[fut["product"].isin(db_keys)].copy()
    if fut.empty:
        return levels
    fut["contract_ym"] = fut["contract_ym"].astype(str)
    fut = fut[fut["contract_ym"].str.match(r"^\d{4}$")]
    if "wind_code" in fut.columns:
        fut = fut[~fut["wind_code"].astype(str).str.contains(r"(?i)(?:c\d+|v\d+|continuous|voi)", regex=True)]
    if fut.empty:
        return levels
    fut["trade_date"] = pd.to_datetime(fut["trade_date"])
    fut["expiry"] = fut["contract_ym"].map(expiry_fn)
    fut["dtm"] = (fut["expiry"] - fut["trade_date"]).dt.days.astype(float)
    fut = fut[fut["dtm"] > 0]
    for db_prod, g in fut.groupby("product"):
        pub = _DB_TO_PUBLIC.get(str(db_prod))
        if not pub:
            continue
        for td, day in g.groupby("trade_date"):
            by_t: Dict[float, tuple] = {}
            for r in day.itertuples():
                by_t[float(r.dtm)] = (float(r.dtm), float(r.close), str(r.wind_code))
            curve = sorted(by_t.values(), key=lambda x: x[0])
            dstr = pd.Timestamp(td).strftime("%Y-%m-%d")
            for tlabel, tdays in _SYNTH_TENORS.items():
                hit = _lerp_price(curve, float(tdays))
                if not hit:
                    continue
                levels[pub][tlabel].append(
                    {
                        "d": dstr,
                        "settle": round(hit["settle"], 4),
                        "legs": [hit["leg0_code"], hit["leg1_code"]],
                        "leg_dtm": [round(hit["leg0_dtm"], 2), round(hit["leg1_dtm"], 2)],
                        "w0": round(hit["weight0"], 4),
                        "extrapolated": bool(hit.get("extrapolated", False)),
                        "kind": "synth",
                    }
                )
    return levels


def _load_spot_levels() -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {p: [] for p in _SPOT_CODE}
    path = _spot_path()
    if path is None:
        return out
    df = pd.read_parquet(path)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    code_to_prod = {v: k for k, v in _SPOT_CODE.items()}
    for code, g in df.groupby("wind_code"):
        prod = code_to_prod.get(str(code))
        if not prod:
            continue
        g = g.sort_values("trade_date")
        out[prod] = [
            {
                "d": pd.Timestamp(r.trade_date).strftime("%Y-%m-%d"),
                "settle": round(float(r.close), 4),
                "legs": [str(code)],
                "leg_dtm": [0.0],
                "w0": 1.0,
                "extrapolated": False,
                "kind": "spot",
            }
            for r in g.itertuples()
        ]
    return out


def _product_meta(u: Dict[str, Any], has_spot: bool) -> Dict[str, Any]:
    return {
        "product": u["product"],
        "db_key": u["db_key"],
        "fut": u["product"],
        "name": u["name"],
        "asset_class": u["asset_class"],
        "spot_code": u.get("spot_code"),
        "wind_root": u["wind_root"],
        "bbg": u["bbg"],
        "exch": u["exch"],
        "has_spot": has_spot,
    }


def _history_cutoff() -> str:
    return (pd.Timestamp.today() - pd.DateOffset(years=_HISTORY_YEARS)).strftime("%Y-%m-%d")


def _read_futures(conn: sqlite3.Connection, cutoff: str) -> pd.DataFrame:
    # Close-only constant-maturity curve (no settle fallback).
    return pd.read_sql(
        "SELECT product, trade_date, wind_code, contract_ym, close "
        "FROM futures_eod "
        "WHERE trade_date >= ? AND close IS NOT NULL AND close > 0",
        conn,
        params=[cutoff],
    )


def build_payload() -> Dict[str, Any]:
    tenor_keys = list(_SYNTH_TENORS.keys())
    levels: Dict[str, Dict[str, List]] = {}
    products_out: List[Dict[str, Any]] = []
    cutoff = _history_cutoff()

    conn = sqlite3.connect(_equity_db())
    eq = _read_futures(conn, cutoff)
    conn.close()
    for p, tens in _synth_from_futures(eq, _EQUITY_DB_KEYS, _third_friday).items():
        levels[p] = tens

    for p, pts in _load_spot_levels().items():
        # trim spot to same window
        levels.setdefault(p, {t: [] for t in tenor_keys})
        levels[p]["SPOT"] = [row for row in pts if row["d"] >= cutoff]

    for u in _UNIVERSE:
        if u["asset_class"] != "equity" or u["product"] not in levels:
            continue
        if u.get("exch") == "CME":
            continue
        products_out.append(_product_meta(u, bool(levels[u["product"]].get("SPOT"))))

    commodity_enabled = False
    commodity_db_path: Optional[str] = None
    cdb = _commodity_db()
    if cdb is not None:
        try:
            conn = sqlite3.connect(f"file:{cdb}?mode=ro", uri=True)
            cm = _read_futures(conn, cutoff)
            conn.close()
            for p, tens in _synth_from_futures(cm, _COMMODITY_DB_KEYS, _month_end).items():
                if not any(tens[t] for t in tenor_keys):
                    continue
                levels[p] = tens
                levels[p]["SPOT"] = []
                meta = _BY_PRODUCT[p]
                products_out.append(_product_meta(meta, False))
                commodity_enabled = True
            if commodity_enabled:
                commodity_db_path = str(cdb)
        except Exception:
            commodity_enabled = False

    odb = _overseas_db()
    if odb is not None:
        try:
            frames = []
            seen = set()
            from data_paths import resolve as _resolve

            for name in (
                "overseas_vol.sqlite",
                "commodity_vol_es.sqlite",
                "commodity_vol_gc.sqlite",
                "commodity_vol_cl.sqlite",
            ):
                p = None
                try:
                    p = _resolve(name)
                except Exception:
                    p = None
                if p is None or not p.exists() or p.stat().st_size <= 0:
                    continue
                conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
                frames.append(_read_futures(conn, cutoff))
                conn.close()
                seen.add(str(p))
            if not frames:
                conn = sqlite3.connect(f"file:{odb}?mode=ro", uri=True)
                frames.append(_read_futures(conn, cutoff))
                conn.close()
            ov = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
            overseas_levels = {}
            overseas_levels.update(_synth_from_futures(ov, {"ES"}, _third_friday))
            overseas_levels.update(_synth_from_futures(ov, {"GC", "CL"}, _month_end))
            for p, tens in overseas_levels.items():
                if not any(tens[t] for t in tenor_keys):
                    continue
                levels[p] = tens
                levels[p]["SPOT"] = []
                meta = _BY_PRODUCT[p]
                products_out.append(_product_meta(meta, False))
                if meta["asset_class"] == "commodity":
                    commodity_enabled = True
        except Exception:
            pass

    return {
        "tenors": tenor_keys,
        "leg_kinds": tenor_keys + ["SPOT"],
        "tenor_days": {k: round(v, 2) for k, v in _SYNTH_TENORS.items()},
        "products": products_out,
        "levels": levels,
        "commodity_enabled": commodity_enabled,
        "commodity_db": commodity_db_path,
        "history_years": _HISTORY_YEARS,
        "history_from": cutoff,
        "code_convention": "product=Wind futures root (IH not HO); bbg=Bloomberg generic; legs=full Wind codes",
        "spot_source": "WIND.AINDEXEODPRICES → data/index_spot.parquet (equity); commodity cash TBD",
        "method": (
            "Futures CLOSE DTM linear combo → 3M/6M/9M/18M (no settle). Equity expiry≈3rd Friday; "
            f"commodity≈month-end. SPOT=equity index close for 期现. Last {_HISTORY_YEARS}y. Extrapolate ≤120d."
        ),
        "price_field": "close",
    }


def _disk_cache_path() -> Optional[Path]:
    for p in _DISK_CACHE_CANDIDATES:
        if p.exists():
            return p
    return None


def _try_load_disk_cache() -> Optional[Dict[str, Any]]:
    path = _disk_cache_path()
    if path is None:
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def write_disk_cache(payload: Dict[str, Any], path: Optional[Path] = None) -> Path:
    out = path or (ROOT / "data" / "synth_tenors_cache.json.gz")
    out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out, "wt", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))
    return out


def get_cached_payload(refresh: bool = False) -> Dict[str, Any]:
    with _payload_lock:
        return _get_cached_payload_locked(refresh)


def _get_cached_payload_locked(refresh: bool) -> Dict[str, Any]:
    db = _equity_db()
    spot = _spot_path()
    cdb = _commodity_db()
    odb = _overseas_db()
    key = (
        db.stat().st_mtime,
        spot.stat().st_mtime if spot else None,
        cdb.stat().st_mtime if cdb else None,
        odb.stat().st_mtime if odb else None,
        _HISTORY_YEARS,
        "ov1",
    )
    if not refresh and _cache["payload"] is not None and _cache["key"] == key:
        return _cache["payload"]

    if not refresh:
        disk = _try_load_disk_cache()
        if disk is not None:
            disk.setdefault(
                "coverage",
                {p: {t: len(v) for t, v in tens.items()} for p, tens in disk.get("levels", {}).items()},
            )
            _cache["key"] = key
            _cache["payload"] = disk
            return disk

    payload = build_payload()
    payload["coverage"] = {
        p: {t: len(v) for t, v in tens.items()} for p, tens in payload["levels"].items()
    }
    _cache["key"] = key
    _cache["payload"] = payload
    try:
        write_disk_cache(payload)
    except Exception:
        pass
    return payload


@router.get("/synth-tenors")
def synth_tenors(
    refresh: bool = Query(False),
    asset_class: str = Query("all", description="all|equity|commodity"),
):
    payload = get_cached_payload(refresh=refresh)

    if asset_class in ("equity", "commodity"):
        keep = {u["product"] for u in payload["products"] if u["asset_class"] == asset_class}
        return {
            **payload,
            "products": [u for u in payload["products"] if u["product"] in keep],
            "levels": {p: payload["levels"][p] for p in keep if p in payload["levels"]},
            "coverage": {p: payload.get("coverage", {}).get(p, {}) for p in keep},
        }
    return payload
