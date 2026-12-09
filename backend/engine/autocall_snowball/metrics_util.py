"""Shared QIS metrics packing helpers."""
from __future__ import annotations

import math
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from engine.autocall_snowball.presets import ANN


def _pct(x: Optional[float]) -> Optional[float]:
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), 6)


def window_metrics(nav: pd.Series, daily_ret: pd.Series) -> Dict[str, Any]:
    r = daily_ret.dropna()
    n = len(r)
    if n == 0 or len(nav) < 2 or float(nav.iloc[0]) <= 0:
        return {
            "n_days": int(n),
            "ann_return": None,
            "ann_vol": None,
            "sharpe": None,
            "mdd": None,
            "mdd_vol": None,
            "win_rate": None,
            "pct_positive_months": None,
            "calmar": None,
        }
    total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    years = n / ANN
    ann_ret = (1.0 + total) ** (1.0 / years) - 1.0 if years > 0 else float("nan")
    ann_vol = float(r.std(ddof=1) * math.sqrt(ANN)) if n > 1 else float("nan")
    sharpe = float(ann_ret / ann_vol) if ann_vol and ann_vol > 0 else float("nan")
    peak = nav.cummax()
    mdd = float((nav / peak - 1.0).min())
    mdd_vol = float(abs(mdd) / ann_vol) if ann_vol and ann_vol > 0 else float("nan")
    calmar = float(ann_ret / abs(mdd)) if mdd and mdd < 0 else float("nan")
    win_rate = float((r > 0).mean()) if n else float("nan")
    nav_i = nav.copy()
    nav_i.index = pd.to_datetime(nav_i.index)
    try:
        monthly = nav_i.resample("ME").last().dropna()
    except ValueError:
        monthly = nav_i.resample("M").last().dropna()
    mret = monthly.pct_change().dropna()
    pct_pos = float((mret > 0).mean() * 100.0) if len(mret) else float("nan")
    return {
        "n_days": int(n),
        "ann_return": _pct(ann_ret),
        "ann_vol": _pct(ann_vol),
        "sharpe": _pct(sharpe),
        "mdd": _pct(mdd),
        "mdd_vol": _pct(mdd_vol),
        "win_rate": _pct(win_rate),
        "pct_positive_months": _pct(pct_pos),
        "calmar": _pct(calmar),
    }


def slice_from_end(nav: pd.Series, ret: pd.Series, years: Optional[float]) -> Tuple[pd.Series, pd.Series]:
    if years is None:
        base = float(nav.iloc[0])
        return (nav / base if base else nav), ret
    end = pd.Timestamp(nav.index[-1])
    start = end - timedelta(days=int(years * 365.25))
    idx = pd.to_datetime(nav.index)
    ge = [i for i, t in enumerate(idx) if t >= start]
    if not ge:
        return nav.iloc[0:0], ret.iloc[0:0]
    i0 = ge[0]
    base = float(nav.iloc[i0])
    return (nav.iloc[i0:] / base if base else nav.iloc[i0:]), ret.iloc[i0:]


def pack_metrics(nav: pd.Series, ret: pd.Series) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, years in (("1y", 1.0), ("3y", 3.0), ("5y", 5.0), ("max", None)):
        n2, r2 = slice_from_end(nav, ret, years)
        out[key] = window_metrics(n2, r2)
    return out


def yearly_metrics(nav: pd.Series, daily_ret: pd.Series) -> List[Dict[str, Any]]:
    if len(nav) < 2:
        return []
    idx = pd.to_datetime(nav.index)
    out: List[Dict[str, Any]] = []
    for year in sorted({int(y) for y in idx.year}):
        mask = idx.year == year
        nav_y = nav.loc[mask]
        ret_y = daily_ret.loc[mask]
        if len(nav_y) < 2:
            continue
        base = float(nav_y.iloc[0])
        if base <= 0:
            continue
        m = window_metrics(nav_y / base, ret_y)
        m["year"] = int(year)
        m["start"] = str(pd.Timestamp(nav_y.index[0]).date())
        m["end"] = str(pd.Timestamp(nav_y.index[-1]).date())
        # calendar year simple return
        m["year_return"] = _pct(float(nav_y.iloc[-1] / base - 1.0))
        out.append(m)
    return out


def downsample_nav(nav: pd.Series, max_points: int = 1500) -> List[Dict[str, Any]]:
    def _row(d: Any, v: float) -> Dict[str, Any]:
        nv = round(float(v), 6)
        return {"d": str(d), "nav": nv, "sos": nv}

    if len(nav) <= max_points:
        return [_row(d, v) for d, v in nav.items()]
    step = max(1, len(nav) // max_points)
    rows = [_row(d, v) for i, (d, v) in enumerate(nav.items()) if i % step == 0]
    last_d = str(nav.index[-1])
    if not rows or rows[-1]["d"] != last_d:
        rows.append(_row(last_d, nav.iloc[-1]))
    return rows
