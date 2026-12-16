"""Vol RV IV history sampler (near ATM / far OTM) + 30D RV."""
from __future__ import annotations

import math

import pandas as pd
import pytest

from engine.csi300_vol_rv_strategy import realized_vol_series, sample_vol_rv_iv_day


def _biz_days(start: str, n: int) -> list[str]:
    return [d.strftime("%Y-%m-%d") for d in pd.bdate_range(start, periods=n)]


def test_sample_near_atm_and_far_otm():
    dates = _biz_days("2023-11-01", 80)
    today = "2024-01-10"
    assert today in dates
    rows = []
    for exp, F, iv_base, strikes in (
        ("2024-02-16", 4050.0, 0.18, [4000.0, 4050.0, 4100.0]),
        ("2024-06-21", 4080.0, 0.22, [3900.0, 4000.0, 4080.0, 4200.0, 4300.0]),
    ):
        for K in strikes:
            for cp in ("C", "P"):
                rows.append(
                    {
                        "trade_date": today,
                        "expiry": exp,
                        "strike": K,
                        "cp": cp,
                        "forward": F,
                        "mid_price": 40.0,
                        "iv": iv_base,
                        "ttm": max((pd.Timestamp(exp) - pd.Timestamp(today)).days, 1) / 365.0,
                        "r": 0.02,
                    }
                )
    day = pd.DataFrame(rows)
    m = sample_vol_rv_iv_day(
        day, today, dates, short_min_dte=5, target_otm_delta=0.15
    )
    assert m["near_expiry"] == "2024-02-16"
    assert m["near_atm_strike"] == 4050.0
    assert m["near_atm_call"] == pytest.approx(0.18)
    assert m["near_atm_put"] == pytest.approx(0.18)
    assert m["far_expiry"] == "2024-06-21"
    assert m["far_otm_call"] == pytest.approx(0.22) or m["far_otm_put"] == pytest.approx(0.22)


def test_realized_vol_30_positive():
    idx = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-01", periods=60)]
    spot = pd.Series([4000.0 * (1.0 + 0.001 * ((i % 7) - 3)) for i in range(60)], index=idx)
    rv = realized_vol_series(spot, 30)
    assert rv.dropna().shape[0] > 10
    assert float(rv.dropna().iloc[-1]) > 0
    assert math.isfinite(float(rv.dropna().iloc[-1]))
