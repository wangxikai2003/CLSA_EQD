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

from engine.hom.replicator import HigherOrderMomentReplicator
from engine.hom.strike_filter import filter_moderate_depth, implied_forward_pcp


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
    rep = HigherOrderMomentReplicator.replicate_skew(strip, 0.05)
    left = rep.n_i[strip.strikes < strip.forward]
    right = rep.n_i[strip.strikes > strip.forward]
    assert left.sum() < 0  # short puts
    assert right.sum() > 0  # long calls
    assert np.allclose(rep.n_i, raw * 0.05)
    assert math.isfinite(rep.ivar) and rep.ivar > 0


def test_kurt_weights_ushape_short():
    strip = filter_moderate_depth(_synthetic_chain())
    assert strip is not None
    raw = HigherOrderMomentReplicator.kurt_raw_weights(strip)
    rep = HigherOrderMomentReplicator.replicate_kurt(strip, 0.005)
    assert (rep.n_i <= 1e-12).all()  # short both wings
    assert np.allclose(rep.n_i, raw * 0.005)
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
