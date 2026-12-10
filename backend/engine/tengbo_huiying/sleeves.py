"""Futures staged-entry sleeve + momentum put overlay (notebook logic, cleaned)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from engine.tengbo_huiying.market import OptionMarket, SleeveMarket
from engine.tengbo_huiying.presets import ANN


def _to_ts(x: Any) -> pd.Timestamp:
    return pd.Timestamp(x)


def _build_entry_schedule(
    dates: pd.DatetimeIndex,
    use_date: pd.Timestamp,
    spot: pd.Series,
    jc_ratio: List[float],
    early_bar: float,
) -> pd.DataFrame:
    """Cumulative target weights with optional early dip entries."""
    rows = []
    cum = 0.0
    for i, inc in enumerate(jc_ratio):
        target_day = use_date + timedelta(days=int(30.5 * i))
        cand = dates[dates >= target_day]
        if len(cand) == 0:
            break
        d = cand[0]
        cum += float(inc)
        rows.append({"date": d, "cangwei": cum, "type": "预定", "预定建仓日": d})
    if not rows:
        return pd.DataFrame(columns=["date", "cangwei", "type", "预定建仓日"])
    jc = pd.DataFrame(rows)

    # Early entry: spot drawdown from scheduled baseline <= early_bar
    early_rows = []
    for _, sch in jc.iterrows():
        base_d = sch["预定建仓日"]
        if base_d not in spot.index:
            continue
        base_px = float(spot.loc[base_d])
        if base_px <= 0:
            continue
        window = spot[(spot.index >= base_d) & (spot.index <= dates[-1])]
        hit = window[window / base_px - 1.0 <= early_bar]
        if len(hit) == 0:
            continue
        ed = hit.index[0]
        if ed >= base_d and ed not in set(jc["date"]):
            early_rows.append(
                {
                    "date": ed,
                    "cangwei": sch["cangwei"],
                    "type": "提前",
                    "预定建仓日": base_d,
                }
            )
    if early_rows:
        jc = (
            pd.concat([jc, pd.DataFrame(early_rows)], ignore_index=True)
            .sort_values("date")
            .drop_duplicates(subset=["cangwei"], keep="first")
            .reset_index(drop=True)
        )
    return jc


def simulate_futures_sleeve(
    sleeve: SleeveMarket,
    *,
    use_date: str,
    mmf_rate: float,
    early_entry_bar: float,
    ma_days: int,
    tenure_days: int,
    begin_cash: float,
) -> pd.DataFrame:
    """One sleeve path; PnL scaled to begin_cash notionals (shared fund later)."""
    ladder = sleeve.ladder.copy()
    ladder["date"] = pd.to_datetime(ladder["date"])
    start = _to_ts(use_date)
    ladder = ladder[ladder["date"] >= start].head(int(tenure_days)).reset_index(drop=True)
    if ladder.empty:
        raise ValueError(f"no futures rows from {use_date} for {sleeve.key}")

    spot = sleeve.spot.copy()
    spot.index = pd.to_datetime(spot.index)
    spot = spot.reindex(ladder["date"]).ffill()
    ladder["spot"] = spot.values
    ladder["spot_ret"] = ladder["spot"].pct_change().fillna(0.0)

    # MA of held futures for scheduled entry fill
    px_by_code = (
        sleeve.panel.assign(trade_date=pd.to_datetime(sleeve.panel["trade_date"]))
        .sort_values(["wind_code", "trade_date"])
    )
    ma_map: Dict[Tuple[str, pd.Timestamp], float] = {}
    for code, g in px_by_code.groupby("wind_code"):
        g = g.copy()
        g["ma"] = g["px"].rolling(int(ma_days), min_periods=1).mean()
        for _, r in g.iterrows():
            ma_map[(str(code), pd.Timestamp(r["trade_date"]))] = float(r["ma"])

    ladder["held_ma"] = [
        ma_map.get((str(c), pd.Timestamp(d)), float(px))
        for c, d, px in zip(ladder["held_code"], ladder["date"], ladder["held_px"])
    ]
    ladder["fut_pnl_1"] = ladder["held_px"].diff().fillna(0.0)
    # Roll day: replace PnL with MA-to-MA on old contract when possible
    for i in range(1, len(ladder)):
        if ladder.loc[i, "held_code"] != ladder.loc[i - 1, "held_code"]:
            old = str(ladder.loc[i - 1, "held_code"])
            d0 = pd.Timestamp(ladder.loc[i - 1, "date"])
            d1 = pd.Timestamp(ladder.loc[i, "date"])
            ma0 = ma_map.get((old, d0))
            ma1 = ma_map.get((old, d1))
            if ma0 is not None and ma1 is not None:
                ladder.loc[i, "fut_pnl_1"] = ma1 - ma0

    jc = _build_entry_schedule(
        pd.DatetimeIndex(ladder["date"]),
        start,
        pd.Series(ladder["spot"].values, index=pd.DatetimeIndex(ladder["date"])),
        list(sleeve.jc_ratio),
        float(early_entry_bar),
    )
    jc_by_date = {pd.Timestamp(r.date): r for r in jc.itertuples(index=False)} if len(jc) else {}

    mul = float(sleeve.multiplier)
    mgn = float(sleeve.margin)
    n = len(ladder)
    lots = np.zeros(n)
    add_lots = np.zeros(n)
    fut_pnl = np.zeros(n)
    margin = np.zeros(n)
    mmf = np.zeros(n)
    mmf_pnl = np.zeros(n)
    nav = np.zeros(n)
    idx_pnl = np.zeros(n)
    pos_w = np.zeros(n)

    # day 0 open at first cumulative weight if scheduled else 0
    r0 = jc_by_date.get(pd.Timestamp(ladder.loc[0, "date"]))
    w0 = float(r0.cangwei) if r0 is not None else float(sleeve.jc_ratio[0])
    px0 = float(ladder.loc[0, "held_px"])
    lots[0] = int(begin_cash * w0 / px0 / mul) if px0 > 0 else 0
    margin[0] = lots[0] * px0 * mul * mgn
    mmf[0] = begin_cash - margin[0]
    nav[0] = begin_cash
    pos_w[0] = lots[0] * px0 * mul / begin_cash if begin_cash else 0.0

    last_entry = start
    for i in range(1, n):
        d = pd.Timestamp(ladder.loc[i, "date"])
        lots[i] = lots[i - 1] + add_lots[i - 1]
        sch = jc_by_date.get(d)
        px = float(ladder.loc[i, "held_px"])
        unit = float(ladder.loc[i, "fut_pnl_1"])

        if sch is not None:
            target_w = float(sch.cangwei)
            if sch.type == "预定":
                fill = float(ladder.loc[i, "held_ma"])
            else:
                base_d = pd.Timestamp(sch.预定建仓日)
                base_row = ladder.loc[ladder["date"] == base_d]
                base_px = float(base_row["held_px"].iloc[0]) if len(base_row) else px
                fill = 0.5 * (px + base_px * (1.0 + float(early_entry_bar)))
            need_notional = nav[i - 1] * target_w
            have_notional = lots[i] * px * mul
            add_lots[i] = int((need_notional - have_notional) / fill / mul) if fill > 0 else 0
            fut_pnl[i] = lots[i] * unit * mul
            last_entry = d
        elif last_entry != start and pd.Timestamp(ladder.loc[i - 1, "date"]) == last_entry:
            # day after entry: adjust PnL for fill vs settle on new lots
            prev_sch = jc_by_date.get(last_entry)
            added = add_lots[i - 1]
            if prev_sch is not None and prev_sch.type == "预定":
                fill = float(ladder.loc[i - 1, "held_ma"])
            elif prev_sch is not None:
                base_d = pd.Timestamp(prev_sch.预定建仓日)
                base_row = ladder.loc[ladder["date"] == base_d]
                base_px = float(base_row["held_px"].iloc[0]) if len(base_row) else float(ladder.loc[i - 1, "held_px"])
                fill = 0.5 * (float(ladder.loc[i - 1, "held_px"]) + base_px * (1.0 + float(early_entry_bar)))
            else:
                fill = float(ladder.loc[i - 1, "held_px"])
            same = ladder.loc[i - 1, "held_code"] == ladder.loc[i, "held_code"]
            if same:
                fut_pnl[i] = lots[i] * unit * mul + added * (px - fill) * mul
            else:
                fut_pnl[i] = (lots[i] + added) * unit * mul
            add_lots[i] = 0.0
        else:
            add_lots[i] = 0.0
            fut_pnl[i] = lots[i] * unit * mul

        margin[i] = lots[i] * px * mul * mgn
        tot_pnl = float(fut_pnl[: i + 1].sum())
        mmf[i] = begin_cash + tot_pnl - margin[i]
        mmf_pnl[i] = mmf[i - 1] * float(mmf_rate) / ANN
        nav[i] = nav[i - 1] + fut_pnl[i] + mmf_pnl[i]
        pos_w[i] = lots[i] * px * mul / nav[i] if nav[i] else 0.0
        idx_pnl[i] = (float(ladder.loc[i, "spot"]) - float(ladder.loc[i - 1, "spot"])) * lots[i - 1] * mul

    out = pd.DataFrame(
        {
            "date": ladder["date"],
            "held_code": ladder["held_code"],
            "held_px": ladder["held_px"],
            "spot": ladder["spot"],
            "lots": lots,
            "add_lots": add_lots,
            "fut_pnl": fut_pnl,
            "idx_pnl": idx_pnl,
            "margin": margin,
            "mmf": mmf,
            "mmf_pnl": mmf_pnl,
            "nav": nav,
            "pos_w": pos_w,
        }
    )
    out["date"] = pd.to_datetime(out["date"])
    return out


def simulate_put_overlay(
    opt: OptionMarket,
    fut_path: pd.DataFrame,
    *,
    use_date: str,
    ma: int,
    higher_days: int,
    otm: float,
    loss_bar: float,
    exit_dte: int,
    min_dte: int,
    time_rank: int,
    begin_cash: float,
) -> pd.DataFrame:
    puts = opt.puts.copy()
    puts["date"] = pd.to_datetime(puts["date"])
    puts["expiry"] = pd.to_datetime(puts["expiry"])
    start = _to_ts(use_date)
    fut = fut_path.copy()
    fut["date"] = pd.to_datetime(fut["date"])
    fut = fut[fut["date"] >= start].reset_index(drop=True)
    if fut.empty:
        raise ValueError("empty fut path for option overlay")

    spot = fut[["date", "spot"]].drop_duplicates("date").sort_values("date")
    spot["ma"] = spot["spot"].rolling(int(ma), min_periods=1).mean()
    above = (spot["spot"] > spot["ma"]).astype(float)
    trig = (above.rolling(int(higher_days) + 1, min_periods=1).sum() >= (higher_days + 1)).astype(float)
    spot["signal"] = trig.diff().fillna(0.0).clip(lower=0.0)

    fut_notional = (fut["pos_w"] * fut["nav"]).values
    dates = list(fut["date"])
    put_by_day = {d: g for d, g in puts.groupby("date")}

    n = len(dates)
    lots = np.zeros(n)
    add = np.zeros(n)
    code = ["无"] * n
    px = np.zeros(n)
    pnl = np.zeros(n)
    fee_occ = np.zeros(n)
    entry_i = -1
    mul = float(opt.multiplier)

    # precompute per-contract close diffs
    puts = puts.sort_values(["wind_code", "date"])
    puts["d_pnl"] = puts.groupby("wind_code")["close"].diff().fillna(0.0)
    px_lookup = puts.set_index(["wind_code", "date"])[["close", "d_pnl", "expiry", "strike"]]

    sig_map = dict(zip(spot["date"], spot["signal"]))

    for i in range(n):
        d = dates[i]
        if i == 0:
            continue
        lots[i] = lots[i - 1] + add[i - 1]
        signal = float(sig_map.get(d, 0.0))

        if signal >= 1.0 and lots[i] == 0:
            day = put_by_day.get(d)
            if day is None or day.empty:
                continue
            spot_px = float(fut.loc[i, "spot"])
            cand = day.copy()
            cand["bar"] = spot_px * (1.0 - float(otm)) - cand["strike"]
            cand = cand[cand["bar"] > 0]
            if cand.empty:
                continue
            cand = cand.assign(otm_cha=cand["bar"].abs().rank(method="min"))
            cand = cand[cand["otm_cha"] == 1]
            cand = cand[cand["expiry"] > d + pd.Timedelta(days=int(min_dte))]
            if cand.empty:
                continue
            cand = cand.assign(tr=cand["expiry"].rank(method="min"))
            cand = cand[cand["tr"] == int(time_rank)]
            if cand.empty:
                continue
            pick = cand.iloc[0]
            dte = (pd.Timestamp(pick["expiry"]) - d).days
            if dte <= int(exit_dte):
                continue
            code[i] = str(pick["wind_code"])
            px[i] = float(pick["close"])
            notional = float(fut_notional[i])
            add[i] = int(notional / spot_px / mul) if spot_px > 0 else 0
            entry_i = i
            pnl[i] = 0.0
        elif lots[i] == 0:
            code[i] = "无"
        else:
            code[i] = code[i - 1]
            try:
                row = px_lookup.loc[(code[i], d)]
                if isinstance(row, pd.DataFrame):
                    row = row.iloc[0]
                px[i] = float(row["close"])
                unit = float(row["d_pnl"])
                expiry = pd.Timestamp(row["expiry"])
            except Exception:
                px[i] = px[i - 1]
                unit = 0.0
                expiry = d
            dte = (expiry - d).days
            entry_spot = float(fut.loc[entry_i, "spot"]) if entry_i >= 0 else float(fut.loc[i, "spot"])
            dd = float(fut.loc[i, "spot"]) / entry_spot - 1.0 if entry_spot else 0.0
            if dte <= int(exit_dte) or dd <= float(loss_bar):
                add[i] = -lots[i]
            else:
                add[i] = 0.0
            pnl[i] = lots[i] * unit * mul

        fee_occ[i] = lots[i] * px[i] * mul

    out = pd.DataFrame(
        {
            "date": dates,
            "opt_code": code,
            "opt_px": px,
            "opt_lots": lots,
            "opt_add": add,
            "opt_pnl": pnl,
            "opt_occ": fee_occ,
        }
    )
    out["date"] = pd.to_datetime(out["date"])
    return out
