"""Synthetic CFFEX-like panel shared by the HOM Research tests."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.hom_research import pricing
from engine.hom_research.config import build_config
from engine.hom_research.data import MarketData


def third_friday(year: int, month: int) -> pd.Timestamp:
    first = pd.Timestamp(year=year, month=month, day=1)
    return first + pd.Timedelta(days=(4 - first.weekday()) % 7 + 14)


def synthetic_frames(n_days: int = 70, seed: int = 7, bid_ask: bool = False, start: str = "2024-01-02"):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start, periods=n_days)
    months = pd.period_range(start, periods=n_days // 20 + 6, freq="M")
    expiries = [third_friday(p.year, p.month) for p in months]
    strikes = np.arange(3000.0, 5050.0, 50.0)
    shocks = rng.normal(0, 0.01, n_days)
    logp = np.zeros(n_days)
    for i in range(1, n_days):
        logp[i] = 0.95 * logp[i - 1] + shocks[i]
    spot = 4000.0 * np.exp(logp)
    atm = 0.18 + 0.02 * np.sin(np.arange(n_days) / 9.0)
    r = 0.02
    chunks, fut_rows = [], []
    grid_k = np.concatenate([strikes, strikes])
    grid_c = np.array([True] * strikes.size + [False] * strikes.size)
    for i, day in enumerate(days):
        ds = day.strftime("%Y-%m-%d")
        live = [e for e in expiries if e >= day][:3]
        for j, e in enumerate(live):
            cd = (e - day).days
            F = spot[i] * (1 - 0.01 * cd / 365)
            ym = e.strftime("%y%m")
            fut_rows.append((ds, f"IF{ym}.CFE", ym, F))
            if cd <= 0:
                continue
            x = np.log(grid_k / F)
            iv = atm[i] - 0.3 * x + 2.0 * x * x + 0.002 * j
            px = np.maximum(pricing.price(F, grid_k, cd, iv, r, grid_c), 1e-4)
            cps = np.where(grid_c, "C", "P")
            chunks.append(pd.DataFrame({
                "trade_date": ds,
                "wind_code": [f"IO{ym}-{c}-{int(k)}.CFE" for c, k in zip(cps, grid_k)],
                "expiry": e.strftime("%Y-%m-%d"), "ttm": cd / 365.0, "strike": grid_k, "cp": cps,
                "forward": F, "iv": iv, "r": r, "mid_price": px,
                "volume": np.round(3000 * np.exp(-np.abs(x) * 12) + 100),
                "oi": np.round(6000 * np.exp(-np.abs(x) * 10) + 300),
            }))
    opt = pd.concat(chunks, ignore_index=True)
    if bid_ask:
        opt["bid"] = opt["mid_price"] * 0.98
        opt["ask"] = opt["mid_price"] * 1.02
    fut = pd.DataFrame(fut_rows, columns=["trade_date", "wind_code", "contract_ym", "close"])
    sp = pd.Series(spot, index=[d.strftime("%Y-%m-%d") for d in days])
    return opt, sp, fut


def synthetic_market(**kw) -> MarketData:
    opt, sp, fut = synthetic_frames(**kw)
    return MarketData("300", opt, sp, fut)


def make_cfg(strategy: str = "skewness", **overrides):
    base: dict = {"output": {"run_theoretical": False}}
    for k, v in overrides.items():
        if isinstance(v, dict):
            base.setdefault(k, {}).update(v)
        else:
            base[k] = v
    return build_config(strategy, base)


def test_synthetic_panel_is_clean():
    mkt = synthetic_market(n_days=10)
    assert len(mkt.dates) == 10
    assert mkt.reliable.mean() > 0.99
