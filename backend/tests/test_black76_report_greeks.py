"""Dual-track report Greeks: hedge-pt / cash-1% / pure cash gamma."""
from __future__ import annotations

import math

import pytest

from engine.black76 import (
    aggregate_book_risk_greeks,
    black76_greeks,
    report_greeks,
)
from engine.hedgers.eod_close_hedger import EodCloseDeltaHedger
from engine.hedgers.base_hedger import HedgeContext, OptionLot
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
        spot=F,
    )
    assert rg["hedge_pt_delta"] == pytest.approx(g["delta"] * m)
    assert rg["cash_delta_1pct"] == pytest.approx(g["delta"] * m * F * 0.01)
    assert rg["cash_gamma_1pct_delta"] == pytest.approx(g["gamma"] * m * (F ** 2) * 0.01)
    assert rg["delta"] == pytest.approx(rg["cash_delta_1pct"])
    assert rg["gamma"] == pytest.approx(rg["cash_gamma_1pct_delta"])
    assert rg["vega"] == pytest.approx(g["vega"] / 100.0 * m)
    assert rg["theta"] == pytest.approx(g["theta"] / 365.0 * m)


def test_report_greeks_futures_no_cash_gamma():
    F, m, n = 4000.0, 300.0, 2.0
    rg = report_greeks(
        delta=1.0, gamma=0.0, vega=0.0, theta=0.0, underlier=F, multiplier=m, is_future=True
    )
    assert n * rg["hedge_pt_delta"] == pytest.approx(n * m)
    assert n * rg["cash_delta_1pct"] == pytest.approx(n * m * F * 0.01)
    assert rg["cash_gamma_1pct_delta"] == 0.0
    assert rg["vega"] == 0.0
    assert rg["theta"] == 0.0


def test_basis_dual_track_after_perfect_hedge():
    """S≠F: hedge-pt → 0 after N_fut target; cash-1% keeps basis residual."""
    S, F = 4000.0, 3980.0
    m_opt, m_fut = 100.0, 300.0
    # One short call lot: n=-2, δ_F=0.5, γ_F=0.001
    n, delta, gamma = -2.0, 0.5, 0.001
    opt_pt = n * delta  # -1.0 option-point
    N_fut = -opt_pt * (m_opt / m_fut)  # +1/3 futures

    book = aggregate_book_risk_greeks(
        [
            {
                "n": n,
                "delta": delta,
                "gamma": gamma,
                "vega": 20.0,
                "theta": -365.0,
                "multiplier": m_opt,
                "forward": F,
                "spot": S,
                "is_future": False,
            },
            {
                "n": N_fut,
                "delta": 1.0,
                "gamma": 0.0,
                "vega": 0.0,
                "theta": 0.0,
                "multiplier": m_fut,
                "forward": F,
                "spot": None,
                "is_future": True,
            },
        ]
    )
    assert book["net_hedge_pt_delta"] == pytest.approx(0.0, abs=1e-9)
    # Basis cash: opt_cash_∂PV/∂F * 0.01 * (S - F)
    opt_cash_df = n * delta * m_opt  # -100
    expect_cash = opt_cash_df * 0.01 * (S - F)  # -100 * 0.01 * 20 = -20
    # Equivalent full formula:
    expect_full = (opt_cash_df * S + N_fut * m_fut * F) * 0.01
    assert book["net_cash_delta_1pct"] == pytest.approx(expect_cash)
    assert book["net_cash_delta_1pct"] == pytest.approx(expect_full)
    expect_g = n * gamma * m_opt * (F ** 2) * 0.01
    assert book["cash_gamma_1pct_delta"] == pytest.approx(expect_g)
    assert book["cash_gamma_1pct_pnl"] == pytest.approx(0.5 * expect_g * 0.01)


def test_ledger_eod_greeks_dollar_delta_on_f():
    """Ledger eod_delta = dollar Δ on F (δ·m·F·0.01); after flat hedge ≈ 0 even if S≠F."""
    ticker = "IO2401-C-4000.CFE"
    fut = "IF2401.CFE"
    M_opt, M_fut = 100.0, 300.0
    S, F = 4000.0, 3980.0
    n_opt, delta, gamma = -2.0, 0.5, 0.001
    N_fut = -(n_opt * delta) * (M_opt / M_fut)
    days = [
        {
            "trade_date": "2024-01-02",
            "spot": S,
            "prev": [],
            "trades": [
                {
                    "ticker": ticker,
                    "asset_type": "OPTION",
                    "leg_role": "SHORT_LEG",
                    "action_type": "OPEN_NEW_VINTAGE",
                    "vintage_id": "v1",
                    "qty": n_opt,
                    "trade_price": 80.0,
                    "multiplier": M_opt,
                    "strike": 4000.0,
                    "cp": "C",
                    "expiry": "2024-01-19",
                },
                {
                    "ticker": fut,
                    "asset_type": "FUTURE",
                    "leg_role": "HEDGE_FUT",
                    "action_type": "EOD_DELTA_HEDGE",
                    "qty": N_fut,
                    "trade_price": F,
                    "multiplier": M_fut,
                },
            ],
            "marks": {
                ticker: {
                    "close": 80.0,
                    "forward": F,
                    "delta": delta,
                    "gamma": gamma,
                    "vega": 20.0,
                    "theta": -365.0,
                    "asset_type": "OPTION",
                    "multiplier": M_opt,
                },
                fut: {
                    "close": F,
                    "forward": F,
                    "delta": 1.0,
                    "gamma": 0.0,
                    "vega": 0.0,
                    "theta": 0.0,
                    "asset_type": "FUTURE",
                    "multiplier": M_fut,
                },
            },
        }
    ]
    ledger, _ = build_position_ledger(days)
    assert len(ledger) == 2
    hedge_pt = float(ledger["eod_hedge_pt_delta"].sum())
    dollar_delta = float(ledger["eod_delta"].sum())
    cash_g = float(ledger["eod_gamma"].sum())
    assert hedge_pt == pytest.approx(0.0, abs=1e-9)
    # Dollar Δ = n·δ·m·F (no ÷100); flattens with hedge-pt even if S≠F.
    assert dollar_delta == pytest.approx(0.0, abs=1e-6)
    opt_row = ledger[ledger["ticker"] == ticker].iloc[0]
    assert float(opt_row["eod_delta"]) == pytest.approx(
        float(opt_row["eod_hedge_pt_delta"]) * F, abs=1e-6
    )
    assert cash_g == pytest.approx(n_opt * gamma * M_opt * (F ** 2) * 0.01)
    assert float(ledger["eod_vega"].sum()) == pytest.approx(n_opt * 20.0 / 100.0 * M_opt)
    assert float(ledger["eod_theta"].sum()) == pytest.approx(n_opt * (-365.0) / 365.0 * M_opt)


def test_hedger_flattens_futures_when_options_gone():
    hedger = EodCloseDeltaHedger(m_opt=100.0, m_fut=300.0, long_delta_threshold=0.0)
    ctx = HedgeContext(
        timestamp="2024-01-19",
        active_lots=[],
        current_futures_positions={"IF_short": 2.5, "IF_long": -1.0},
        market_state={"spot": 4000.0},
        params={"long_delta_threshold": 0.0},
    )
    dec = hedger.compute_eod_hedge(ctx)
    assert dec.target_futures_positions["IF_short"] == 0.0
    assert dec.target_futures_positions["IF_long"] == 0.0
    assert dec.hedge_reason == "options_flat_flatten_fut"
    assert dec.net_hedge_pt_delta == 0.0


def test_hedger_thr_zero_flattens_orphan_long_futures():
    """thr=0 with only short options: IF_long must go to 0 (no band hold)."""
    hedger = EodCloseDeltaHedger(m_opt=100.0, m_fut=300.0, long_delta_threshold=0.0)
    lot = OptionLot(
        wind_code="IO2401-C-4000.CFE",
        expiry="2024-01-19",
        strike=4000.0,
        cp="C",
        n=-2.0,
        delta=0.5,
        gamma=0.001,
        vega=10.0,
        theta=-100.0,
        mid=80.0,
        iv=0.2,
        ttm=0.08,
        forward=3980.0,
        leg="short",
        vintage_id="v1",
    )
    ctx = HedgeContext(
        timestamp="2024-01-02",
        active_lots=[lot],
        current_futures_positions={"IF_short": 0.0, "IF_long": 1.5},
        market_state={},
        params={"long_delta_threshold": 0.0},
    )
    dec = hedger.compute_eod_hedge(ctx)
    assert dec.target_futures_positions["IF_long"] == pytest.approx(0.0)
    assert abs(dec.net_hedge_pt_delta) < 1e-9


def test_hedger_short_flat_converges_pt_delta():
    hedger = EodCloseDeltaHedger(m_opt=100.0, m_fut=300.0, long_delta_threshold=0.0)
    lot = OptionLot(
        wind_code="IO2401-C-4000.CFE",
        expiry="2024-01-19",
        strike=4000.0,
        cp="C",
        n=-2.0,
        delta=0.5,
        gamma=0.001,
        vega=10.0,
        theta=-100.0,
        mid=80.0,
        iv=0.2,
        ttm=0.08,
        forward=3980.0,
        leg="short",
        vintage_id="v1",
    )
    ctx = HedgeContext(
        timestamp="2024-01-02",
        active_lots=[lot],
        current_futures_positions={"IF_short": 0.0, "IF_long": 0.0},
        market_state={},
        params={"long_delta_threshold": 0.0},
    )
    dec = hedger.compute_eod_hedge(ctx)
    assert dec.target_futures_positions["IF_short"] == pytest.approx(1.0 / 3.0)
    assert abs(dec.net_hedge_pt_delta) < 1e-9


def test_hedger_dollar_delta_uses_option_forward_when_f_differs():
    hedger = EodCloseDeltaHedger(m_opt=100.0, m_fut=300.0, long_delta_threshold=0.0)
    apr = OptionLot(
        wind_code="IO2604-C-4500.CFE",
        expiry="2026-04-17",
        strike=4500.0,
        cp="C",
        n=-10.0,
        delta=0.5,
        gamma=0.0,
        vega=0.0,
        theta=0.0,
        mid=10.0,
        iv=0.2,
        ttm=0.05,
        forward=4629.0,
        leg="short",
        vintage_id="v1",
    )
    may = OptionLot(
        wind_code="IO2605-C-4700.CFE",
        expiry="2026-05-15",
        strike=4700.0,
        cp="C",
        n=-2.0,
        delta=0.4,
        gamma=0.0,
        vega=0.0,
        theta=0.0,
        mid=10.0,
        iv=0.2,
        ttm=0.1,
        forward=4608.8,
        leg="short",
        vintage_id="v2",
    )
    ctx = HedgeContext(
        timestamp="2026-04-13",
        active_lots=[apr, may],
        current_futures_positions={"IF_short": 0.0, "IF_long": 0.0},
        market_state={"fut_px": 4629.0},
        params={"long_delta_threshold": 0.0},
    )
    dec = hedger.compute_eod_hedge(ctx)
    opt_dollar = apr.n * apr.delta * 100.0 * apr.forward + may.n * may.delta * 100.0 * may.forward
    fut_dollar = dec.target_futures_positions["IF_short"] * 300.0 * 4629.0
    assert opt_dollar + fut_dollar == pytest.approx(0.0, abs=1e-6)


def test_black76_raw_still_finite():
    g = black76_greeks(4000, 4000, 0.1, 0.2, 0.02, "P")
    assert math.isfinite(g["delta"])
    assert g["delta"] < 0
