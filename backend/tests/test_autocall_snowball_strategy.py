"""Tests for Autocallable Snowball QIS (CITIC + MerQube/CAIE)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from engine.autocall_snowball.market_adapter import load_market
from engine.autocall_snowball.merqube import roll_front_next_weights, run_layer1
from engine.autocall_snowball.pricing import (
    apply_position_filters,
    solve_zero_npv_coupon,
)
from engine.autocall_snowball.presets import merge_merqube_params, resolve_universe
from engine.autocall_snowball_strategy import (
    inspect_autocall_date,
    run_autocall_snowball,
)


def test_position_filters_daily_cap_and_lock():
    w, action = apply_position_filters(1.0, 0.5, lock_threshold=0.03, daily_cap=0.10, max_weight=1.7)
    assert abs(w - 0.6) < 1e-9
    assert action == "increase"
    w2, action2 = apply_position_filters(0.505, 0.5, lock_threshold=0.03, daily_cap=0.10, max_weight=1.7)
    assert abs(w2 - 0.5) < 1e-9
    assert action2 == "lock"
    w3, _ = apply_position_filters(5.0, 0.0, lock_threshold=0.0, daily_cap=0.10, max_weight=1.65)
    assert abs(w3 - 0.10) < 1e-9


def test_citic_rebalance_cap_and_tranches_cn():
    payload = run_autocall_snowball(
        strategy_type="citic",
        market="CN",
        universe="CN-300",
        start="2023-01-01",
        end="2024-06-01",
        params={"compare_presets": False, "preset": 1},
    )
    assert payload["strategy_id"] == "autocall_snowball_citic"
    assert len(payload["nav"]) > 50
    qs = payload["citic"]["rebalance_quantiles"]
    assert qs["min"] >= -0.1000001
    assert qs["max"] <= 0.1000001
    # factor attribution totals finite
    yearly = payload["citic"]["factor_attribution"]["yearly"]
    total = next(r for r in yearly if r["year"] == "total")
    assert math.isfinite(total["vol_pnl"] + total["basis_pnl"] + total["rate_pnl"])


def test_citic_us_and_synth_ic_smoke():
    us = run_autocall_snowball(
        strategy_type="citic",
        market="US",
        universe="US-ES",
        start="2023-06-01",
        end="2024-06-01",
        params={"compare_presets": False, "preset": 3},
    )
    assert us["summary"]["n_days"] > 20
    ic = load_market("CN", "CN-500", start="2023-01-01", end="2023-06-01")
    assert ic.meta.get("synthetic") is True
    assert str(ic.front_code.iloc[-1]).startswith("IC")


def test_citic_factor_sum_consistency():
    payload = run_autocall_snowball(
        strategy_type="citic",
        market="CN",
        universe="CN-300",
        start="2023-01-01",
        end="2023-12-31",
        params={"compare_presets": False, "preset": 1},
    )
    yearly = payload["citic"]["factor_attribution"]["yearly"]
    parts = [r for r in yearly if r["year"] != "total"]
    total = next(r for r in yearly if r["year"] == "total")
    for key in ("vol_pnl", "basis_pnl", "rate_pnl"):
        s = sum(float(r[key]) for r in parts)
        assert abs(s - float(total[key])) < 1e-6


def test_merqube_roll_weights():
    dates = [f"2024-01-{d:02d}" for d in range(2, 32)]  # business-ish calendar
    # Fake front ym that flips mid-month
    yms = ["2403"] * 20 + ["2406"] * (len(dates) - 20)
    front_ym = pd.Series(yms, index=dates)
    w_f, w_n = roll_front_next_weights(dates, front_ym, roll_start_dtd=6, roll_days=5, roll_fraction=0.20)
    # On the day before change, front should be fully rolled
    change_i = 20
    assert w_f[change_i - 1] <= 0.05
    assert w_n[change_i - 1] >= 0.95
    # Far from roll: full front
    assert abs(w_f[0] - 1.0) < 1e-9


def test_merqube_leverage_cap_and_deduction():
    uni = resolve_universe("US", "US-ES")
    p = merge_merqube_params({"vol_target": 0.35, "max_exposure": 5.0, "deduction_pa": 0.06}, uni)
    ms = load_market("US", "US-ES", start="2023-08-01", end="2024-06-01")
    l1 = run_layer1(ms, p)
    assert float(np.max(l1["leverage"])) <= 5.0 + 1e-9
    # Act/360 drag accumulates positively
    assert float(l1["decrement_drag"][-1]) > 0.0


def test_zero_npv_coupon_monotonicity():
    c_low = solve_zero_npv_coupon(r=0.04, sigma=0.15, q=0.01, deduction=0.06, n_paths=200, seed=1)
    c_high = solve_zero_npv_coupon(r=0.04, sigma=0.35, q=0.01, deduction=0.06, n_paths=200, seed=1)
    # Higher vol → richer coupon for same barriers (seller of downside)
    assert c_high >= c_low - 1e-6
    assert 0.0 <= c_low <= 1.0
    assert 0.0 <= c_high <= 1.5


def test_merqube_ladder_and_trs():
    payload = run_autocall_snowball(
        strategy_type="merqube_caie",
        market="US",
        universe="US-ES",
        start="2023-01-01",
        end="2024-06-01",
        params={"n_paths_coupon": 60},
    )
    assert payload["strategy_id"] == "autocall_snowball_merqube"
    kpis = payload["merqube"]["lineage_kpis"]
    assert kpis["n_batches"] >= 40
    scatter = payload["merqube"]["layer3"]["scatter"]
    assert len(scatter) >= 1
    trs = payload["merqube"]["layer3"]["trs"]
    assert "receive_leg" in trs and "net_mtm_pct" in trs
    # Receive - pay notionally reconciles to net mtm concept (finite)
    assert math.isfinite(float(trs["net_mtm_pct"]))


def test_inspect_citic_and_merqube():
    cit = inspect_autocall_date(
        strategy_type="citic",
        market="CN",
        universe="CN-300",
        date="2023-06-15",
        start="2023-01-01",
        end="2023-12-31",
        params={"compare_presets": False, "preset": 1},
    )
    assert cit["fut_code"]
    assert len(cit["tranches"]) == 10
    mq = inspect_autocall_date(
        strategy_type="merqube_caie",
        market="US",
        universe="US-ES",
        date="2024-01-15",
        start="2023-06-01",
        end="2024-06-01",
        params={"n_paths_coupon": 40},
    )
    assert "scatter" in mq
    assert mq["n_live"] is not None


def test_adapter_nq_synth_deterministic():
    a = load_market("US", "US-NQ", start="2023-08-01", end="2023-12-01")
    b = load_market("US", "US-NQ", start="2023-08-01", end="2023-12-01")
    assert a.meta.get("synthetic") is True
    np.testing.assert_allclose(a.spot.to_numpy(), b.spot.to_numpy())
    assert str(a.front_code.iloc[-1]).startswith("NQ")
