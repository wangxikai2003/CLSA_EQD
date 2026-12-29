"""Model-free moment kernels and research reference series."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np
import pandas as pd


def kernel(order: int, x) -> np.ndarray:
    """Density term of the replication kernel without the 1/K² factor."""
    x = np.asarray(x, dtype=float)
    if order == 3:
        return 3.0 * (2.0 * x - x * x)
    if order == 4:
        return 4.0 * (3.0 * x * x - x * x * x)
    raise ValueError(f"unsupported order {order}")


def moment_weight(order: int, K, F, dK) -> np.ndarray:
    """Discrete long-moment holdings in option units: w(K)·ΔK."""
    K = np.asarray(K, dtype=float)
    x = np.log(K / F)
    return kernel(order, x) / (K * K) * np.asarray(dK, dtype=float)


def delta_k(K: np.ndarray) -> np.ndarray:
    """Midpoint widths on a sorted strike grid; edges use the adjacent gap."""
    K = np.asarray(K, dtype=float)
    if K.size == 0:
        return np.zeros(0)
    if K.size == 1:
        return np.array([0.0])
    gaps = np.diff(K)
    out = np.empty_like(K)
    out[0], out[-1] = gaps[0], gaps[-1]
    out[1:-1] = 0.5 * (gaps[:-1] + gaps[1:])
    return out


def normaliser(order: int, total_var: float) -> float:
    v = max(float(total_var), 1e-8)
    return v ** 1.5 if order == 3 else v * v


def fit_smile(K: np.ndarray, iv: np.ndarray, F: float, days: float) -> Tuple[float, float]:
    """ATM IV by interpolation and a linear skew slope in log-moneyness."""
    if K.size < 2:
        return (float(iv[0]) if K.size else np.nan), np.nan
    x = np.log(K / F)
    atm = float(np.interp(0.0, x, iv))
    width = max(2.0 * atm * math.sqrt(max(days, 1.0) / 252.0), 0.02)
    m = np.abs(x) <= width
    if m.sum() < 3:
        m = np.argsort(np.abs(x))[: min(3, x.size)]
    xs, ys = x[m], iv[m]
    xc = xs - xs.mean()
    den = float((xc * xc).sum())
    slope = float((xc * (ys - ys.mean())).sum() / den) if den > 1e-12 else np.nan
    return atm, slope


DEFAULT_STRIP = (0.01, 0.4)


def clean_rows(mkt, ch, min_delta: float, min_price: float) -> np.ndarray:
    """Screen the OTM grid for tick-quantised tails and non-monotone quotes.

    Liquidity is deliberately ignored here.
    """
    rows = ch.otm_rows
    if rows.size == 0:
        return rows
    keep = (np.abs(mkt.delta[rows]) >= min_delta) & (mkt.px[rows] >= min_price)
    rows = rows[keep]
    if rows.size < 3:
        return rows
    C, px = mkt.is_call[rows], mkt.px[rows]
    ok = np.ones(rows.size, dtype=bool)
    put_idx = np.flatnonzero(~C)[::-1]
    call_idx = np.flatnonzero(C)
    for seq in (put_idx, call_idx):
        prev = np.inf
        for i in seq.tolist():
            if px[i] > prev * 1.1 + 0.2:
                ok[i] = False
                continue
            prev = min(prev, px[i])
    return rows[ok]


def strip(mkt, ch, screen: Tuple[float, float] = DEFAULT_STRIP) -> Dict[str, Any]:
    """Moment strip of one expiry, cached on the chain."""
    key = ("strip", screen)
    hit = ch.cache.get(key)
    if hit is not None:
        return hit
    rows = clean_rows(mkt, ch, screen[0], screen[1])
    K = mkt.K[rows]
    dK = delta_k(K)
    F, r = ch.forward, ch.r
    grow = math.exp(r * ch.days / 365.0)
    fwd_px = mkt.px[rows] * grow
    total_var = float(np.sum(2.0 * dK / (K * K) * fwd_px)) if rows.size else 0.0
    out: Dict[str, Any] = {
        "rows": rows, "K": K, "dK": dK, "F": F, "days": ch.days, "r": r,
        "grow": grow, "total_var": total_var, "x": np.log(K / F) if rows.size else np.zeros(0),
    }
    mult = mkt.row_mult[rows]
    for order, name in ((3, "skew"), (4, "kurt")):
        w = moment_weight(order, K, F, dK) if rows.size else np.zeros(0)
        norm = normaliser(order, total_var)
        out[name] = float(np.sum(w * fwd_px) / norm) if rows.size >= 3 and total_var > 0 else np.nan
        # Lots that pay CNY 1 per unit of the standardised moment.
        out[f"q{order}"] = w * grow / (norm * mult) if rows.size else np.zeros(0)
    if rows.size and np.isfinite(ch.atm_iv):
        sd = ch.atm_iv * math.sqrt(max(ch.days, 1.0) / 252.0)
        out["coverage_lo"] = float(out["x"][0] / sd)
        out["coverage_hi"] = float(out["x"][-1] / sd)
    else:
        out["coverage_lo"] = out["coverage_hi"] = np.nan
    out["dropped"] = int(ch.otm_rows.size - rows.size)
    ch.cache[key] = out
    return out


def iv_at_delta(mkt, ch, target: float, call: bool) -> float:
    rows = ch.otm_rows[mkt.is_call[ch.otm_rows] == call]
    if rows.size < 2:
        return np.nan
    dl = np.abs(mkt.delta[rows])
    o = np.argsort(dl)
    dl, iv = dl[o], mkt.iv[rows][o]
    if target < dl[0] - 0.05 or target > dl[-1] + 0.05:
        return np.nan
    return float(np.interp(target, dl, iv))


def chain_features(mkt, ch, screen: Tuple[float, float] = DEFAULT_STRIP) -> Dict[str, float]:
    key = ("features", screen)
    hit = ch.cache.get(key)
    if hit is not None:
        return hit
    s = strip(mkt, ch, screen)
    p25, c25 = iv_at_delta(mkt, ch, 0.25, False), iv_at_delta(mkt, ch, 0.25, True)
    hit = {
        "atm_iv": ch.atm_iv,
        "put25_minus_atm": p25 - ch.atm_iv,
        "call25_minus_atm": c25 - ch.atm_iv,
        "risk_reversal": c25 - p25,
        "implied_skew": s["skew"],
        "implied_kurt": s["kurt"],
        "total_var": s["total_var"],
        "smile_slope": ch.slope,
        "coverage_lo": s["coverage_lo"],
        "coverage_hi": s["coverage_hi"],
        "n_strikes": float(len(s["rows"])),
    }
    ch.cache[key] = hit
    return hit


def reference_series(mkt, min_dte: int = 5, screen: Tuple[float, float] = DEFAULT_STRIP) -> pd.DataFrame:
    """Daily reference moments over the full data calendar, strictly causal."""
    cache = getattr(mkt, "_ref_cache", None)
    if cache is None:
        cache = mkt._ref_cache = {}
    key = (min_dte, screen)
    if key in cache:
        return cache[key]
    cal = mkt.calendar
    recs: List[Dict[str, float]] = []
    for i, d in enumerate(mkt.dates):
        chains = mkt.chains[i]
        exp = cal.select_expiry(list(chains), d, min_dte)
        if exp is None:
            recs.append({})
            continue
        f = dict(chain_features(mkt, chains[exp], screen))
        dte = max(cal.dte(d, exp), 1)
        f["ivar_daily"] = f["total_var"] / dte if f["total_var"] > 0 else np.nan
        f["ref_dte"] = dte
        recs.append(f)
    df = pd.DataFrame.from_records(recs, index=mkt.dates)
    for col in ("ivar_daily", "atm_iv", "implied_skew", "implied_kurt", "risk_reversal",
                "put25_minus_atm", "call25_minus_atm"):
        if col not in df:
            df[col] = np.nan

    hist = mkt.spot_history
    lr_hist = np.log(hist).diff()
    df["log_ret"] = lr_hist.reindex(df.index).values
    prev = df["ivar_daily"].ffill().shift(1)
    df["m3"] = df["log_ret"] ** 3 / prev ** 1.5
    df["m4"] = df["log_ret"] ** 4 / prev ** 2
    df["m3_20d"] = df["m3"].rolling(20, min_periods=5).mean()
    df["m4_20d"] = df["m4"].rolling(20, min_periods=5).mean()
    # Theoretical swap payoffs per unit, reference only.
    lag_s = df["implied_skew"].ffill().shift(1)
    lag_k = df["implied_kurt"].ffill().shift(1)
    df["skew_swap"] = df["m3"] - lag_s
    df["kurt_swap"] = df["m4"] - lag_k
    df["stat_skew_60d"] = lr_hist.rolling(60, min_periods=20).skew().reindex(df.index).values
    df["stat_kurt_60d"] = (lr_hist.rolling(60, min_periods=20).kurt() + 3.0).reindex(df.index).values
    df["rv20"] = (lr_hist.rolling(20, min_periods=10).std() * math.sqrt(252)).reindex(df.index).values
    cache[key] = df
    return df


def annual_vol_from_daily(ivar_daily: Sequence[float]) -> np.ndarray:
    return np.sqrt(np.asarray(ivar_daily, dtype=float) * 252.0)


__all__ = [
    "kernel", "moment_weight", "delta_k", "normaliser", "fit_smile", "strip",
    "chain_features", "reference_series",
]
