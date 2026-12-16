"""Shared NAV performance windows (same formulas as Vol RV / QIS packing)."""
from __future__ import annotations

import math
from datetime import timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd


def _pct(x: Optional[float]) -> Optional[float]:
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), 6)


def window_metrics(nav: pd.Series, daily_ret: pd.Series) -> Dict[str, Any]:
    r = daily_ret.dropna()
    n = len(r)
    if n == 0 or float(nav.iloc[0]) <= 0:
        return {
            "n_days": 0,
            "ann_return": None,
            "ann_vol": None,
            "sharpe": None,
            "mdd": None,
            "mdd_vol": None,
            "pct_positive_months": None,
            "best_month": None,
            "worst_month": None,
        }
    total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    years = n / 252.0
    base = 1.0 + total
    if years > 0 and base > 0 and math.isfinite(base):
        ann_ret = float(base ** (1.0 / years) - 1.0)
    else:
        ann_ret = float("nan")
    ann_vol = float(r.std(ddof=1) * math.sqrt(252)) if n > 1 else float("nan")
    if math.isfinite(ann_ret) and math.isfinite(ann_vol) and ann_vol > 0:
        sharpe = float(ann_ret / ann_vol)
    else:
        sharpe = float("nan")
    peak = nav.cummax()
    mdd = float((nav / peak - 1.0).min())
    mdd_vol = (
        float(abs(mdd) / ann_vol)
        if math.isfinite(ann_vol) and ann_vol > 0 and math.isfinite(mdd)
        else float("nan")
    )
    nav_i = nav.copy()
    nav_i.index = pd.to_datetime(nav_i.index)
    try:
        monthly = nav_i.resample("ME").last().dropna()
    except ValueError:
        monthly = nav_i.resample("M").last().dropna()
    mret = monthly.pct_change().dropna()
    pct_pos = float((mret > 0).mean() * 100.0) if len(mret) else float("nan")
    best = float(mret.max()) if len(mret) else float("nan")
    worst = float(mret.min()) if len(mret) else float("nan")
    return {
        "n_days": int(n),
        "ann_return": _pct(ann_ret),
        "ann_vol": _pct(ann_vol),
        "sharpe": _pct(sharpe),
        "mdd": _pct(mdd),
        "mdd_vol": _pct(mdd_vol),
        "pct_positive_months": _pct(pct_pos),
        "best_month": _pct(best),
        "worst_month": _pct(worst),
    }


def slice_from_end(
    nav: pd.Series, ret: pd.Series, years: Optional[float]
) -> Tuple[pd.Series, pd.Series]:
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
        out.append(m)
    return out


def pack_nav_metrics(
    dates: Sequence[str],
    nav: Sequence[float],
    *,
    align_start: Optional[str] = None,
    align_end: Optional[str] = None,
) -> Dict[str, Any]:
    """Build 1y/3y/5y/max + yearly metrics from a unit-NAV series."""
    if not dates or not nav or len(dates) != len(nav):
        empty = {
            "n_days": 0,
            "ann_return": None,
            "ann_vol": None,
            "sharpe": None,
            "mdd": None,
            "mdd_vol": None,
            "pct_positive_months": None,
            "best_month": None,
            "worst_month": None,
            "start": None,
            "end": None,
        }
        return {
            "metrics": {k: dict(empty) for k in ("1y", "3y", "5y", "max")},
            "yearly_metrics": [],
        }
    s = pd.Series(
        [float(x) for x in nav],
        index=[str(d)[:10] for d in dates],
        dtype=float,
    )
    s = s[s.map(lambda x: math.isfinite(x) and x > 0)]
    if align_start:
        s = s[s.index >= str(align_start)[:10]]
    if align_end:
        s = s[s.index <= str(align_end)[:10]]
    if len(s) < 2:
        empty = {
            "n_days": 0,
            "ann_return": None,
            "ann_vol": None,
            "sharpe": None,
            "mdd": None,
            "mdd_vol": None,
            "pct_positive_months": None,
            "best_month": None,
            "worst_month": None,
            "start": None,
            "end": None,
        }
        return {
            "metrics": {k: dict(empty) for k in ("1y", "3y", "5y", "max")},
            "yearly_metrics": [],
        }
    # Rebase to 1 at first kept day (aligned window or full history).
    s = s / float(s.iloc[0])
    ret = s.pct_change()
    metrics: Dict[str, Any] = {}
    for name, yrs in (("1y", 1.0), ("3y", 3.0), ("5y", 5.0), ("max", None)):
        nav_w, ret_w = slice_from_end(s, ret, yrs)
        m = window_metrics(nav_w, ret_w)
        m["start"] = str(nav_w.index[0]) if len(nav_w) else None
        m["end"] = str(nav_w.index[-1]) if len(nav_w) else None
        metrics[name] = m
    return {
        "metrics": metrics,
        "yearly_metrics": yearly_metrics(s, ret),
        "align_start": str(align_start)[:10] if align_start else None,
        "align_end": str(align_end)[:10] if align_end else None,
        "series_start": str(s.index[0]),
        "series_end": str(s.index[-1]),
        "n_days": int(len(s)),
    }
