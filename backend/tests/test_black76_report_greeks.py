"""Report-convention Greeks: 1% underlier / 1 vol-pt / 1D."""
from __future__ import annotations

import math

import pytest

from engine.black76 import black76_greeks, report_greeks
from engine.ledger_aggregator import build_position_ledger


def test_report_greeks_option_atm_shapes():
    F, K, t, sig, r = 4000.0, 4000.0, 30 / 365, 0.20, 0.02
    g = black76_greeks(F, K, t, sig, r, "C")
    m = 100.0
    rg = report_greeks(
        delta=g["delta"],
        gamma=g["gamma"],
        vega=g["vega"],
        theta=g["theta"],
        underlier=F,
        multiplier=m,
    )
    bump = 0.01 * F
    assert rg["delta"] == pytest.approx(g["delta"] * m * bump)
    # ±1% gamma cash PnL = ½ · (γ·m) · bump²
    assert rg["gamma"] == pytest.approx(0.5 * g["gamma"] * m * bump * bump)
    assert rg["vega"] == pytest.approx(g["vega"] / 100.0 * m)
    assert rg["theta"] == pytest.approx(g["theta"] / 365.0 * m)


def test_report_greeks_futures_one_percent():
    F, m, n = 4000.0, 300.0, 2.0
    rg = report_greeks(delta=1.0, gamma=0.0, vega=0.0, theta=0.0, underlier=F, multiplier=m)
    assert n * rg["delta"] == pytest.approx(2 * 300 * 40.0)
    # Futures have zero BS gamma → zero ±1% gamma PnL
    assert n * rg["gamma"] == pytest.approx(0.0)
    assert rg["vega"] == 0.0
    assert rg["theta"] == 0.0


def test_ledger_eod_greeks_use_report_convention():
    ticker = "IO2401-C-4000.CFE"
    M = 100.0
    days = [
        {
            "trade_date": "2024-01-02",
            "spot": 4000.0,
            "prev": [],
            "trades": [
                {
                    "ticker": ticker,
                    "asset_type": "OPTION",
                    "leg_role": "SHORT_LEG",
                    "action_type": "OPEN_NEW_VINTAGE",
                    "vintage_id": "v1",
                    "qty": -2.0,
                    "trade_price": 80.0,
                    "multiplier": M,
                    "strike": 4000.0,
                    "cp": "C",
                    "expiry": "2024-01-19",
                }
            ],
            "marks": {
                ticker: {
                    "close": 80.0,
                    "delta": 0.5,
                    "gamma": 0.001,
                    "vega": 20.0,
                    "theta": -365.0,
                    "asset_type": "OPTION",
                    "multiplier": M,
                }
            },
        }
    ]
    ledger, _ = build_position_ledger(days)
    row = ledger.iloc[0]
    bump = 0.01 * 4000.0
    assert float(row["eod_delta"]) == pytest.approx(-4000.0)
    # qty × ½ × γ × M × bump²
    expect_g = -2.0 * 0.5 * 0.001 * 100.0 * bump * bump
    assert float(row["eod_gamma"]) == pytest.approx(expect_g)
    assert float(row["eod_vega"]) == pytest.approx(-40.0)
    assert float(row["eod_theta"]) == pytest.approx(200.0)


def test_black76_raw_still_finite():
    g = black76_greeks(4000, 4000, 0.1, 0.2, 0.02, "P")
    assert math.isfinite(g["delta"])
    assert g["delta"] < 0
