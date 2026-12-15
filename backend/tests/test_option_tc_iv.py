"""VST-165: dual-calendar IV, vol-bump TC, forward resolver."""
from __future__ import annotations

import math

import pandas as pd
import pytest

from engine.option_tc_iv import (
    SPEC_FIX_TC,
    black76_price_dual,
    black76_vega_dual,
    discounted_intrinsic,
    implied_forward_pcp,
    invert_iv_newton,
    option_level,
    option_tc_breakdown,
    option_tc_cny,
    option_tc_points,
    resolve_forward,
    vol_bump,
    year_fractions,
)


def test_year_fractions_split():
    t_vol, t_disc = year_fractions(252)
    assert abs(t_vol - 1.0) < 1e-12
    assert abs(t_disc - 252 / 365.0) < 1e-12


def test_vol_bump_floor_and_scale():
    assert vol_bump(0.10) == pytest.approx(0.005)  # max(0.5%, 0.3%)
    assert vol_bump(0.30) == pytest.approx(0.009)  # 3% of 30%


def test_newton_recovers_atm_iv():
    F, K, days, r, cp = 4000.0, 4000.0, 30, 0.02, "C"
    true_iv = 0.22
    level = black76_price_dual(F, K, days, true_iv, r, cp)
    res = invert_iv_newton(level, F, K, days, r, cp)
    assert res.converged
    assert not res.used_prior
    assert res.iv == pytest.approx(true_iv, rel=1e-3, abs=1e-3)


def test_below_intrinsic_uses_prior():
    F, K, days, r, cp = 4000.0, 3500.0, 10, 0.02, "C"
    disc = discounted_intrinsic(F, K, days, r, cp)
    level = disc * 0.5  # strictly below discounted intrinsic
    res = invert_iv_newton(level, F, K, days, r, cp, prior_iv=0.25)
    assert res.used_prior
    assert res.iv == pytest.approx(0.25)


def test_below_intrinsic_no_prior():
    F, K, days, r, cp = 4000.0, 3500.0, 10, 0.02, "C"
    disc = discounted_intrinsic(F, K, days, r, cp)
    res = invert_iv_newton(disc * 0.5, F, K, days, r, cp, prior_iv=None)
    assert res.iv is None
    assert res.reason == "below_intrinsic_no_prior"


def test_buy_sell_tc_symmetric_signs():
    F, K, days, r, cp = 4000.0, 4000.0, 45, 0.02, "C"
    iv = 0.20
    level = black76_price_dual(F, K, days, iv, r, cp)
    buy = option_tc_points(
        side="buy", level=level, iv=iv, F=F, K=K, days=days, r=r, cp=cp, fix_tc=SPEC_FIX_TC
    )
    sell = option_tc_points(
        side="sell", level=level, iv=iv, F=F, K=K, days=days, r=r, cp=cp, fix_tc=SPEC_FIX_TC
    )
    assert buy >= SPEC_FIX_TC - 1e-9
    assert sell >= SPEC_FIX_TC - 1e-9
    # bumped model should sit above/below mid → TC at least fix_tc
    bump = vol_bump(iv)
    ask = black76_price_dual(F, K, days, iv + bump, r, cp)
    bid = black76_price_dual(F, K, days, max(iv - bump, 1e-8), r, cp)
    assert buy == pytest.approx(ask - level + SPEC_FIX_TC, rel=1e-9)
    assert sell == pytest.approx(level - bid + SPEC_FIX_TC, rel=1e-9)
    br = option_tc_breakdown(
        n_contracts=1,
        side="buy",
        level=level,
        iv=iv,
        F=F,
        K=K,
        days=days,
        r=r,
        cp=cp,
        multiplier=100.0,
        fix_tc=SPEC_FIX_TC,
    )
    assert br["total_cny"] == pytest.approx(buy * 100.0)
    assert br["fix_tc_cny"] == pytest.approx(SPEC_FIX_TC * 100.0)
    assert br["vol_bump_cny"] + br["fix_tc_cny"] == pytest.approx(br["total_cny"])


def test_tc_cny_scales_with_multiplier():
    F, K, days, r, cp = 4000.0, 4000.0, 45, 0.02, "C"
    iv = 0.18
    level = black76_price_dual(F, K, days, iv, r, cp)
    pts = option_tc_points(side="buy", level=level, iv=iv, F=F, K=K, days=days, r=r, cp=cp)
    cny = option_tc_cny(
        n_contracts=2,
        side="buy",
        level=level,
        iv=iv,
        F=F,
        K=K,
        days=days,
        r=r,
        cp=cp,
        multiplier=100.0,
    )
    assert cny == pytest.approx(2 * pts * 100.0)


def test_option_level_prefers_close_by_default():
    assert option_level(12.5, settle_twap=13.0) == 12.5
    assert option_level(12.5, settle_twap=13.0, mode="settle_twap") == 13.0


def test_pcp_and_resolve_forward():
    rows = pd.DataFrame(
        [
            {"expiry": "2024-10-18", "strike": 4000.0, "cp": "C", "mid_price": 80.0},
            {"expiry": "2024-10-18", "strike": 4000.0, "cp": "P", "mid_price": 70.0},
        ]
    )
    days = 30
    r = 0.02
    f_pcp = implied_forward_pcp(rows, days, r)
    assert f_pcp is not None
    # F = K + e^{rT}(C-P)
    grow = math.exp(r * days / 365.0)
    assert f_pcp == pytest.approx(4000.0 + grow * 10.0, rel=1e-9)

    f, src = resolve_forward(
        "2024-09-18",
        "2024-10-18",
        fut_close_by_ym={"2410": 4010.0},
        day_options=rows,
        r=r,
    )
    assert src == "futures"
    assert f == pytest.approx(4010.0)

    f2, src2 = resolve_forward(
        "2024-09-18",
        "2024-10-18",
        fut_close_by_ym=None,
        day_options=rows,
        r=r,
    )
    assert src2 == "pcp_same_expiry"
    assert f2 == pytest.approx(f_pcp)


def test_vega_positive_atm():
    v = black76_vega_dual(4000.0, 4000.0, 60, 0.2, 0.02)
    assert v > 0
