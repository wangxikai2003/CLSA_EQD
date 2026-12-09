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
    citic_tranche_weight,
    phoenix_batch_mtm,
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


def test_citic_tranche_weight_monotonic_high_sell_low_buy():
    """高抛低吸: weight rises as spot falls; KO above 103% → 0."""
    S0 = 100.0
    tau = 1.0
    sigma = 0.25
    r, q = 0.03, 0.02
    kwargs = dict(
        S0=S0,
        tau=tau,
        sigma=sigma,
        r=r,
        q=q,
        upper_cap=1.03,
        lower_floor=0.70,
        max_weight=1.65,
    )
    w75 = citic_tranche_weight(S=0.75 * S0, **kwargs)
    w90 = citic_tranche_weight(S=0.90 * S0, **kwargs)
    w101 = citic_tranche_weight(S=1.01 * S0, **kwargs)
    w104 = citic_tranche_weight(S=1.04 * S0, **kwargs)
    assert w75 > w90 > w101 > w104
    assert w104 == 0.0
    # Daily rebalance still capped at ±10%
    w_exec, _ = apply_position_filters(w75, w90, lock_threshold=0.0, daily_cap=0.10, max_weight=1.65)
    assert abs(w_exec - w90) <= 0.10 + 1e-9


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
    yearly = payload["citic"]["factor_attribution"]["yearly"]
    total = next(r for r in yearly if r["year"] == "total")
    assert math.isfinite(total["vol_pnl"] + total["basis_pnl"] + total["rate_pnl"])


def test_citic_us_and_cn500_smoke():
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
    assert str(ic.front_code.iloc[-1]).startswith("IC")
    assert hasattr(ic, "front_prev_settle")
    assert len(ic.front_prev_settle) == len(ic.dates)
    # Real / half / full synth all acceptable when IC panel absent
    assert ic.meta.get("synthetic") in (True, False, "half")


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


def test_same_contract_front_prev_settle_cn():
    ms = load_market("CN", "CN-300", start="2023-01-01", end="2023-12-31")
    assert "front_prev_settle" in ms.__dataclass_fields__ or hasattr(ms, "front_prev_settle")
    # On non-roll days prev ≈ lagged front; values finite and positive
    assert float(ms.front_prev_settle.iloc[10]) > 0
    assert np.isfinite(ms.front_prev_settle.to_numpy()).all()


def test_merqube_roll_weights():
    dates = [f"2024-01-{d:02d}" for d in range(2, 32)]
    yms = ["2403"] * 20 + ["2406"] * (len(dates) - 20)
    front_ym = pd.Series(yms, index=dates)
    w_f, w_n = roll_front_next_weights(dates, front_ym, roll_start_dtd=6, roll_days=5, roll_fraction=0.20)
    change_i = 20
    assert w_f[change_i - 1] <= 0.05
    assert w_n[change_i - 1] >= 0.95
    assert abs(w_f[0] - 1.0) < 1e-9


def test_merqube_leverage_cap_and_deduction():
    uni = resolve_universe("US", "US-ES")
    p = merge_merqube_params({"vol_target": 0.35, "max_exposure": 5.0, "deduction_pa": 0.06}, uni)
    ms = load_market("US", "US-ES", start="2023-08-01", end="2024-06-01")
    l1 = run_layer1(ms, p)
    assert float(np.max(l1["leverage"])) <= 5.0 + 1e-9
    assert float(l1["decrement_drag"][-1]) > 0.0


def test_zero_npv_coupon_deduction_and_vol_monotonicity():
    """mu = -deduction ⇒ higher deduction / sigma ⇒ richer zero-NPV coupon."""
    c0 = solve_zero_npv_coupon(r=0.04, sigma=0.20, q=0.0, deduction=0.0, n_paths=600, seed=7)
    c6 = solve_zero_npv_coupon(r=0.04, sigma=0.20, q=0.0, deduction=0.06, n_paths=600, seed=7)
    c_hi = solve_zero_npv_coupon(r=0.04, sigma=0.35, q=0.0, deduction=0.06, n_paths=600, seed=7)
    assert c6 > c0 + 0.01
    assert c_hi >= c6 - 1e-6
    assert 0.0 <= c0 <= 1.5
    # Annual JPM mode also solves
    c_ann = solve_zero_npv_coupon(
        r=0.04, sigma=0.25, q=0.0, deduction=0.06, obs_freq="annual", n_paths=400, seed=3
    )
    assert 0.0 <= c_ann <= 1.5


def test_phoenix_mtm_tail_discount_and_safe_status():
    deep = phoenix_batch_mtm(
        ratio=0.45,
        rem=2.0,
        coupon_pa=0.12,
        r=0.04,
        sigma=0.25,
        deduction=0.06,
        ko=1.0,
        cpn_barrier=0.60,
        ki=0.60,
        status="pause",
        obs_freq="monthly",
    )
    mtm_pct = (deep - 1.0) * 100.0
    assert mtm_pct < -20.0
    safe = phoenix_batch_mtm(
        ratio=1.02,
        rem=2.0,
        coupon_pa=0.12,
        r=0.04,
        sigma=0.20,
        deduction=0.06,
        ko=1.0,
        cpn_barrier=0.60,
        ki=0.60,
        status="safe",
        obs_freq="monthly",
        lockup_remaining=0.0,
    )
    assert safe >= 1.0


def test_merqube_ladder_and_trs():
    payload = run_autocall_snowball(
        strategy_type="merqube_caie",
        market="US",
        universe="US-ES",
        start="2023-01-01",
        end="2024-06-01",
        params={"n_paths_coupon": 200},
    )
    assert payload["strategy_id"] == "autocall_snowball_merqube"
    kpis = payload["merqube"]["lineage_kpis"]
    assert kpis["n_batches"] >= 40
    scatter = payload["merqube"]["layer3"]["scatter"]
    assert len(scatter) >= 1
    # Live statuses include lock/safe/pause vocabulary
    statuses = {s["status"] for s in scatter}
    assert statuses & {"lock", "safe", "pause", "called", "matured"}
    trs = payload["merqube"]["layer3"]["trs"]
    assert "receive_leg" in trs and "net_mtm_pct" in trs
    assert math.isfinite(float(trs["net_mtm_pct"]))
    assert math.isfinite(float(payload["summary"]["final_nav"]))


def test_merqube_cn_smoke():
    payload = run_autocall_snowball(
        strategy_type="merqube_caie",
        market="CN",
        universe="CN-300",
        start="2023-06-01",
        end="2024-06-01",
        params={"n_paths_coupon": 200},
    )
    assert payload["summary"]["n_days"] > 20
    assert payload["merqube"]["lineage_kpis"]["n_batches"] >= 20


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
        params={"n_paths_coupon": 120},
    )
    assert "scatter" in mq
    assert mq["n_live"] is not None


def test_adapter_nq_synth_deterministic():
    a = load_market("US", "US-NQ", start="2023-08-01", end="2023-12-01")
    b = load_market("US", "US-NQ", start="2023-08-01", end="2023-12-01")
    assert a.meta.get("synthetic") is True
    np.testing.assert_allclose(a.spot.to_numpy(), b.spot.to_numpy())
    assert str(a.front_code.iloc[-1]).startswith("NQ")
    assert hasattr(a, "front_prev_settle")
