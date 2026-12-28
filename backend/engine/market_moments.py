"""Rolling return moments and histogram payloads for Market Data."""
from __future__ import annotations

import math
from typing import Any, Optional

import numpy as np
import pandas as pd

from engine.market_catalog import CATALOG, capabilities, load_close_series

# Trading-day windows: 1M / 3M / 半年 / 1年 / 2年 / 3年
WINDOWS = (21, 63, 126, 252, 504, 756)
WINDOW_LABELS = {
    21: "1M",
    63: "3M",
    126: "半年",
    252: "1年",
    504: "2年",
    756: "3年",
}
DEFAULT_WINDOW = 63
N_BINS = 24


def _hist(values: np.ndarray, n_bins: int = N_BINS) -> list[dict[str, Any]]:
    vals = values[np.isfinite(values)]
    if vals.size == 0:
        return []
    mn = float(vals.min())
    mx = float(vals.max())
    if mx <= mn:
        mx = mn + 1e-9
    counts, edges = np.histogram(vals, bins=n_bins, range=(mn, mx))
    out = []
    for i, c in enumerate(counts):
        x0 = float(edges[i])
        x1 = float(edges[i + 1])
        out.append({"x0": x0, "x1": x1, "mid": 0.5 * (x0 + x1), "count": int(c)})
    return out


def _stats(values: np.ndarray, current: float) -> dict[str, Any]:
    vals = values[np.isfinite(values)]
    if vals.size == 0:
        return {}
    s = pd.Series(vals)
    pct = float((vals <= current).mean() * 100.0) if math.isfinite(current) else None
    z = None
    sd = float(s.std(ddof=1)) if vals.size > 1 else 0.0
    mu = float(s.mean())
    if sd > 1e-12 and math.isfinite(current):
        z = (current - mu) / sd
    return {
        "n": int(vals.size),
        "mean": mu,
        "std": sd,
        "min": float(s.min()),
        "p10": float(s.quantile(0.10)),
        "p25": float(s.quantile(0.25)),
        "median": float(s.median()),
        "p75": float(s.quantile(0.75)),
        "p90": float(s.quantile(0.90)),
        "max": float(s.max()),
        "skew": float(s.skew()) if vals.size > 2 else None,
        "kurt": float(s.kurt()) if vals.size > 3 else None,
        "current": float(current) if math.isfinite(current) else None,
        "current_pct": pct,
        "current_z": z,
    }


def rolling_moments(close: pd.Series, window: int) -> pd.DataFrame:
    px = close.dropna().astype(float)
    px = px[px > 0]
    rets = np.log(px).diff()
    min_p = max(8, window // 2)
    out = pd.DataFrame(index=rets.index)
    out["m1"] = rets.rolling(window, min_periods=min_p).mean() * 252.0
    out["m2"] = rets.rolling(window, min_periods=min_p).std() * math.sqrt(252.0)
    out["m3"] = rets.rolling(window, min_periods=min_p).skew()
    out["m4"] = rets.rolling(window, min_periods=min_p).kurt()
    return out.dropna(how="any")


def _downsample(df: pd.DataFrame, max_pts: int = 400) -> pd.DataFrame:
    if len(df) <= max_pts:
        return df
    step = max(1, len(df) // max_pts)
    keep = df.iloc[::step]
    if keep.index[-1] != df.index[-1]:
        keep = pd.concat([keep, df.iloc[[-1]]])
    return keep


def moments_payload(
    products: Optional[list[str]] = None,
    window: int = DEFAULT_WINDOW,
) -> dict[str, Any]:
    win = int(window) if int(window) in WINDOWS else DEFAULT_WINDOW
    wanted = products or [p["id"] for p in CATALOG]
    series = []
    skipped = []
    for pid in wanted:
        try:
            if not capabilities(pid).get("moments"):
                skipped.append({"id": pid, "reason": "no price series"})
                continue
            px, src = load_close_series(pid)
            mom = rolling_moments(px, win)
            if mom.empty:
                skipped.append({"id": pid, "reason": "short history"})
                continue
            last = mom.iloc[-1]
            hist = {
                "m1": _hist(mom["m1"].to_numpy(float)),
                "m2": _hist(mom["m2"].to_numpy(float)),
                "m3": _hist(mom["m3"].to_numpy(float)),
                "m4": _hist(mom["m4"].to_numpy(float)),
            }
            stats = {
                k: _stats(mom[k].to_numpy(float), float(last[k]))
                for k in ("m1", "m2", "m3", "m4")
            }
            ts = _downsample(mom)
            series.append(
                {
                    "id": pid,
                    "source": src,
                    "n": int(len(mom)),
                    "asof": pd.Timestamp(mom.index[-1]).strftime("%Y-%m-%d"),
                    "current": {
                        "m1": float(last["m1"]),
                        "m2": float(last["m2"]),
                        "m3": float(last["m3"]),
                        "m4": float(last["m4"]),
                    },
                    "stats": stats,
                    "hist": hist,
                    "path": [
                        {
                            "d": pd.Timestamp(idx).strftime("%Y-%m-%d"),
                            "m1": float(r.m1),
                            "m2": float(r.m2),
                            "m3": float(r.m3),
                            "m4": float(r.m4),
                        }
                        for idx, r in ts.iterrows()
                    ],
                }
            )
        except Exception as ex:
            skipped.append({"id": pid, "reason": str(ex)})
    return {
        "window": win,
        "window_label": WINDOW_LABELS.get(win, str(win)),
        "windows": list(WINDOWS),
        "window_labels": {str(k): v for k, v in WINDOW_LABELS.items()},
        "defs": {
            "m1": "rolling mean of log-return × 252",
            "m2": "rolling stdev of log-return × √252",
            "m3": "rolling skewness of log-return",
            "m4": "rolling excess kurtosis of log-return",
        },
        "series": series,
        "skipped": skipped,
    }
