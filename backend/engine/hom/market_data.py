"""Market data loaders for HOM — reuse Vol RV DB / spot / multiplier paths."""
from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

import pandas as pd

from engine.csi300_vol_rv_strategy import (
    trading_days_to_expiry,
)
from engine.csi300_vol_rv_strategy import Csi300VolRvEngine
from engine.hom.universe import universe_cfg


def load_option_panel(universe: str) -> Tuple[pd.DataFrame, pd.Series, pd.DataFrame, Dict]:
    """Load option_iv + spot + futures via a throwaway Vol RV engine instance."""
    cfg = universe_cfg(universe)
    eng = Csi300VolRvEngine(
        universe=universe,
        initial_nav=1.0,
        run_ablation=False,
    )
    opt, spot, fut = eng._load()
    return opt, spot, fut, cfg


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
