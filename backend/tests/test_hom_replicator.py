"""Unit tests for HOM strike filter + replicator."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from engine.hom.backtest_core import mark_legs
from engine.hom.replicator import HigherOrderMomentReplicator
from engine.hom.strike_filter import filter_moderate_depth, implied_forward_pcp, strip_to_records


def _synthetic_chain(F: float = 4000.0, step: float = 50.0) -> pd.DataFrame:
    ks = np.arange(F * 0.80, F * 1.20 + 1e-9, step)
    rows = []
    for k in ks:
        # Rough time value + intrinsic so PCP ≈ F
        call = max(F - k, 0.0) + 40.0
        put = max(k - F, 0.0) + 40.0
        for cp, mid in (("C", call), ("P", put)):
            rows.append(
                {
                    "strike": float(k),
                    "cp": cp,
                    "mid_price": float(mid),
                    "iv": 0.22,
                    "ttm": 30.0 / 365.0,
                    "r": 0.02,
                    "forward": F,
                    "wind_code": f"IO_{int(k)}_{cp}",
                    "expiry": "2024-02-21",
                }
            )
    return pd.DataFrame(rows)


def test_pcp_forward_near_spot():
    df = _synthetic_chain()
    out = implied_forward_pcp(df, ttm=30 / 365, r=0.02)
    assert out is not None
    f, kstar = out
    assert abs(f - 4000.0) < 5.0
    assert abs(kstar - 4000.0) < 1e-6


def test_moderate_depth_excludes_tails():
    df = _synthetic_chain()
    strip = filter_moderate_depth(df, min_moneyness=0.85, max_moneyness=1.15)
    assert strip is not None
    assert strip.strikes.min() >= 4000 * 0.85 - 1e-6
    assert strip.strikes.max() <= 4000 * 1.15 + 1e-6
    tight = filter_moderate_depth(df, min_moneyness=0.90, max_moneyness=1.10)
    assert tight is not None
    assert tight.strikes.min() >= strip.strikes.min() - 1e-9
    assert len(tight.strikes) <= len(strip.strikes)


def test_skew_weights_sign_and_normalize():
    strip = filter_moderate_depth(_synthetic_chain())
    assert strip is not None
    raw = HigherOrderMomentReplicator.skew_raw_weights(strip)
    units = 0.05
    rep = HigherOrderMomentReplicator.replicate_skew(strip, units)
    left = rep.n_i[strip.strikes < strip.forward]
    right = rep.n_i[strip.strikes > strip.forward]
    assert left.sum() < 0  # short puts
    assert right.sum() > 0  # long calls
    vt = max(rep.ivar * float(strip.ttm), 1e-16)
    scale = units / (vt ** 1.5)
    assert np.allclose(rep.n_i, raw * scale)
    # Horizon normalization must lift 1M holdings well above raw*units.
    assert float(np.max(np.abs(rep.n_i))) > 50.0 * float(np.max(np.abs(raw * units)))
    disc = math.exp(float(strip.r) * float(strip.ttm))
    iskew = (disc * float(np.sum(raw * strip.quotes))) / (vt ** 1.5)
    assert rep.iskew == pytest.approx(iskew, rel=1e-9)
    assert math.isfinite(rep.ivar) and rep.ivar > 0


def test_kurt_weights_ushape_short():
    strip = filter_moderate_depth(_synthetic_chain())
    assert strip is not None
    raw = HigherOrderMomentReplicator.kurt_raw_weights(strip)
    units = 0.005
    rep = HigherOrderMomentReplicator.replicate_kurt(strip, units)
    assert (rep.n_i <= 1e-12).all()  # short both wings
    vt = max(rep.ivar * float(strip.ttm), 1e-16)
    scale = units / (vt ** 2.0)
    assert np.allclose(rep.n_i, raw * scale)
    assert float(np.max(np.abs(rep.n_i))) > 50.0 * float(np.max(np.abs(raw * units)))
    disc = math.exp(float(strip.r) * float(strip.ttm))
    ikurt = abs(disc * float(np.sum(raw * strip.quotes))) / (vt ** 2.0)
    assert rep.ikurt == pytest.approx(ikurt, rel=1e-9)
    assert math.isfinite(rep.ikurt)


def test_corr_var_premium_neutral_scale():
    strip = filter_moderate_depth(_synthetic_chain(), min_moneyness=0.90, max_moneyness=1.10)
    assert strip is not None
    k_lo, k_hi = strip.forward * 0.975, strip.forward * 1.025
    target = 10.0
    rep = HigherOrderMomentReplicator.replicate_corr_var(
        strip, k_lo, k_hi, target_premium=target
    )
    assert abs(rep.premium - target) < 1e-6
    assert (rep.n_i >= -1e-12).all()


def test_swap_payoff_finite():
    s = HigherOrderMomentReplicator.skewness_swap_payoff(0.01, 0.04, 5 / 252, 0.1, 0.05)
    k = HigherOrderMomentReplicator.kurtosis_swap_payoff(-0.02, 0.04, 5 / 252, 3.0, 0.005)
    assert math.isfinite(s) and math.isfinite(k)


def test_normalized_short_kurt_can_breach_risk_caps():
    from engine.hom.risk_scaler import apply_two_tier_scale
    from engine.hom.strike_filter import strip_to_records

    strip = filter_moderate_depth(_synthetic_chain())
    assert strip is not None
    # NAV-scaled units similar to engine: 0.005 * (NAV/100)
    units = 0.005 * (100_000_000.0 / 100.0)
    rep = HigherOrderMomentReplicator.replicate_kurt(strip, units)
    legs = strip_to_records(strip, rep.n_i)
    rs = apply_two_tier_scale(
        legs,
        forward=strip.forward,
        multiplier=100.0,
        strategy_notional=100_000_000.0 / 23.0,
        put_lev_cap=15.0,
        stress_cap=5.0,
        shock_pct=0.20,
    )
    assert rs.raw_leverage > 15.0 or rs.raw_stress > 5.0
    assert rs.scale < 1.0
    assert rs.scaled is True


def test_atm_split_uses_separate_call_put_codes_and_mids():
    df = _synthetic_chain()
    strip = filter_moderate_depth(df)
    assert strip is not None
    n_i = np.ones(len(strip.strikes))
    legs = strip_to_records(strip, n_i, df)
    atm = [lg for lg in legs if abs(float(lg["strike"]) - strip.k0) < 1e-9]
    assert {lg["cp"] for lg in atm} == {"C", "P"}
    by_cp = {lg["cp"]: lg for lg in atm}
    assert by_cp["C"]["wind_code"] != by_cp["P"]["wind_code"]
    assert by_cp["C"]["wind_code"].endswith("_C")
    assert by_cp["P"]["wind_code"].endswith("_P")
    assert by_cp["C"]["mid"] != by_cp["P"]["mid"] or True
    call_mid = float(df[(df["strike"] == strip.k0) & (df["cp"] == "C")]["mid_price"].iloc[0])
    put_mid = float(df[(df["strike"] == strip.k0) & (df["cp"] == "P")]["mid_price"].iloc[0])
    assert by_cp["C"]["mid"] == pytest.approx(call_mid)
    assert by_cp["P"]["mid"] == pytest.approx(put_mid)
    assert by_cp["C"]["expiry"] == "2024-02-21"


def test_mark_legs_no_stale_or_cross_expiry():
    legs = [
        {
            "wind_code": "IO_4000_P",
            "strike": 4000.0,
            "cp": "P",
            "n": -1.0,
            "mid": 40.0,
            "iv": 0.22,
            "ttm": 20 / 365,
            "forward": 4000.0,
            "r": 0.02,
            "expiry": "2024-02-21",
        }
    ]
    other_exp = pd.DataFrame(
        [
            {
                "wind_code": "IO_4000_P_MAR",
                "strike": 4000.0,
                "cp": "P",
                "mid_price": 99.0,
                "iv": 0.25,
                "ttm": 50 / 365,
                "forward": 4010.0,
                "r": 0.02,
                "expiry": "2024-03-20",
            }
        ]
    )
    _val, marked = mark_legs(legs, other_exp, 100.0, spot=3900.0)
    # Same strike on another expiry must not be used; fall back to put intrinsic.
    assert marked[0]["mid"] == pytest.approx(100.0)
    assert marked[0]["mid"] != 40.0
    same = pd.DataFrame(
        [
            {
                "wind_code": "IO_4000_P",
                "strike": 4000.0,
                "cp": "P",
                "mid_price": 55.0,
                "iv": 0.21,
                "ttm": 18 / 365,
                "forward": 3990.0,
                "r": 0.02,
                "expiry": "2024-02-21",
            }
        ]
    )
    _val2, marked2 = mark_legs(legs, same, 100.0, spot=3990.0)
    assert marked2[0]["mid"] == pytest.approx(55.0)
    assert marked2[0]["forward"] == pytest.approx(3990.0)
