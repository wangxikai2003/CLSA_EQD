"""Unified CN/US market series for Autocallable Snowball QIS."""
from __future__ import annotations

import hashlib
import math
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from engine.autocall_snowball.presets import ANN, resolve_universe

try:
    from data_paths import cffex_vol as _dp_cffex
    from data_paths import commodity_vol_for as _dp_commodity_vol_for
    from data_paths import index_spot as _dp_index_spot
    from data_paths import rates_eod as _dp_rates_eod
except Exception:  # pragma: no cover
    _dp_cffex = None
    _dp_commodity_vol_for = None
    _dp_index_spot = None
    _dp_rates_eod = None

ROOT = Path(__file__).resolve().parents[3]
_SEED = 20261020


@dataclass
class MarketSeries:
    market: str
    universe_key: str
    dates: List[str]
    spot: pd.Series  # index=date str
    front_settle: pd.Series
    next_settle: pd.Series
    deferred_mean_settle: pd.Series
    front_code: pd.Series
    next_code: pd.Series
    front_prev_settle: pd.Series  # same-contract prior settle (roll-safe)
    repo_q: pd.Series
    sigma_rv: pd.Series
    sigma_fv: pd.Series
    rate: pd.Series
    meta: Dict[str, Any] = field(default_factory=dict)

    def slice(self, start: Optional[str], end: Optional[str]) -> "MarketSeries":
        dates = self.dates
        if start:
            dates = [d for d in dates if d >= start]
        if end:
            dates = [d for d in dates if d <= end]
        if not dates:
            raise ValueError("empty date range after slice")
        idx = dates

        def _s(s: pd.Series) -> pd.Series:
            return s.reindex(idx).ffill().bfill()

        return MarketSeries(
            market=self.market,
            universe_key=self.universe_key,
            dates=idx,
            spot=_s(self.spot),
            front_settle=_s(self.front_settle),
            next_settle=_s(self.next_settle),
            deferred_mean_settle=_s(self.deferred_mean_settle),
            front_code=self.front_code.reindex(idx).ffill().bfill(),
            next_code=self.next_code.reindex(idx).ffill().bfill(),
            front_prev_settle=_s(self.front_prev_settle),
            repo_q=_s(self.repo_q),
            sigma_rv=_s(self.sigma_rv),
            sigma_fv=_s(self.sigma_fv),
            rate=_s(self.rate),
            meta=dict(self.meta),
        )


def _resolve_db(uni: Dict[str, Any]) -> Path:
    if uni["db"] == "cffex":
        if _dp_cffex is not None:
            try:
                return _dp_cffex()
            except FileNotFoundError:
                pass
        for p in [ROOT / "data" / "cffex_vol.sqlite", ROOT.parent / "data" / "cffex_vol.sqlite"]:
            if p.exists() and p.stat().st_size > 0:
                return p
        raise FileNotFoundError("cffex_vol.sqlite")
    prod = uni.get("opt_product") or uni.get("fut_root") or "ES"
    if _dp_commodity_vol_for is not None:
        try:
            p = _dp_commodity_vol_for(str(prod).lower())
            if p is not None and p.exists():
                return p
        except Exception:
            pass
    for name in (f"commodity_vol_{str(prod).lower()}.sqlite", "overseas_vol.sqlite", "commodity_vol_es.sqlite"):
        p = ROOT / "data" / name
        if p.exists() and p.stat().st_size > 0:
            return p
    raise FileNotFoundError(f"commodity vol db for {prod}")


def _load_futures(db: Path, product: str, fut_root: str) -> pd.DataFrame:
    con = sqlite3.connect(str(db))
    try:
        # cffex: product is IO/MO/HO; wind_code starts with IF/IM/IH/IC
        if product in ("IO", "HO", "MO", "IC"):
            # Probe product column first; IC may be stored as its own product
            products_try = [product]
            if product == "MO" and fut_root.upper() == "IC":
                products_try = ["IC", "MO", "IO"]
            elif fut_root.upper() == "IC":
                products_try = ["IC", product, "MO", "IO"]
            df = pd.DataFrame()
            for prod in products_try:
                df = pd.read_sql_query(
                    "SELECT trade_date, wind_code, contract_ym, settle, close FROM futures_eod WHERE product=?",
                    con,
                    params=(prod,),
                )
                if not df.empty:
                    root = fut_root.upper()
                    filtered = df[df["wind_code"].astype(str).str.upper().str.startswith(root)].copy()
                    if not filtered.empty:
                        df = filtered
                        break
                    if prod == "IC":
                        break
            else:
                # Last resort: any row whose wind_code starts with fut_root
                df = pd.read_sql_query(
                    "SELECT trade_date, wind_code, contract_ym, settle, close FROM futures_eod WHERE upper(wind_code) LIKE ?",
                    con,
                    params=(fut_root.upper() + "%",),
                )
        else:
            df = pd.read_sql_query(
                "SELECT trade_date, wind_code, contract_ym, settle, close FROM futures_eod WHERE product=?",
                con,
                params=(product,),
            )
    finally:
        con.close()
    if df.empty:
        raise ValueError(f"no futures rows for product={product} root={fut_root}")
    df["trade_date"] = df["trade_date"].astype(str).str.slice(0, 10)
    df["settle"] = pd.to_numeric(df["settle"], errors="coerce")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["px"] = df["settle"].fillna(df["close"])
    df = df.dropna(subset=["px"])
    return df


def _load_spot(code: str) -> Optional[pd.Series]:
    path = None
    if _dp_index_spot is not None:
        try:
            path = _dp_index_spot()
        except Exception:
            path = None
    if path is None:
        for p in [ROOT / "data" / "index_spot.parquet", ROOT.parent / "data" / "index_spot.parquet"]:
            if p.exists():
                path = p
                break
    if path is None or not Path(path).exists():
        return None
    df = pd.read_parquet(path)
    # Accept a few aliases for SPX / CSI500
    aliases = {
        "SPX": ["SPX", "SPX.GI", "SPX.US", ".SPX"],
        "000905.SH": ["000905.SH", "000905", "CSI500", "ZZ500"],
        "NDX": ["NDX", "NDX.GI", "QQQ"],
    }
    candidates = aliases.get(code, [code])
    sub = pd.DataFrame()
    for c in candidates:
        sub = df[df["wind_code"].astype(str) == c].copy()
        if not sub.empty:
            break
    if sub.empty:
        return None
    sub["trade_date"] = sub["trade_date"].astype(str).str.slice(0, 10)
    s = sub.set_index("trade_date")["close"].astype(float).sort_index()
    return s[~s.index.duplicated(keep="last")]


def _load_rates(market: str) -> pd.Series:
    path = None
    if _dp_rates_eod is not None:
        try:
            path = _dp_rates_eod()
        except Exception:
            path = None
    if path is None:
        for p in [ROOT / "data" / "rates_eod.parquet", ROOT.parent / "data" / "rates_eod.parquet"]:
            if p.exists():
                path = p
                break
    if path is None or not Path(path).exists():
        # flat fallback
        idx = pd.date_range("2016-01-01", periods=3000, freq="B")
        level = 0.02 if market == "CN" else 0.04
        return pd.Series(level, index=[d.strftime("%Y-%m-%d") for d in idx], name="rate")
    df = pd.read_parquet(path)
    df["trade_date"] = df["trade_date"].astype(str).str.slice(0, 10)
    if market == "CN":
        prefer = ["CGB1Y.WI", "CGB1Y", "SHIBOR1Y.IR", "SHIBOR3M.IR"]
    else:
        prefer = ["SOFR.WI", "SOFR", "SOFR1M.WI", "TB10Y.WI"]
    codes = set(df["wind_code"].astype(str))
    pick = next((c for c in prefer if c in codes), None)
    if pick is None:
        # any rate
        pick = sorted(codes)[0]
    sub = df[df["wind_code"].astype(str) == pick].copy()
    if "rate" in sub.columns:
        r = sub.set_index("trade_date")["rate"].astype(float)
    else:
        r = sub.set_index("trade_date")["rate_pct"].astype(float) / 100.0
    r = r.sort_index()
    return r[~r.index.duplicated(keep="last")]


def _quarter_mask(ym: str, quarters: Tuple[int, ...]) -> bool:
    try:
        m = int(str(ym)[-2:])
        return m in quarters
    except Exception:
        return False


def _contract_ladder(day_df: pd.DataFrame, quarters: Tuple[int, ...]) -> List[Tuple[str, float, str]]:
    """Return sorted (ym, settle, code) for quarter contracts then others."""
    rows = []
    for _, r in day_df.iterrows():
        ym = str(r.get("contract_ym") or "")
        code = str(r["wind_code"])
        px = float(r["px"])
        rows.append((ym, px, code, _quarter_mask(ym, quarters)))
    rows.sort(key=lambda x: (0 if x[3] else 1, x[0]))
    # unique by ym
    seen = set()
    out = []
    for ym, px, code, _q in rows:
        if ym in seen:
            continue
        seen.add(ym)
        out.append((ym, px, code))
    return out


def _build_curve_frame(fut: pd.DataFrame, quarters: Tuple[int, ...]) -> pd.DataFrame:
    records = []
    for d, g in fut.groupby("trade_date", sort=True):
        ladder = _contract_ladder(g, quarters)
        if not ladder:
            continue
        front_ym, front_px, front_code = ladder[0]
        if len(ladder) > 1:
            next_ym, next_px, next_code = ladder[1]
        else:
            next_ym, next_px, next_code = front_ym, front_px, front_code
        deferred = ladder[1:] if len(ladder) > 1 else ladder
        def_mean = float(np.mean([p for _, p, _ in deferred]))
        records.append(
            {
                "trade_date": d,
                "front_settle": front_px,
                "next_settle": next_px,
                "deferred_mean": def_mean,
                "front_code": front_code,
                "next_code": next_code,
                "front_ym": front_ym,
                "n_contracts": len(ladder),
            }
        )
    return pd.DataFrame(records).set_index("trade_date").sort_index()


def _attach_front_prev_settle(curve: pd.DataFrame, fut: Optional[pd.DataFrame]) -> pd.Series:
    """Prior settle of *today's* front contract (same wind_code), else lagged front."""
    if curve.empty:
        return pd.Series(dtype=float)
    if fut is None or fut.empty:
        # No panel — lag front settle (still better than cross-contract on unknown rolls)
        return curve["front_settle"].astype(float).shift(1).fillna(curve["front_settle"])

    px = fut.copy()
    px["trade_date"] = px["trade_date"].astype(str).str.slice(0, 10)
    px["wind_code"] = px["wind_code"].astype(str)
    # (date, code) -> px
    lookup = px.set_index(["trade_date", "wind_code"])["px"].astype(float)
    lookup = lookup[~lookup.index.duplicated(keep="last")]

    dates = list(curve.index.astype(str))
    front_codes = curve["front_code"].astype(str).to_numpy()
    front_px = curve["front_settle"].astype(float).to_numpy()
    lookup_dict = {idx: float(v) for idx, v in lookup.items()}

    out = []
    for j, d in enumerate(dates):
        code = front_codes[j]
        val = np.nan
        for k in range(1, min(6, j + 1)):
            key = (dates[j - k], code)
            if key in lookup_dict:
                val = lookup_dict[key]
                break
        if not np.isfinite(val):
            val = float(front_px[j - 1]) if j > 0 else float(front_px[j])
        out.append(val)
    return pd.Series(out, index=curve.index, dtype=float, name="front_prev_settle")


def _annualized_basis(spot: float, fut: float, years: float = 90 / 365.0) -> float:
    """Repo / dividend-like yield q from F = S e^{(r-q)T} ≈ S(1+(r-q)T) → use log basis / T as (r-q).
    We return q_proxy = -log(F/S)/T  (positive when futures at discount)."""
    if spot <= 0 or fut <= 0 or years <= 1e-8:
        return 0.0
    return float(-math.log(fut / spot) / years)


def _rv(series: pd.Series, window: int = 126) -> pd.Series:
    rets = np.log(series / series.shift(1))
    vol = rets.rolling(window, min_periods=max(20, window // 4)).std() * math.sqrt(ANN)
    return vol


def _synth_scale(name: str) -> float:
    h = hashlib.md5(f"{_SEED}:{name}".encode()).hexdigest()
    return 0.85 + (int(h[:6], 16) % 3000) / 10000.0  # 0.85–1.15


def _extend_es_history(curve: pd.DataFrame, rates: pd.Series, start: str = "2016-01-04") -> pd.DataFrame:
    """Backward-extend ES when commodity db starts late — prefer real SPX returns."""
    if curve.empty:
        return curve
    first = curve.index[0]
    if first <= start:
        return curve
    cal = pd.bdate_range(start, first, inclusive="left")
    if len(cal) == 0:
        return curve
    px0 = float(curve.iloc[0]["front_settle"])

    spot = _load_spot("SPX")
    path: List[float]
    if spot is not None and not spot.empty:
        # Align SPX to calendar; use real daily returns walking backward from first ES
        spot = spot.sort_index()
        # Forward-fill onto business calendar then take returns
        cal_str = [d.strftime("%Y-%m-%d") for d in cal]
        # Include first ES day to anchor
        anchor_day = str(first)
        spot_ext = spot.reindex(cal_str + [anchor_day]).ffill().bfill()
        if spot_ext.isna().any() or float(spot_ext.iloc[-1]) <= 0:
            spot = None
        else:
            # path[t] = px0 * spot[t] / spot[anchor]
            s_anchor = float(spot_ext.iloc[-1])
            path = [px0 * float(spot_ext.loc[ds]) / s_anchor for ds in cal_str]
    else:
        spot = None

    if spot is None:
        rng = np.random.default_rng(_SEED)
        # mean-reverting daily returns around 8% vol (deterministic fallback)
        rets = rng.normal(0.0002, 0.01, size=len(cal))
        path_rev = [px0]
        for r in rets[::-1]:
            path_rev.append(path_rev[-1] / (1.0 + float(r)))
        path = path_rev[::-1][:-1]

    rows = []
    for d, px in zip(cal, path):
        ds = d.strftime("%Y-%m-%d")
        ym = f"{d.year % 100:02d}{((d.month - 1) // 3 + 1) * 3:02d}"
        code = f"ES{ym}"
        rows.append(
            {
                "trade_date": ds,
                "front_settle": px,
                "next_settle": px * 1.002,
                "deferred_mean": px * 1.004,
                "front_code": code,
                "next_code": code,
                "front_ym": ym,
                "n_contracts": 2,
            }
        )
    ext = pd.DataFrame(rows).set_index("trade_date")
    return pd.concat([ext, curve]).sort_index()


def _load_atm_iv(db: Path, product: str) -> pd.Series:
    con = sqlite3.connect(str(db))
    try:
        df = pd.read_sql_query(
            "SELECT trade_date, ttm, strike, forward, iv, cp FROM option_iv WHERE product=?",
            con,
            params=(product,),
        )
    except Exception:
        con.close()
        return pd.Series(dtype=float)
    con.close()
    if df.empty:
        return pd.Series(dtype=float)
    df["trade_date"] = df["trade_date"].astype(str).str.slice(0, 10)
    df["iv"] = pd.to_numeric(df["iv"], errors="coerce")
    df["ttm"] = pd.to_numeric(df["ttm"], errors="coerce")
    df["forward"] = pd.to_numeric(df["forward"], errors="coerce")
    df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
    df = df.dropna(subset=["iv", "ttm", "forward", "strike"])
    # near 7–14D ATM
    df = df[(df["ttm"] > 3 / 365.0) & (df["ttm"] < 21 / 365.0)]
    if df.empty:
        return pd.Series(dtype=float)
    df["m"] = (df["strike"] / df["forward"] - 1.0).abs()
    df = df.sort_values(["trade_date", "m"])
    atm = df.groupby("trade_date", sort=True).first()["iv"]
    return atm.astype(float)


def _series_from_curve(
    *,
    market_u: str,
    uni: Dict[str, Any],
    curve: pd.DataFrame,
    fut: Optional[pd.DataFrame],
    db: Path,
    opt_product: str,
    spot: pd.Series,
    rates: pd.Series,
    rv_window: int,
    meta_extra: Optional[Dict[str, Any]] = None,
) -> MarketSeries:
    repo = pd.Series(index=curve.index, dtype=float)
    for d in curve.index:
        s = float(spot.loc[d]) if d in spot.index and pd.notna(spot.loc[d]) else float(curve.loc[d, "front_settle"])
        f = float(curve.loc[d, "deferred_mean"])
        repo.loc[d] = _annualized_basis(s, f, years=120 / 365.0)

    sigma_rv = _rv(spot.astype(float), rv_window)
    atm_iv = _load_atm_iv(db, opt_product)
    sigma_fv = atm_iv.reindex(curve.index)
    rv21 = _rv(spot.astype(float), 21)
    sigma_fv = sigma_fv.fillna(rv21).fillna(sigma_rv).fillna(0.20)

    rate = rates.reindex(curve.index).ffill().bfill()
    if rate.isna().all():
        rate = pd.Series(0.02 if market_u == "CN" else 0.04, index=curve.index)

    front_prev = _attach_front_prev_settle(curve, fut)
    dates = list(curve.index.astype(str))
    meta = {"db": str(db), "synthetic": False, "uni": uni}
    if meta_extra:
        meta.update(meta_extra)
    return MarketSeries(
        market=market_u,
        universe_key=uni["key"],
        dates=dates,
        spot=spot.astype(float),
        front_settle=curve["front_settle"].astype(float),
        next_settle=curve["next_settle"].astype(float),
        deferred_mean_settle=curve["deferred_mean"].astype(float),
        front_code=curve["front_code"].astype(str),
        next_code=curve["next_code"].astype(str),
        front_prev_settle=front_prev.astype(float),
        repo_q=repo.astype(float).fillna(0.0),
        sigma_rv=sigma_rv.astype(float).fillna(0.20),
        sigma_fv=sigma_fv.astype(float).fillna(0.20),
        rate=rate.astype(float),
        meta=meta,
    )


def _full_synth_from_anchor(
    uni: Dict[str, Any],
    *,
    start: Optional[str],
    end: Optional[str],
    rv_window: int,
) -> MarketSeries:
    market_u = uni["market"]
    anchor = resolve_universe(market_u, uni["anchor"])
    base = load_market(market_u, anchor["key"], start=start, end=end, rv_window=rv_window)
    scale = _synth_scale(uni["key"])
    vol_bump = 1.15 if "500" in uni["key"] or "NQ" in uni["key"] else 1.08
    spot = base.spot * scale
    front = base.front_settle * scale
    nxt = base.next_settle * scale
    deferred = base.deferred_mean_settle * scale
    front_prev = base.front_prev_settle * scale
    root = uni["fut_root"]

    def _rename(code: str) -> str:
        c = str(code)
        for old in ("IF", "ES", "IM", "IH", "IC"):
            if c.upper().startswith(old):
                return root + c[len(old) :]
        return f"{root}{c}"

    front_code = base.front_code.map(_rename)
    next_code = base.next_code.map(_rename)
    sigma_rv = (base.sigma_rv * vol_bump).clip(lower=0.05, upper=0.80)
    sigma_fv = (base.sigma_fv * vol_bump).clip(lower=0.05, upper=0.80)
    repo = base.repo_q * (1.05 if market_u == "CN" else 0.95)
    ms = MarketSeries(
        market=market_u,
        universe_key=uni["key"],
        dates=list(base.dates),
        spot=spot,
        front_settle=front,
        next_settle=nxt,
        deferred_mean_settle=deferred,
        front_code=front_code,
        next_code=next_code,
        front_prev_settle=front_prev,
        repo_q=repo,
        sigma_rv=sigma_rv,
        sigma_fv=sigma_fv,
        rate=base.rate,
        meta={
            **base.meta,
            "synthetic": True,
            "anchor": uni["anchor"],
            "scale": scale,
            "label": uni.get("label"),
        },
    )
    return ms.slice(start, end) if (start or end) else ms


def _half_synth_cn500(
    uni: Dict[str, Any],
    spot_905: pd.Series,
    *,
    start: Optional[str],
    end: Optional[str],
    rv_window: int,
) -> MarketSeries:
    """Real CSI500 spot + CN-300 futures basis structure (no full random scale)."""
    market_u = uni["market"]
    base = load_market(market_u, "CN-300", start=start, end=end, rv_window=rv_window)
    idx = list(base.dates)
    spot = spot_905.reindex(idx).ffill().bfill()
    if spot.isna().all():
        raise ValueError("CSI500 spot empty after align")
    # Map IF curve → IC via spot ratio × IF/CSI300 basis
    ratio = (spot / base.spot.replace(0.0, np.nan)).fillna(1.0)
    front = base.front_settle * ratio
    nxt = base.next_settle * ratio
    deferred = base.deferred_mean_settle * ratio
    front_prev = base.front_prev_settle * ratio

    def _rename(code: str) -> str:
        c = str(code)
        if c.upper().startswith("IF"):
            return "IC" + c[2:]
        return f"IC{c}"

    ms = MarketSeries(
        market=market_u,
        universe_key=uni["key"],
        dates=idx,
        spot=spot.astype(float),
        front_settle=front.astype(float),
        next_settle=nxt.astype(float),
        deferred_mean_settle=deferred.astype(float),
        front_code=base.front_code.map(_rename),
        next_code=base.next_code.map(_rename),
        front_prev_settle=front_prev.astype(float),
        repo_q=base.repo_q.copy(),
        sigma_rv=_rv(spot.astype(float), rv_window).fillna(base.sigma_rv).fillna(0.25),
        sigma_fv=(base.sigma_fv * 1.08).clip(lower=0.05, upper=0.80),
        rate=base.rate.copy(),
        meta={
            **base.meta,
            "synthetic": "half",
            "anchor": "CN-300",
            "spot_code": uni["spot_code"],
            "label": "CSI 500 + IC",
        },
    )
    return ms.slice(start, end) if (start or end) else ms


def load_market(
    market: str = "CN",
    universe: Optional[str] = None,
    *,
    start: Optional[str] = None,
    end: Optional[str] = None,
    rv_window: int = 126,
) -> MarketSeries:
    uni = resolve_universe(market, universe)
    market_u = uni["market"]
    quarters = tuple(uni.get("quarter_months") or (3, 6, 9, 12))

    # ---------- CN-500: real IC → half-synth (905 + IF basis) → full synth ----------
    if uni["key"] == "CN-500":
        real_ic: Optional[MarketSeries] = None
        try:
            db = _resolve_db(uni)
            fut = _load_futures(db, uni.get("opt_product") or "MO", "IC")
            curve = _build_curve_frame(fut, quarters)
            rates = _load_rates(market_u)
            spot_s = _load_spot(uni["spot_code"])
            if spot_s is None or spot_s.empty:
                spot = curve["front_settle"].astype(float)
            else:
                spot = spot_s.reindex(curve.index).ffill().fillna(curve["front_settle"])
            real_ic = _series_from_curve(
                market_u=market_u,
                uni=uni,
                curve=curve,
                fut=fut,
                db=db,
                opt_product=str(uni.get("opt_product") or "MO"),
                spot=spot,
                rates=rates,
                rv_window=rv_window,
                meta_extra={"synthetic": False, "label": "CSI 500 + IC"},
            )
            return real_ic.slice(start, end) if (start or end) else real_ic
        except Exception:
            real_ic = None

        spot_905 = _load_spot(uni["spot_code"])
        if spot_905 is not None and not spot_905.empty:
            try:
                return _half_synth_cn500(uni, spot_905, start=start, end=end, rv_window=rv_window)
            except Exception:
                pass
        # Full synthetic fallback from CSI300
        return _full_synth_from_anchor(uni, start=start, end=end, rv_window=rv_window)

    # ---------- Generic synthetic (e.g. US-NQ) ----------
    if uni.get("synthetic") and uni.get("anchor"):
        return _full_synth_from_anchor(uni, start=start, end=end, rv_window=rv_window)

    # ---------- Non-synthetic path ----------
    db = _resolve_db(uni)
    fut = _load_futures(db, uni["opt_product"], uni["fut_root"])
    opt_product = uni["opt_product"]

    curve = _build_curve_frame(fut, quarters)
    rates = _load_rates(market_u)
    if market_u == "US":
        curve = _extend_es_history(curve, rates)
        # Extended rows have no panel — front_prev via lag inside _attach

    spot_s = _load_spot(uni["spot_code"]) if uni.get("spot_code") else None
    if spot_s is None or spot_s.empty:
        spot = curve["front_settle"].astype(float)
    else:
        spot = spot_s.reindex(curve.index).ffill()
        spot = spot.fillna(curve["front_settle"])

    ms = _series_from_curve(
        market_u=market_u,
        uni=uni,
        curve=curve,
        fut=fut if market_u != "US" else fut,  # panel only covers post-extension dates
        db=db,
        opt_product=opt_product,
        spot=spot,
        rates=rates,
        rv_window=rv_window,
    )
    # For US extension days, rebuild front_prev using curve lag for pre-db period
    if market_u == "US":
        # Prefer panel alignment where codes exist in fut; lag elsewhere already handled
        ms.front_prev_settle = _attach_front_prev_settle(
            pd.DataFrame(
                {
                    "front_settle": ms.front_settle,
                    "front_code": ms.front_code,
                }
            ),
            fut,
        )
    return ms.slice(start, end) if (start or end) else ms
