"""Two-tier HOM risk scaler unit tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from engine.hom.risk_scaler import apply_two_tier_scale, downside_put_leverage, scale_legs


def _short_put_legs(n: float = -10.0, k: float = 4000.0) -> list:
    return [
        {
            "n": n,
            "strike": k,
            "cp": "P",
            "mid": 50.0,
            "iv": 0.25,
            "ttm": 30 / 365,
            "r": 0.02,
            "forward": 4200.0,
        },
        {
            "n": -5.0,
            "strike": 4400.0,
            "cp": "C",
            "mid": 40.0,
            "iv": 0.22,
            "ttm": 30 / 365,
            "r": 0.02,
            "forward": 4200.0,
        },
    ]


def test_downside_put_leverage_counts_short_puts_only():
    legs = _short_put_legs(-10.0, 4000.0)
    lev = downside_put_leverage(legs, multiplier=100.0, strategy_notional=1_000_000.0)
    # 10 * 4000 * 100 / 1e6 = 4.0
    assert lev == pytest.approx(4.0)


def test_scale_below_one_when_caps_breached():
    legs = _short_put_legs(-100.0, 4000.0)  # raw put lev = 40x on 1e6 NAV
    rs = apply_two_tier_scale(
        legs,
        forward=4200.0,
        multiplier=100.0,
        strategy_notional=1_000_000.0,
        put_lev_cap=15.0,
        stress_cap=5.0,
        shock_pct=0.20,
    )
    assert rs.raw_leverage > 15.0
    assert rs.scale < 1.0
    assert rs.scaled is True
    # Tier-1 alone would give 15/40 = 0.375; stress may tighten further
    assert rs.scale <= 15.0 / rs.raw_leverage + 1e-9


def test_scale_legs_multiplies_notionals():
    legs = _short_put_legs(-10.0)
    out = scale_legs(legs, 0.5)
    assert out[0]["n"] == pytest.approx(-5.0)
    assert legs[0]["n"] == pytest.approx(-10.0)  # original untouched


def test_no_scale_when_inside_caps():
    legs = _short_put_legs(-1.0, 4000.0)  # lev = 0.4x
    rs = apply_two_tier_scale(
        legs,
        forward=4200.0,
        multiplier=100.0,
        strategy_notional=1_000_000.0,
        put_lev_cap=15.0,
        stress_cap=5.0,
        shock_pct=0.20,
    )
    assert rs.scale == pytest.approx(1.0)
    assert rs.scaled is False
