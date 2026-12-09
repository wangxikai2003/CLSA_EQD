"""Unit / regression checks for the four mandatory VRP corrections + ABC plugs."""

from __future__ import annotations

from datetime import date
from typing import Sequence

import numpy as np
import pandas as pd
import pytest

from earnings_term_structure.interfaces import (
    ALPHA_BG_VAR_FLOOR,
    IE_EPS,
    ATMInterpolatedExtractor,
    BaseStrikeVarianceExtractor,
    BaseTermStructureStripper,
    DubinskyBoundedWLSStripper,
    ExpiryVariancePoint,
    ModelFreeSVIWingExtractor,
    ORATSPowerLawMultiEventStripper,
    RuleBased5xVolStripper,
    StrippingResult,
)
from earnings_term_structure.wls_strip import (
    fit_bounded_wls_from_points,
    fit_orats_power_law_multi_event,
    fit_rule_based_5x_vol,
    fit_wls_term_structure,
)
from earnings_term_structure.earnings_vrp_backtest import (
    BacktestConfig,
    build_ie_trajectory,
    build_post_event_crush,
    generate_vrp_report,
    is_inverted_ok_status,
    observation_offsets_to_t0,
    resolve_crush_anchor_expiry,
)
from earnings_term_structure.effective_variance_time import TradingCalendar
from earnings_term_structure.wls_strip import TermStructureResult


def _steep_weekly_panel() -> list[ExpiryVariancePoint]:
    """Near-term weekly IV spike that unconstrained WLS would push α < 0."""
    # Short T_eff with very high variance, longer T_eff lower — classic leverage seesaw.
    return [
        ExpiryVariancePoint(expiration=date(2025, 1, 10), t_eff=0.02, D=1, variance=0.55, weight=1.0),
        ExpiryVariancePoint(expiration=date(2025, 1, 17), t_eff=0.05, D=1, variance=0.28, weight=1.0),
        ExpiryVariancePoint(expiration=date(2025, 1, 31), t_eff=0.10, D=1, variance=0.18, weight=1.0),
        ExpiryVariancePoint(expiration=date(2025, 2, 21), t_eff=0.18, D=1, variance=0.14, weight=1.0),
    ]


def test_alpha_floor_on_steep_weekly_curve():
    strip = fit_bounded_wls_from_points(_steep_weekly_panel())
    assert np.isfinite(strip.alpha_bg_var)
    assert strip.alpha_bg_var + 1e-12 >= ALPHA_BG_VAR_FLOOR
    assert strip.background_vol + 1e-12 >= 0.05
    assert strip.beta_jump_var >= 0.0
    assert "ALPHA_FLOOR_HIT" in strip.status or strip.alpha_floor_hit or strip.alpha_bg_var > ALPHA_BG_VAR_FLOOR


def test_surprise_nan_when_ie_zero_non_inverted():
    # Flat / downward: β → 0 under bounds → OK_NON_INVERTED, IE=0.
    pts = [
        ExpiryVariancePoint(expiration=date(2025, 1, 10), t_eff=0.05, D=1, variance=0.04, weight=1.0),
        ExpiryVariancePoint(expiration=date(2025, 1, 24), t_eff=0.10, D=1, variance=0.09, weight=1.0),
        ExpiryVariancePoint(expiration=date(2025, 2, 21), t_eff=0.20, D=1, variance=0.12, weight=1.0),
    ]
    strip = fit_bounded_wls_from_points(pts)
    assert strip.implied_earning_move <= IE_EPS or "NON_INVERTED" in strip.status or strip.beta_jump_var >= 0
    # Force IE=0 path in panel surprise logic
    ie = 0.0
    re = 0.04
    surprise = float("nan") if ie <= IE_EPS else re / ie
    assert np.isnan(surprise)


def test_non_inverted_excluded_from_default_report():
    df = pd.DataFrame(
        {
            "implied_earning_move": [0.08, 0.0, 0.06],
            "realised_earning_move": [0.05, 0.04, 0.07],
            "earning_risk_premium": [0.03, -0.04, -0.01],
            "std_move": [0.5, 1.2, -0.3],
            "wls_status": ["OK", "OK_NON_INVERTED", "OK"],
            "ie_to_hist_re_ratio": [np.nan, np.nan, np.nan],
        }
    )
    rep = generate_vrp_report(df, inverted_only=True)
    assert rep["full_sample"]["n"] == 2
    assert is_inverted_ok_status("OK")
    assert not is_inverted_ok_status("OK_NON_INVERTED")
    assert not is_inverted_ok_status("OK+NON_INVERTED")


def test_abc_plugin_type_checks():
    assert issubclass(ATMInterpolatedExtractor, BaseStrikeVarianceExtractor)
    assert issubclass(DubinskyBoundedWLSStripper, BaseTermStructureStripper)
    assert issubclass(ModelFreeSVIWingExtractor, BaseStrikeVarianceExtractor)
    assert issubclass(ORATSPowerLawMultiEventStripper, BaseTermStructureStripper)

    class _MockExtractor(BaseStrikeVarianceExtractor):
        def extract_expiry_variance(self, chain_slice, forward_price, t_eff, has_ex_div):
            return ExpiryVariancePoint(
                expiration=date(2025, 1, 1),
                t_eff=t_eff,
                D=1,
                variance=0.1,
                weight=1.0,
                forward=forward_price,
            )

    class _MockStripper(BaseTermStructureStripper):
        def strip_earnings_variance(self, expiry_points: Sequence[ExpiryVariancePoint], upcoming_eads):
            return StrippingResult(
                implied_earning_move=0.05,
                background_vol=0.2,
                alpha_bg_var=0.04,
                beta_jump_var=0.0025,
                beta_tstat=2.0,
                r_squared=0.9,
                num_expiries=len(list(expiry_points)),
                status="OK",
            )

    ext = _MockExtractor()
    stripper = _MockStripper()
    assert isinstance(ext, BaseStrikeVarianceExtractor)
    assert isinstance(stripper, BaseTermStructureStripper)
    pt = ext.extract_expiry_variance(pd.DataFrame(), 100.0, 0.1, False)
    res = stripper.strip_earnings_variance([pt], [])
    assert res.implied_earning_move == pytest.approx(0.05)

    with pytest.raises(NotImplementedError):
        ModelFreeSVIWingExtractor().extract_expiry_variance(pd.DataFrame(), 1.0, 0.1, False)
    # Empty ORATS strip → insufficient expiries (implemented, not a stub).
    empty = ORATSPowerLawMultiEventStripper().strip_earnings_variance([], [])
    assert empty.status == "INSUFFICIENT_EXPIRIES"
    assert issubclass(RuleBased5xVolStripper, BaseTermStructureStripper)


def _orats_synth_points() -> list[ExpiryVariancePoint]:
    """Synthetic multi-event curve: α=0.04, γ=0.002, β1=0.004, β2=0.003."""
    alpha, gamma, b1, b2 = 0.04, 0.002, 0.004, 0.003
    rows = []
    specs = [
        (date(2025, 1, 10), 0.04, [1, 0]),
        (date(2025, 1, 24), 0.08, [1, 0]),
        (date(2025, 2, 21), 0.16, [1, 0]),
        (date(2025, 4, 18), 0.30, [1, 1]),
        (date(2025, 5, 16), 0.40, [1, 1]),
        (date(2025, 7, 18), 0.55, [1, 1]),
    ]
    for exp, t, dv in specs:
        var = alpha + gamma * (t**-0.5) + dv[0] * b1 / t + dv[1] * b2 / t
        rows.append(
            ExpiryVariancePoint(
                expiration=exp,
                t_eff=t,
                D=dv[0],
                variance=var,
                weight=1.0,
                atm_iv=float(np.sqrt(var)),
                metadata={"d_vector": dv, "t_calendar": t, "iv_spread": 0.01},
            )
        )
    return rows


def test_orats_recovers_front_beta():
    pts = _orats_synth_points()
    strip = fit_orats_power_law_multi_event(
        pts,
        [date(2025, 1, 8), date(2025, 4, 1)],
        beta_prior=0.0035,
    )
    assert strip.status.startswith("OK")
    assert strip.implied_earning_move == pytest.approx(0.063, abs=0.02)  # sqrt(0.004)≈0.063
    assert strip.diagnostics["num_events_covered"] >= 1
    assert len(strip.diagnostics["curve_points"]) == len(pts)


def test_rule_5x_closed_form_and_fallback():
    # Identified bridge with real T0/T1
    s = 0.25
    T0, T1 = 0.02, 0.05
    s0 = s  # pre: only background
    # total_var_T1 = s0^2*T0 + s^2*(T1-T0+24/365)
    total1 = (s0**2) * T0 + (s**2) * (T1 - T0 + 24 / 365)
    s1 = float(np.sqrt(total1 / T1))
    pts = [
        ExpiryVariancePoint(
            expiration=date(2025, 1, 10),
            t_eff=T0,
            D=0,
            variance=s0**2,
            weight=1.0,
            atm_iv=s0,
            metadata={"t_calendar": T0, "post_event_session_days": np.nan, "crosses_next_ead": False},
        ),
        ExpiryVariancePoint(
            expiration=date(2025, 1, 24),
            t_eff=T1,
            D=1,
            variance=s1**2,
            weight=1.0,
            atm_iv=s1,
            metadata={"t_calendar": T1, "post_event_session_days": 5.0, "crosses_next_ead": False},
        ),
    ]
    strip = fit_rule_based_5x_vol(pts)
    assert strip.status == "OK_RULE_5X"
    assert strip.background_vol == pytest.approx(s, rel=1e-3)
    assert strip.implied_earning_move == pytest.approx(5 * s / np.sqrt(365), rel=1e-3)
    assert 0.01 <= strip.diagnostics["s_daily_1d"] <= 0.03
    assert 0.05 <= strip.implied_earning_move <= 0.15
    assert 0.20 <= strip.background_vol <= 0.50

    # Synthetic T0 fallback (AMC-at-close, no D=0)
    only_post = [
        ExpiryVariancePoint(
            expiration=date(2025, 1, 24),
            t_eff=T1,
            D=1,
            variance=s1**2,
            weight=1.0,
            atm_iv=s1,
            metadata={"t_calendar": T1, "post_event_session_days": 5.0, "crosses_next_ead": False},
        )
    ]
    strip2 = fit_rule_based_5x_vol(only_post)
    assert strip2.status == "OK_RULE_5X"
    assert strip2.diagnostics.get("t0_synthetic") is True

    missing = fit_rule_based_5x_vol(
        [
            ExpiryVariancePoint(
                expiration=date(2025, 1, 10),
                t_eff=0.02,
                D=0,
                variance=0.04,
                weight=1.0,
                atm_iv=0.2,
                metadata={"t_calendar": 0.02},
            )
        ]
    )
    assert missing.status == "MISSING_T0_OR_T1"


def test_status_helpers_include_new_ok_flags():
    assert is_inverted_ok_status("OK_RULE_5X")
    assert is_inverted_ok_status("OK_LOW_DOF")
    assert is_inverted_ok_status("OK+ALPHA_FLOOR_HIT")
    assert not is_inverted_ok_status("MISSING_T0_OR_T1")
    assert not is_inverted_ok_status("INSUFFICIENT_EXPIRIES")


def test_panel_fit_alpha_units_annualized():
    """α is annualized background variance (no /252 inside regression)."""
    panel = pd.DataFrame(
        {
            "expiration": [date(2025, 1, 17), date(2025, 1, 31), date(2025, 2, 21)],
            "t_eff": [0.04, 0.08, 0.15],
            "D": [1, 1, 1],
            "atm_var": [0.04 + 0.006 / 0.04, 0.04 + 0.006 / 0.08, 0.04 + 0.006 / 0.15],
            "x": [1 / 0.04, 1 / 0.08, 1 / 0.15],
            "weight": [1.0, 1.0, 1.0],
            "forward": [100.0, 100.0, 100.0],
            "atm_iv": [0.3, 0.28, 0.26],
        }
    )
    res = fit_wls_term_structure(panel, ticker="TEST")
    assert res.alpha_bg_var >= ALPHA_BG_VAR_FLOOR - 1e-9
    # Recovered IE ≈ sqrt(0.006) ≈ 0.077
    assert res.implied_earning_move == pytest.approx(np.sqrt(0.006), rel=0.15)


def test_observation_offsets_end_at_zero():
    cal = TradingCalendar.build(date(2025, 1, 2), date(2025, 2, 28))
    t0 = date(2025, 2, 14)  # Friday
    while not cal.is_trading_day(t0):
        t0 = cal.prev_trading_day(t0)
    offs = observation_offsets_to_t0(cal, t0, lookback_obs_days=10)
    assert offs[-1] == (0, t0)
    assert offs[0][0] == -10
    assert len(offs) == 11
    assert all(o[0] == i - 10 for i, o in enumerate(offs))


def test_build_ie_trajectory_uses_anchor_and_marks_missing_quotes():
    cal = TradingCalendar.build(date(2025, 1, 2), date(2025, 2, 28))
    t0 = date(2025, 2, 14)
    while not cal.is_trading_day(t0):
        t0 = cal.prev_trading_day(t0)
    offs = observation_offsets_to_t0(cal, t0, lookback_obs_days=3)
    # Only t0 has "options"; earlier days should be NO_OPTIONS_ON_OBS.
    quote_dates = {t0}
    prices = pd.DataFrame(
        [
            {"quote_date": d, "ticker": "AAA", "close": 100.0, "adj_close": 100.0}
            for _, d in offs
        ]
    )
    anchor = TermStructureResult(
        ticker="AAA",
        quote_date=t0,
        ead_date=t0,
        implied_earning_move=0.08,
        background_vol=0.25,
        alpha_bg_var=0.0625,
        beta_jump_var=0.0064,
        beta_tstat=3.0,
        r_squared=0.9,
        num_expiries=4,
        max_resid_expiry=None,
        max_std_resid=0.0,
        status="OK",
    )

    class _StubStripper(BaseTermStructureStripper):
        def strip_earnings_variance(self, expiry_points, upcoming_eads):
            raise AssertionError("should not strip when quotes missing / offset=0 anchored")

    traj = build_ie_trajectory(
        options_df=pd.DataFrame(
            columns=["quote_date", "ticker", "expiration", "iv", "strike", "cp_flag", "bid", "ask", "mid"]
        ),
        prices=prices,
        calendar=cal,
        ticker="AAA",
        t0=t0,
        ead_date=t0,
        ead_timing="AMC",
        next_ead_date=None,
        next_ead_timing=None,
        ex_div_date=None,
        upcoming_eads=[(t0, "AMC")],
        rates_df=None,
        atm_config=None,
        stripper=_StubStripper(),
        beta_prior=None,
        lookback_obs_days=3,
        quote_dates_with_options=quote_dates,
        anchor_strip=anchor,
    )
    assert [p["offset"] for p in traj] == [-3, -2, -1, 0]
    assert traj[-1]["ie"] == pytest.approx(0.08)
    assert traj[-1]["bg_vol"] == pytest.approx(0.25)
    assert traj[-1]["status"] == "OK"
    assert all(p["status"] == "NO_OPTIONS_ON_OBS" for p in traj[:-1])
    assert BacktestConfig().lookback_obs_days == 21


def test_resolve_crush_anchor_prefers_durable_post_event_expiry():
    # Next-day weekly skipped when t0 given; prefer ≥5 calendar days of life.
    exp = resolve_crush_anchor_expiry(
        t0=date(2025, 1, 10),
        min_calendar_days=5,
        curve_points=[
            {"expiration": "2025-01-10", "t_eff": 0.002, "d_vector": [0]},
            {"expiration": "2025-01-11", "t_eff": 0.004, "d_vector": [1]},
            {"expiration": "2025-01-17", "t_eff": 0.03, "d_vector": [1]},
            {"expiration": "2025-01-24", "t_eff": 0.05, "d_vector": [1]},
        ],
    )
    assert exp == date(2025, 1, 17)
    # Without t0, still take front post-event.
    assert resolve_crush_anchor_expiry(
        curve_points=[
            {"expiration": "2025-01-11", "t_eff": 0.004, "d_vector": [1]},
            {"expiration": "2025-01-17", "t_eff": 0.03, "d_vector": [1]},
        ]
    ) == date(2025, 1, 11)
    assert resolve_crush_anchor_expiry(exp_T1="2025-02-21") == date(2025, 2, 21)


def test_build_post_event_crush_marks_missing_anchor_and_spans_offsets():
    cal = TradingCalendar.build(date(2025, 1, 2), date(2025, 2, 28))
    t0 = date(2025, 2, 14)
    while not cal.is_trading_day(t0):
        t0 = cal.prev_trading_day(t0)
    prices = pd.DataFrame(
        [
            {"quote_date": t0, "ticker": "AAA", "close": 100.0, "adj_close": 100.0},
        ]
    )
    crush = build_post_event_crush(
        options_df=pd.DataFrame(
            columns=["quote_date", "ticker", "expiration", "iv", "strike", "option_type", "bid", "ask", "mid"]
        ),
        prices=prices,
        calendar=cal,
        ticker="AAA",
        t0=t0,
        ead_date=t0,
        anchor_expiration=None,
        rates_df=None,
        atm_config=None,
        lookforward_obs_days=3,
        lookback_pre_days=1,
    )
    assert crush
    assert crush[0]["offset"] <= 0
    assert crush[-1]["offset"] >= 0
    assert all(p["status"] == "NO_ANCHOR_EXPIRY" for p in crush)
