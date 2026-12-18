"""Moderate-depth discrete strike selection for CN options."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd


@dataclass
class FilteredStrip:
    forward: float
    ttm: float
    r: float
    k0: float
    atm_iv: float
    strikes: np.ndarray  # unique sorted K
    delta_k: np.ndarray
    quotes: np.ndarray  # OTM mid Q(K) aligned with strikes
    cps: List[str]  # 'P' below F, 'C' above, 'A' at k0 (avg)
    wind_codes: List[str]
    ivs: np.ndarray
    min_moneyness: float
    max_moneyness: float
    expiry: str = ""


def implied_forward_pcp(slice_: pd.DataFrame, ttm: float, r: float) -> Optional[Tuple[float, float]]:
    """Put-call parity forward: K* = argmin|C-P|, F = K* + e^{rT}(C-P)."""
    if slice_ is None or slice_.empty:
        return None
    calls = slice_[slice_["cp"].astype(str).str.upper().str[:1] == "C"]
    puts = slice_[slice_["cp"].astype(str).str.upper().str[:1] == "P"]
    call_by_k = {float(k): g for k, g in calls.groupby("strike")}
    put_by_k = {float(k): g for k, g in puts.groupby("strike")}
    common = sorted(set(call_by_k) & set(put_by_k))
    if not common:
        return None
    best_k = None
    best_diff = float("inf")
    best_c = best_p = 0.0
    for k in common:
        c = float(call_by_k[k]["mid_price"].iloc[0])
        p = float(put_by_k[k]["mid_price"].iloc[0])
        diff = abs(c - p)
        if diff < best_diff:
            best_diff = diff
            best_k = float(k)
            best_c, best_p = c, p
    if best_k is None:
        return None
    dfwd = math.exp(float(r) * max(float(ttm), 1e-8))
    f = best_k + dfwd * (best_c - best_p)
    if not math.isfinite(f) or f <= 0:
        return None
    return f, best_k


def _mid_at(slice_: pd.DataFrame, k: float, cp: str) -> Optional[Tuple[float, float, str]]:
    """Return (mid, iv, wind_code) for strike/cp."""
    side = cp.upper()[:1]
    rows = slice_[
        (np.isclose(slice_["strike"].astype(float), float(k), rtol=0, atol=1e-6))
        & (slice_["cp"].astype(str).str.upper().str[:1] == side)
    ]
    if rows.empty:
        return None
    r0 = rows.iloc[0]
    mid = float(r0["mid_price"])
    if not math.isfinite(mid) or mid <= 0:
        return None
    iv = float(r0["iv"]) if pd.notna(r0.get("iv")) else float("nan")
    code = str(r0.get("wind_code") or f"{side}_{k}")
    return mid, iv, code


def _atm_iv(slice_: pd.DataFrame, forward: float) -> float:
    strikes = sorted({float(k) for k in slice_["strike"].astype(float).unique()})
    if not strikes:
        return 0.2
    k0 = min(strikes, key=lambda k: abs(k - forward))
    ivs: List[float] = []
    for cp in ("C", "P"):
        hit = _mid_at(slice_, k0, cp)
        if hit and math.isfinite(hit[1]) and hit[1] > 0:
            ivs.append(hit[1])
    if ivs:
        return float(np.mean(ivs))
    near = slice_.copy()
    near["dm"] = (near["strike"].astype(float) - forward).abs()
    near = near.sort_values("dm")
    for _, row in near.iterrows():
        iv = float(row["iv"]) if pd.notna(row.get("iv")) else float("nan")
        if math.isfinite(iv) and iv > 0:
            return iv
    return 0.2


def _delta_k(strikes: Sequence[float]) -> np.ndarray:
    ks = np.asarray(list(strikes), dtype=float)
    n = len(ks)
    out = np.zeros(n, dtype=float)
    if n == 1:
        out[0] = abs(ks[0]) * 0.01 if ks[0] else 1.0
        return out
    out[0] = ks[1] - ks[0]
    out[-1] = ks[-1] - ks[-2]
    for i in range(1, n - 1):
        out[i] = 0.5 * (ks[i + 1] - ks[i - 1])
    out = np.abs(out)
    pos = out[out > 0]
    fill = float(np.nanmedian(pos)) if len(pos) else 1.0
    out[out <= 0] = fill
    return out


def filter_moderate_depth(
    slice_: pd.DataFrame,
    *,
    min_moneyness: float = 0.85,
    max_moneyness: float = 1.15,
    depth_mode: str = "moneyness",
    sigma_k: float = 2.5,
    min_mid_tick: float = 0.2,
    forward_fallback: Optional[float] = None,
) -> Optional[FilteredStrip]:
    """Two-step moderate OTM depth filter. No ultra-deep tails."""
    if slice_ is None or slice_.empty:
        return None
    df = slice_.copy()
    df["cp"] = df["cp"].astype(str).str.upper().str[:1]
    df["strike"] = df["strike"].astype(float)
    df["mid_price"] = df["mid_price"].astype(float)
    df = df[(df["mid_price"] > 0) & (df["mid_price"] >= float(min_mid_tick))]
    if df.empty:
        return None

    ttm = float(df["ttm"].median()) if "ttm" in df.columns else 30.0 / 365.0
    ttm = max(ttm, 1e-6)
    r = float(df["r"].median()) if "r" in df.columns and df["r"].notna().any() else 0.02

    pcp = implied_forward_pcp(df, ttm, r)
    if pcp is not None:
        forward, _kstar = pcp
    elif forward_fallback is not None and forward_fallback > 0:
        forward = float(forward_fallback)
    elif "forward" in df.columns and df["forward"].notna().any():
        forward = float(df["forward"].median())
    else:
        return None
    if not math.isfinite(forward) or forward <= 0:
        return None

    atm_iv = _atm_iv(df, forward)
    mode = str(depth_mode or "moneyness").lower()
    if mode.startswith("sigma"):
        band = math.exp(float(sigma_k) * max(atm_iv, 1e-4) * math.sqrt(ttm))
        lo = forward / band
        hi = forward * band
    else:
        lo = forward * float(min_moneyness)
        hi = forward * float(max_moneyness)

    all_k = sorted(
        {float(k) for k in df["strike"].unique() if lo - 1e-9 <= float(k) <= hi + 1e-9}
    )
    if len(all_k) < 3:
        return None

    k0 = min(all_k, key=lambda k: abs(k - forward))
    strikes: List[float] = []
    quotes: List[float] = []
    cps: List[str] = []
    codes: List[str] = []
    ivs: List[float] = []

    for k in all_k:
        if k < forward - 1e-9:
            hit = _mid_at(df, k, "P")
            if hit is None:
                continue
            mid, iv, code = hit
            strikes.append(k)
            quotes.append(mid)
            cps.append("P")
            codes.append(code)
            ivs.append(iv)
        elif k > forward + 1e-9:
            hit = _mid_at(df, k, "C")
            if hit is None:
                continue
            mid, iv, code = hit
            strikes.append(k)
            quotes.append(mid)
            cps.append("C")
            codes.append(code)
            ivs.append(iv)
        else:
            c_hit = _mid_at(df, k, "C")
            p_hit = _mid_at(df, k, "P")
            if c_hit is None and p_hit is None:
                continue
            mids: List[float] = []
            iv_list: List[float] = []
            code = f"A_{k}"
            if c_hit:
                mids.append(c_hit[0])
                iv_list.append(c_hit[1])
                code = c_hit[2]
            if p_hit:
                mids.append(p_hit[0])
                iv_list.append(p_hit[1])
                if not c_hit:
                    code = p_hit[2]
            strikes.append(k)
            quotes.append(float(np.mean(mids)))
            cps.append("A")
            codes.append(code)
            ivs.append(float(np.nanmean(iv_list)) if iv_list else atm_iv)

    if len(strikes) < 3:
        return None

    ks = np.asarray(strikes, dtype=float)
    expiry = ""
    if "expiry" in df.columns and df["expiry"].notna().any():
        expiry = str(df["expiry"].iloc[0])[:10]
    return FilteredStrip(
        forward=float(forward),
        ttm=float(ttm),
        r=float(r),
        k0=float(k0),
        atm_iv=float(atm_iv),
        strikes=ks,
        delta_k=_delta_k(ks),
        quotes=np.asarray(quotes, dtype=float),
        cps=cps,
        wind_codes=codes,
        ivs=np.asarray(ivs, dtype=float),
        min_moneyness=float(lo / forward),
        max_moneyness=float(hi / forward),
        expiry=expiry,
    )


def strip_to_records(
    strip: FilteredStrip,
    n_i: np.ndarray,
    slice_: Optional[pd.DataFrame] = None,
) -> List[Dict[str, Any]]:
    """Contract-level legs for ledger / diagnostics."""
    out: List[Dict[str, Any]] = []
    expiry = str(strip.expiry or "")[:10]
    src = slice_
    if src is not None and not src.empty:
        src = src.copy()
        src["cp"] = src["cp"].astype(str).str.upper().str[:1]
        src["strike"] = src["strike"].astype(float)

    def _leg(k: float, cp: str, n: float, mid: float, iv: float, code: str) -> Dict[str, Any]:
        return {
            "strike": float(k),
            "cp": cp,
            "n": float(n),
            "mid": float(mid),
            "iv": float(iv) if math.isfinite(iv) else strip.atm_iv,
            "wind_code": code,
            "ttm": strip.ttm,
            "forward": strip.forward,
            "r": strip.r,
            "expiry": expiry,
        }

    for i, k in enumerate(strip.strikes):
        cp = strip.cps[i]
        iv_i = float(strip.ivs[i]) if math.isfinite(strip.ivs[i]) else strip.atm_iv
        if cp == "A":
            half = 0.5 * float(n_i[i])
            for side in ("C", "P"):
                hit = _mid_at(src, float(k), side) if src is not None else None
                if hit is not None:
                    mid, iv, code = hit
                    out.append(_leg(float(k), side, half, mid, iv if math.isfinite(iv) else iv_i, code))
                else:
                    out.append(
                        _leg(
                            float(k),
                            side,
                            half,
                            float(strip.quotes[i]),
                            iv_i,
                            f"{side}_{k}",
                        )
                    )
        else:
            out.append(
                _leg(float(k), cp, float(n_i[i]), float(strip.quotes[i]), iv_i, strip.wind_codes[i])
            )
    return out
