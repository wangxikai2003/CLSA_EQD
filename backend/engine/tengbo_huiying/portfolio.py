"""Combine sleeves + fees + take-profit into one product path."""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd

from engine.tengbo_huiying.presets import ANN


def combine_product(
    sleeves: Dict[str, pd.DataFrame],
    option: Optional[pd.DataFrame],
    *,
    use_date: str,
    begin_cash: float,
    fee_pa: float,
    mmf_rate: float,
    take_profit_pa: float,
    enable_take_profit: bool,
    tenure_days: int,
) -> pd.DataFrame:
    frames = []
    for key, df in sleeves.items():
        tmp = df[["date", "fut_pnl", "idx_pnl", "margin"]].copy()
        tmp = tmp.rename(
            columns={
                "fut_pnl": f"{key}_fut_pnl",
                "idx_pnl": f"{key}_idx_pnl",
                "margin": f"{key}_margin",
            }
        )
        frames.append(tmp.set_index("date"))
    wide = pd.concat(frames, axis=1).sort_index()
    if option is not None and len(option):
        op = option[["date", "opt_pnl", "opt_occ"]].copy().set_index("date")
        wide = wide.join(op, how="outer")
    else:
        wide["opt_pnl"] = 0.0
        wide["opt_occ"] = 0.0
    wide = wide.ffill().fillna(0.0).reset_index()
    wide["date"] = pd.to_datetime(wide["date"])
    start = pd.Timestamp(use_date)
    wide = wide[wide["date"] >= start].head(int(tenure_days)).reset_index(drop=True)
    if wide.empty:
        raise ValueError("empty combined product path")

    fut_cols = [c for c in wide.columns if c.endswith("_fut_pnl")]
    idx_cols = [c for c in wide.columns if c.endswith("_idx_pnl")]
    mgn_cols = [c for c in wide.columns if c.endswith("_margin")]

    wide["fut_pnl"] = wide[fut_cols].sum(axis=1)
    wide["idx_pnl"] = wide[idx_cols].sum(axis=1)
    wide["margin_tot"] = wide[mgn_cols].sum(axis=1)
    wide["fut_cum"] = wide["fut_pnl"].cumsum()
    wide["opt_cum"] = wide["opt_pnl"].cumsum()
    wide["idx_cum"] = wide["idx_pnl"].cumsum()

    # Fees: year-1 day0 prepaid fee_pa; thereafter daily fee_pa/ANN on begin_cash
    fee = np.zeros(len(wide))
    fee[0] = -begin_cash * float(fee_pa)
    if len(wide) > int(ANN):
        fee[int(ANN) :] = -begin_cash * float(fee_pa) / ANN
    wide["fee"] = fee
    wide["fee_cum"] = wide["fee"].cumsum()

    # Idle cash after margin + option premium occupancy
    wide["idle"] = begin_cash + wide["fut_cum"] + wide["opt_cum"] - wide["margin_tot"] - wide["opt_occ"]
    wide["mmf_pnl"] = (wide["idle"].shift(1).fillna(begin_cash) * float(mmf_rate) / ANN)
    # day0 mmf already roughly in sleeve sims — keep portfolio-level mmf only
    wide.loc[0, "mmf_pnl"] = 0.0
    wide["mmf_cum"] = wide["mmf_pnl"].cumsum()

    wide["nav"] = begin_cash + wide["fut_cum"] + wide["opt_cum"] + wide["mmf_cum"] + wide["fee_cum"]
    wide["nav_ret"] = wide["nav"].pct_change().fillna(0.0)
    wide["nav_cum_ret"] = wide["nav"] / begin_cash - 1.0
    wide["idx_cum_ret"] = wide["idx_cum"] / begin_cash

    wide["take_profit"] = False
    wide["terminated"] = False
    wide["end_month"] = float(tenure_days) / 20.5
    wide["actual_end"] = wide["date"].iloc[-1]

    if enable_take_profit and float(take_profit_pa) < 100:  # notebook uses 10000 to disable
        n_m = min(int(tenure_days / 22) - 2, max(int(len(wide) / 22), 0))
        obs = []
        for i in range(max(n_m, 0)):
            target = start + timedelta(days=int(30.5 * (i + 3) - 2))
            cand = wide.loc[wide["date"] >= target, "date"]
            obs.append(cand.iloc[0] if len(cand) else wide["date"].iloc[-1])
        if obs:
            obs_df = pd.DataFrame({"date": obs, "预定止盈日": obs})
            # map each day to next observation date
            wide = wide.merge(obs_df, on="date", how="left")
            wide["预定止盈日"] = wide["预定止盈日"].bfill().fillna(wide["date"].iloc[-1])
            wide["预定止盈日"] = pd.to_datetime(wide["预定止盈日"])
            zy_days = (wide["预定止盈日"] - wide["date"]).dt.days.clip(lower=0)
            # Accrue remaining mgmt fee to observation date (year-2+ only), in cash units
            fee_topup = np.where(
                np.arange(len(wide)) < int(ANN),
                0.0,
                begin_cash * zy_days * float(fee_pa) / 365.0,
            )
            cmp_ret = (wide["nav"] - fee_topup) / begin_cash - 1.0
            horizon = (wide["预定止盈日"] - start).dt.days.clip(lower=1)
            hurdle = float(take_profit_pa) / 365.0 * horizon
            hit = wide.loc[cmp_ret >= hurdle]
            if len(hit):
                touch = hit.iloc[0]
                zy_day = pd.Timestamp(touch["预定止盈日"])
                touch_d = pd.Timestamp(touch["date"])
                wide = wide[wide["date"] <= zy_day].copy()
                after = wide["date"] > touch_d
                for col in ["fut_pnl", "opt_pnl", "idx_pnl", "mmf_pnl", "fee"]:
                    if col in wide.columns:
                        wide.loc[after, col] = 0.0
                for col in ["margin_tot", "opt_occ"]:
                    wide.loc[after, col] = 0.0
                wide["fut_cum"] = wide["fut_pnl"].cumsum()
                wide["opt_cum"] = wide["opt_pnl"].cumsum()
                wide["idx_cum"] = wide["idx_pnl"].cumsum()
                wide["fee_cum"] = wide["fee"].cumsum()
                freeze = float(wide.loc[~after, "nav"].iloc[-1]) if (~after).any() else float(wide["nav"].iloc[0])
                wide.loc[after, "idle"] = freeze
                wide.loc[after, "mmf_pnl"] = freeze * float(mmf_rate) / ANN
                wide["mmf_cum"] = wide["mmf_pnl"].cumsum()
                wide["nav"] = begin_cash + wide["fut_cum"] + wide["opt_cum"] + wide["mmf_cum"] + wide["fee_cum"]
                wide["nav_ret"] = wide["nav"].pct_change().fillna(0.0)
                wide["nav_cum_ret"] = wide["nav"] / begin_cash - 1.0
                wide["idx_cum_ret"] = wide["idx_cum"] / begin_cash
                wide["take_profit"] = True
                wide["terminated"] = True
                wide["actual_end"] = zy_day
                wide["end_month"] = round((zy_day - start).days / 30.5, 0)
            wide = wide.drop(columns=[c for c in ["预定止盈日"] if c in wide.columns])

    wide["inception"] = start
    return wide


def pack_cohort_summary(path: pd.DataFrame, begin_cash: float) -> Dict[str, Any]:
    if path.empty:
        return {}
    start = pd.Timestamp(path["inception"].iloc[0])
    end = pd.Timestamp(path["date"].iloc[-1])
    days = max((end - start).days, 1)
    tot = float(path["nav_cum_ret"].iloc[-1])
    mdd = float((path["nav"] / path["nav"].cummax() - 1.0).min())
    return {
        "inception": str(start.date()),
        "end": str(end.date()),
        "take_profit": bool(path["take_profit"].iloc[-1]),
        "end_month": float(path["end_month"].iloc[-1]),
        "total_return": round(tot, 6),
        "ann_return": round(tot / days * 365.0, 6),
        "mdd": round(mdd, 6),
        "calmar": round((tot / abs(mdd)) if mdd < 0 else float("inf"), 4),
        "fut_return": round(float(path["fut_cum"].iloc[-1]) / begin_cash, 6),
        "opt_return": round(float(path["opt_cum"].iloc[-1]) / begin_cash, 6),
        "idx_return": round(float(path["idx_cum_ret"].iloc[-1]), 6),
        "min_idle_ratio": round(float((path["idle"] / path["nav"]).min()), 6),
    }
