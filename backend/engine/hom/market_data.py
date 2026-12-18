"""Market data loaders for HOM — reuse Vol RV DB / spot / multiplier paths."""
from __future__ import annotations

import sqlite3
from typing import Dict, Optional, Sequence, Tuple

import pandas as pd

from engine.csi300_vol_rv_strategy import (
    Csi300VolRvEngine,
    _commodity_vol_db,
    _equity_db,
    trading_days_to_expiry,
)
from engine.hom.universe import universe_cfg


def _hom_db_path(eng: Csi300VolRvEngine):
    if eng.cfg["db"] == "commodity":
        return _commodity_vol_db(eng.product)
    return _equity_db()


def _load_mtm_panel(eng: Csi300VolRvEngine) -> pd.DataFrame:
    """Mark-to-market panel: keep close even when IV is missing."""
    conn = sqlite3.connect(str(_hom_db_path(eng)))
    opt = pd.read_sql(
        """
        SELECT trade_date, wind_code, expiry, ttm, strike, cp,
               forward, mid_price, iv, r
          FROM option_iv
         WHERE product=?
           AND mid_price IS NOT NULL AND mid_price > 0
           AND ttm IS NOT NULL AND ttm > 1e-6
        """,
        conn,
        params=(eng.product,),
    )
    conn.close()
    if opt.empty:
        return opt
    opt["trade_date"] = opt["trade_date"].astype(str).str[:10]
    opt["expiry"] = opt["expiry"].astype(str).str[:10]
    opt["cp"] = opt["cp"].astype(str).str.upper().str[:1]
    return opt


def load_option_panel(
    universe: str,
) -> Tuple[pd.DataFrame, pd.Series, pd.DataFrame, Dict, pd.DataFrame]:
    """Load open panel (iv>0) + MTM panel (mid>0, IV optional) via Vol RV paths."""
    cfg = universe_cfg(universe)
    eng = Csi300VolRvEngine(
        universe=universe,
        initial_nav=1.0,
        run_ablation=False,
    )
    opt, spot, fut = eng._load()
    opt_mtm = _load_mtm_panel(eng)
    if opt_mtm.empty:
        opt_mtm = opt.copy()
    return opt, spot, fut, cfg, opt_mtm


def opt_by_day(opt: pd.DataFrame) -> Dict[str, pd.DataFrame]:
    return {str(td)[:10]: g.copy() for td, g in opt.groupby("trade_date")}


def select_expiry_in_dte_window(
    day_opts: pd.DataFrame,
    today: str,
    dates: Sequence[str],
    dte_min: int,
    dte_max: int,
) -> Optional[str]:
    """Pick expiry with trading DTE in [dte_min, dte_max], closest to midpoint."""
    if day_opts is None or day_opts.empty:
        return None
    exps = sorted({str(x)[:10] for x in day_opts["expiry"].astype(str).unique()})
    mid = 0.5 * (float(dte_min) + float(dte_max))
    best = None
    best_dist = float("inf")
    for exp in exps:
        dte = trading_days_to_expiry(dates, today, exp)
        if dte < int(dte_min) or dte > int(dte_max):
            continue
        dist = abs(dte - mid)
        if dist < best_dist:
            best_dist = dist
            best = exp
    return best


def slice_expiry(day_opts: pd.DataFrame, expiry: str) -> pd.DataFrame:
    return day_opts[day_opts["expiry"].astype(str).str[:10] == str(expiry)[:10]].copy()


def forward_from_slice(slice_: pd.DataFrame, spot: Optional[float] = None) -> float:
    if slice_ is not None and not slice_.empty and "forward" in slice_.columns:
        f = slice_["forward"].dropna()
        if len(f):
            return float(f.median())
    if spot is not None and spot > 0:
        return float(spot)
    return float("nan")
