"""Forward anchoring and synthetic ATM implied variance extraction."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class ATMConfig:
    max_rel_spread: float = 0.50
    n_forward_strikes: int = 3
    min_iv_spread: float = 0.005
    default_rate: float = 0.05


def _as_date(x: Any) -> date:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, pd.Timestamp):
        return x.date()
    if isinstance(x, date):
        return x
    return pd.Timestamp(x).date()


def _valid_quote_mask(df: pd.DataFrame, max_rel_spread: float) -> pd.Series:
    bid = pd.to_numeric(df["bid"], errors="coerce")
    ask = pd.to_numeric(df["ask"], errors="coerce")
    mid = pd.to_numeric(df["mid"], errors="coerce")
    mid = mid.where(mid.notna(), (bid + ask) / 2.0)
    ok = (bid > 0) & (ask > bid) & mid.notna() & (mid > 0)
    rel = (ask - bid) / mid
    return ok & (rel < max_rel_spread)


def lookup_rate(
    rates_df: pd.DataFrame | None,
    quote_date: date,
    t_eff: float,
    default_rate: float = 0.05,
) -> float:
    """Interpolate rate by days ≈ t_eff * 365 on the quote_date curve."""
    if rates_df is None or rates_df.empty or not np.isfinite(t_eff):
        return float(default_rate)
    rdf = rates_df.copy()
    rdf["quote_date"] = pd.to_datetime(rdf["quote_date"]).dt.date
    day = rdf.loc[rdf["quote_date"] == _as_date(quote_date)]
    if day.empty:
        # nearest prior curve
        prior = rdf.loc[rdf["quote_date"] <= _as_date(quote_date)]
        if prior.empty:
            return float(default_rate)
        qd = prior["quote_date"].max()
        day = rdf.loc[rdf["quote_date"] == qd]
    days = pd.to_numeric(day["days"], errors="coerce").to_numpy(dtype=float)
    rates = pd.to_numeric(day["rate"], errors="coerce").to_numpy(dtype=float)
    mask = np.isfinite(days) & np.isfinite(rates)
    days, rates = days[mask], rates[mask]
    if len(days) == 0:
        return float(default_rate)
    target = max(t_eff, 0.0) * 365.0
    order = np.argsort(days)
    days, rates = days[order], rates[order]
    return float(np.interp(target, days, rates))


def implied_forward(
    chain: pd.DataFrame,
    spot: float,
    t_eff: float,
    rate: float,
    *,
    config: ATMConfig | None = None,
) -> tuple[float, str]:
    """Median PCP forward from the nearest valid call/put strike pairs."""
    cfg = config or ATMConfig()
    if not np.isfinite(spot) or spot <= 0:
        return float("nan"), "INVALID_SPOT"

    df = chain.copy()
    df["option_type"] = df["option_type"].astype(str).str.upper().str[0]
    df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
    df["mid"] = pd.to_numeric(df["mid"], errors="coerce")
    if "bid" not in df.columns:
        df["bid"] = np.nan
    if "ask" not in df.columns:
        df["ask"] = np.nan

    valid = df.loc[_valid_quote_mask(df, cfg.max_rel_spread)]
    if valid.empty:
        f_fb = float(spot * np.exp(rate * max(t_eff, 0.0)))
        return f_fb, "FORWARD_FALLBACK_NO_QUOTES"

    calls = valid.loc[valid["option_type"] == "C", ["strike", "mid"]].rename(
        columns={"mid": "c_mid"}
    )
    puts = valid.loc[valid["option_type"] == "P", ["strike", "mid"]].rename(
        columns={"mid": "p_mid"}
    )
    pairs = calls.merge(puts, on="strike", how="inner")
    if pairs.empty:
        f_fb = float(spot * np.exp(rate * max(t_eff, 0.0)))
        return f_fb, "FORWARD_FALLBACK_NO_PAIRS"

    pairs = pairs.assign(dist=(pairs["strike"] - spot).abs()).sort_values("dist")
    top = pairs.head(cfg.n_forward_strikes)
    disc = float(np.exp(rate * max(t_eff, 0.0)))
    forwards = top["strike"] + disc * (top["c_mid"] - top["p_mid"])
    return float(np.median(forwards.to_numpy(dtype=float))), "OK"


def _synth_iv_row(
    call_iv: float,
    put_iv: float,
    call_spread: float,
    put_spread: float,
    *,
    put_only: bool,
) -> tuple[float, float]:
    """Return (synth_iv, equiv_spread)."""
    if put_only:
        if np.isfinite(put_iv) and put_iv > 0:
            return float(put_iv), float(put_spread if np.isfinite(put_spread) else np.nan)
        return float("nan"), float("nan")

    parts: list[tuple[float, float]] = []
    if np.isfinite(call_iv) and call_iv > 0 and np.isfinite(call_spread) and call_spread > 0:
        parts.append((call_iv, 1.0 / call_spread))
    elif np.isfinite(call_iv) and call_iv > 0:
        parts.append((call_iv, 1.0))
    if np.isfinite(put_iv) and put_iv > 0 and np.isfinite(put_spread) and put_spread > 0:
        parts.append((put_iv, 1.0 / put_spread))
    elif np.isfinite(put_iv) and put_iv > 0:
        parts.append((put_iv, 1.0))

    if not parts:
        return float("nan"), float("nan")
    ivs = np.array([p[0] for p in parts], dtype=float)
    w = np.array([p[1] for p in parts], dtype=float)
    synth = float(np.sum(ivs * w) / np.sum(w))
    spreads = [s for s in (call_spread, put_spread) if np.isfinite(s) and s > 0]
    eq_spread = float(np.mean(spreads)) if spreads else float("nan")
    return synth, eq_spread


def synthetic_atm_variance(
    chain: pd.DataFrame,
    forward: float,
    *,
    put_only: bool = False,
    config: ATMConfig | None = None,
) -> dict[str, float | str]:
    """Interpolate ATM variance in log-moneyness space; build WLS weight inputs."""
    cfg = config or ATMConfig()
    out: dict[str, float | str] = {
        "atm_var": float("nan"),
        "atm_iv": float("nan"),
        "iv_spread": float("nan"),
        "weight": float("nan"),
        "status": "OK",
    }
    if not np.isfinite(forward) or forward <= 0:
        out["status"] = "INVALID_FORWARD"
        return out

    df = chain.copy()
    df["option_type"] = df["option_type"].astype(str).str.upper().str[0]
    df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
    df["iv"] = pd.to_numeric(df["iv"], errors="coerce")
    df["bid"] = pd.to_numeric(df.get("bid", np.nan), errors="coerce")
    df["ask"] = pd.to_numeric(df.get("ask", np.nan), errors="coerce")
    df["mid"] = pd.to_numeric(df.get("mid", np.nan), errors="coerce")
    df["mid"] = df["mid"].where(df["mid"].notna(), (df["bid"] + df["ask"]) / 2.0)
    df["iv_spread"] = np.where(
        (df["mid"] > 0) & df["iv"].notna(),
        # Proxy option price spread → IV spread: relative mid spread * iv.
        ((df["ask"] - df["bid"]) / df["mid"]) * df["iv"],
        np.nan,
    )

    valid = df.loc[_valid_quote_mask(df, cfg.max_rel_spread) & df["iv"].notna() & (df["iv"] > 0)]
    if valid.empty:
        out["status"] = "NO_VALID_IV"
        return out

    rows: list[dict[str, float]] = []
    for strike, g in valid.groupby("strike"):
        c = g.loc[g["option_type"] == "C"]
        p = g.loc[g["option_type"] == "P"]
        call_iv = float(c["iv"].iloc[0]) if not c.empty else float("nan")
        put_iv = float(p["iv"].iloc[0]) if not p.empty else float("nan")
        call_sp = float(c["iv_spread"].iloc[0]) if not c.empty else float("nan")
        put_sp = float(p["iv_spread"].iloc[0]) if not p.empty else float("nan")
        synth, eq_sp = _synth_iv_row(
            call_iv, put_iv, call_sp, put_sp, put_only=put_only
        )
        if not np.isfinite(synth):
            continue
        k = float(np.log(float(strike) / forward))
        rows.append(
            {
                "strike": float(strike),
                "k": k,
                "iv": synth,
                "var": synth * synth,
                "iv_spread": eq_sp if np.isfinite(eq_sp) else cfg.min_iv_spread,
            }
        )

    if len(rows) < 1:
        out["status"] = "NO_SYNTH_STRIKES"
        return out

    smile = pd.DataFrame(rows).sort_values("k").reset_index(drop=True)
    below = smile.loc[smile["k"] <= 0].tail(1)
    above = smile.loc[smile["k"] >= 0].head(1)

    if below.empty or above.empty:
        # Extrapolate with nearest strike if only one side exists.
        nearest = smile.iloc[(smile["k"]).abs().argmin()]
        atm_var = float(nearest["var"])
        iv_spread = float(nearest["iv_spread"])
        out["status"] = "ATM_NEAREST"
    elif float(below["k"].iloc[0]) == 0.0 or float(above["k"].iloc[0]) == 0.0:
        hit = below if float(below["k"].iloc[0]) == 0.0 else above
        atm_var = float(hit["var"].iloc[0])
        iv_spread = float(hit["iv_spread"].iloc[0])
    else:
        k0, k1 = float(below["k"].iloc[0]), float(above["k"].iloc[0])
        v0, v1 = float(below["var"].iloc[0]), float(above["var"].iloc[0])
        s0, s1 = float(below["iv_spread"].iloc[0]), float(above["iv_spread"].iloc[0])
        w = (0.0 - k0) / (k1 - k0) if k1 != k0 else 0.5
        atm_var = (1.0 - w) * v0 + w * v1
        iv_spread = (1.0 - w) * s0 + w * s1

    if not np.isfinite(atm_var) or atm_var < 0:
        out["status"] = "NEGATIVE_ATM_VAR"
        return out

    iv_spread = max(float(iv_spread) if np.isfinite(iv_spread) else cfg.min_iv_spread, cfg.min_iv_spread)
    weight = 1.0 / (iv_spread ** 2)
    out.update(
        {
            "atm_var": float(atm_var),
            "atm_iv": float(np.sqrt(atm_var)),
            "iv_spread": float(iv_spread),
            "weight": float(weight),
            "status": str(out["status"]),
        }
    )
    return out


def build_expiry_atm_panel(
    options_t0: pd.DataFrame,
    expiry_meta: pd.DataFrame,
    spot: float,
    quote_date: date,
    *,
    rates_df: pd.DataFrame | None = None,
    ex_div_date: date | None = None,
    config: ATMConfig | None = None,
) -> pd.DataFrame:
    """For each kept expiry, compute forward, ATM var, and WLS weight."""
    cfg = config or ATMConfig()
    kept = expiry_meta.loc[expiry_meta["keep"]].copy()
    if kept.empty:
        for col, val in {
            "forward": np.nan,
            "atm_var": np.nan,
            "atm_iv": np.nan,
            "iv_spread": np.nan,
            "weight": np.nan,
            "forward_status": "",
            "atm_status": "",
            "put_only": False,
            "rate": np.nan,
            "x": np.nan,
        }.items():
            kept[col] = val
        return kept

    rows: list[dict] = []
    opt = options_t0.copy()
    opt["expiration"] = pd.to_datetime(opt["expiration"]).dt.date

    for _, meta in kept.iterrows():
        exp = _as_date(meta["expiration"])
        t_eff = float(meta["t_eff"])
        d_flag = int(meta["D"])
        chain = opt.loc[opt["expiration"] == exp]
        rate = lookup_rate(rates_df, quote_date, t_eff, cfg.default_rate)
        fwd, fwd_status = implied_forward(chain, spot, t_eff, rate, config=cfg)
        put_only = bool(
            ex_div_date is not None
            and _as_date(quote_date) < _as_date(ex_div_date) <= exp
        )
        atm = synthetic_atm_variance(chain, fwd, put_only=put_only, config=cfg)
        x = (d_flag / t_eff) if (t_eff > 0 and np.isfinite(t_eff)) else float("nan")
        rows.append(
            {
                **meta.to_dict(),
                "forward": fwd,
                "rate": rate,
                "atm_var": atm["atm_var"],
                "atm_iv": atm["atm_iv"],
                "iv_spread": atm["iv_spread"],
                "weight": atm["weight"],
                "forward_status": fwd_status,
                "atm_status": atm["status"],
                "put_only": put_only,
                "x": x,
            }
        )

    panel = pd.DataFrame(rows)
    if panel.empty:
        return panel
    ok = (
        np.isfinite(panel["atm_var"].to_numpy(dtype=float))
        & np.isfinite(panel["weight"].to_numpy(dtype=float))
        & np.isfinite(panel["x"].to_numpy(dtype=float))
        & (panel["weight"].to_numpy(dtype=float) > 0)
    )
    return panel.loc[ok].reset_index(drop=True)
