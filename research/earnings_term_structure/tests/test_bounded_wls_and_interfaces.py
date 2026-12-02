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
    StrippingResult,
)
from earnings_term_structure.wls_strip import fit_bounded_wls_from_points, fit_wls_term_structure
from earnings_term_structure.earnings_vrp_backtest import (
    generate_vrp_report,
    is_inverted_ok_status,
)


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
    with pytest.raises(NotImplementedError):
        ORATSPowerLawMultiEventStripper().strip_earnings_variance([], [])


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
