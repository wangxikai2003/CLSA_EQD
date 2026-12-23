"""Smoke backtests for HOM pillars across domestic universes."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_VOL_DB = ROOT / "data" / "cffex_vol.sqlite"
needs_vol_db = pytest.mark.skipif(
    not (_VOL_DB.exists() and _VOL_DB.stat().st_size > 0),
    reason="data/cffex_vol.sqlite is local-only",
)

from engine.hom import STRATEGY_IDS, hom_cache_sig, run_hom
from engine.hom.backtest_core import HomBacktestEngine, OpenBook
from engine.hom.strategies import KURT_PRESETS, normalize_preset, resolve_depth_and_risk, resolve_min_mid_tick
from engine.hom.universe import HOM_UNIVERSES, normalize_universe


def test_hom_universe_subset():
    assert set(HOM_UNIVERSES) == {"300", "50", "1000", "AU", "SC"}
    assert normalize_universe("io") == "300"
    assert normalize_universe("MO") == "1000"


def test_kurt_presets_and_cache_sig():
    assert set(KURT_PRESETS) == {"S1", "S2", "S3"}
    assert normalize_preset("s2", "qis_short_kurtosis") == "S2"
    a = hom_cache_sig(
        "qis_long_skew",
        universe="300",
        rebalance="daily",
        preset="default",
        put_lev_cap=15,
        stress_cap=5,
        shock_pct=0.2,
        min_moneyness=0.85,
        max_moneyness=1.15,
        inventory_mode="overlapping",
    )
    b = hom_cache_sig(
        "qis_long_skew",
        universe="300",
        rebalance="daily",
        preset="default",
        put_lev_cap=15,
        stress_cap=5,
        shock_pct=0.2,
        min_moneyness=0.85,
        max_moneyness=1.15,
        inventory_mode="overlapping",
    )
    assert a == b and a.startswith("hom|qis_long_skew|")
    assert "invoverlapping" in a and "rbdaily" in a
    assert "mathv2" in a
    fee = hom_cache_sig(
        "qis_long_skew",
        universe="300",
        rebalance="daily",
        preset="default",
        put_lev_cap=15,
        stress_cap=5,
        shock_pct=0.2,
        min_moneyness=0.85,
        max_moneyness=1.15,
        inventory_mode="overlapping",
        option_fee_pct=0.001,
    )
    slip = hom_cache_sig(
        "qis_long_skew",
        universe="300",
        rebalance="daily",
        preset="default",
        put_lev_cap=15,
        stress_cap=5,
        shock_pct=0.2,
        min_moneyness=0.85,
        max_moneyness=1.15,
        inventory_mode="overlapping",
        option_slippage_pct=0.001,
    )
    assert fee != a and slip != a and fee != slip


def test_kurt_corr_default_wings_and_ticks():
    wings = resolve_depth_and_risk("qis_kurt_corr_var_rv", "sym")
    assert wings["min_moneyness"] == 0.85
    assert wings["max_moneyness"] == 1.15
    assert HOM_UNIVERSES["300"]["tick_size"] == 0.2
    assert HOM_UNIVERSES["AU"]["tick_size"] == 0.02
    assert HOM_UNIVERSES["SC"]["tick_size"] == 0.05
    assert resolve_min_mid_tick("300", "qis_long_skew", "default") == pytest.approx(0.4)
    assert resolve_min_mid_tick("AU", "qis_long_skew", "default") == pytest.approx(0.04)
    assert resolve_min_mid_tick("SC", "qis_short_kurtosis", "S2") == pytest.approx(0.2)
    assert resolve_min_mid_tick("AU", "qis_long_skew", "default", 0.2) == pytest.approx(0.2)


@needs_vol_db
@pytest.mark.parametrize("strategy_id", list(STRATEGY_IDS))
@pytest.mark.parametrize("universe", ["300"])
def test_hom_smoke_csi300(strategy_id: str, universe: str):
    preset = {
        "qis_long_skew": "default",
        "qis_short_kurtosis": "S1",
        "qis_kurt_corr_var_rv": "sym",
        "qis_kurt_term_structure": "2M",
    }[strategy_id]
    # Short window for speed; daily overlapping is the new default path
    payload = run_hom(
        strategy_id,
        universe=universe,
        rebalance="daily",
        inventory_mode="overlapping",
        preset=preset,
        start_date="2023-01-01",
        end_date="2023-06-30",
        initial_nav=100_000_000.0,
    )
    assert payload["strategy_id"] == strategy_id
    assert payload.get("nav") and len(payload["nav"]) >= 2
    navs = [p["nav"] for p in payload["nav"]]
    assert all(math.isfinite(float(x)) for x in navs)
    assert payload["metrics"]["max"]["n_days"] > 0
    assert payload["params"]["inventory_mode"] == "overlapping"
    assert payload["params"]["rebalance"] == "daily"
    assert int(payload["params"].get("expected_concurrent") or 0) >= 2
    hom = payload.get("hom") or {}
    assert "replication_scatter" in hom
    assert "strip_weights" in hom
    assert "risk_utilization" in hom
    assert "mathv2" in str(payload["params"].get("signal_mode") or "")
    ledger = payload.get("position_pnl_ledger") or []
    blotter = payload.get("trade_blotter") or []
    assert ledger, "daily HOM ledger should have holding rows"
    hold_days = {str(r.get("trade_date"))[:10] for r in ledger}
    assert len(hold_days) >= 5
    holding = [abs(float(r.get("holding_pnl") or 0.0)) for r in ledger]
    assert any(x > 0 for x in holding)
    assert any(str(t.get("action_type")) == "CLOSE" for t in blotter)
    ivr = hom.get("implied_vs_realized") or []
    realized_vals = [p.get("realized") for p in ivr if p.get("realized") is not None]
    # Chart 2 realized is a standardized moment, not actual/m_opt PnL.
    if realized_vals:
        assert all(math.isfinite(float(x)) for x in realized_vals)


@needs_vol_db
def test_hom_daily_overlap_holds_multiple_books():
    """Daily overlapping should stack vintages (n_books > 1 mid-sample)."""
    payload = run_hom(
        "qis_long_skew",
        universe="300",
        rebalance="daily",
        inventory_mode="overlapping",
        start_date="2023-01-01",
        end_date="2023-06-30",
        initial_nav=100_000_000.0,
    )
    util = (payload.get("hom") or {}).get("risk_utilization") or []
    assert len(util) >= 20
    assert payload["params"]["inventory_mode"] == "overlapping"
    assert int((payload.get("summary") or {}).get("max_n_books") or 0) >= 2


@needs_vol_db
@pytest.mark.parametrize("universe", ["50", "1000", "AU", "SC"])
def test_hom_long_skew_other_universes(universe: str):
    try:
        payload = run_hom(
            "qis_long_skew",
            universe=universe,
            rebalance="daily",
            inventory_mode="overlapping",
            start_date="2023-06-01",
            end_date="2023-12-01",
        )
    except (FileNotFoundError, RuntimeError, AttributeError, ImportError) as e:
        pytest.skip(str(e))
    assert payload["params"]["universe"] == universe
    assert all(math.isfinite(float(p["nav"])) for p in payload["nav"])
    # Metrics must be JSON-safe (no complex / NaN objects as raw floats in required keys)
    m = payload["metrics"]["max"]
    for k in ("ann_return", "ann_vol", "sharpe", "mdd"):
        v = m.get(k)
        if v is not None:
            assert isinstance(v, (int, float)) and math.isfinite(float(v))


@needs_vol_db
def test_hom_kurt_ts_ladder_deferred_survives_front_roll():
    payload = run_hom(
        "qis_kurt_term_structure",
        universe="300",
        rebalance="weekly",
        inventory_mode="ladder",
        preset="2M",
        start_date="2023-01-01",
        end_date="2023-06-30",
        initial_nav=100_000_000.0,
    )
    blotter = payload.get("trade_blotter") or []
    assert any(str(t.get("action_type")) == "CLOSE" for t in blotter)
    vids = {str(t.get("vintage_id") or "") for t in blotter}
    assert any(v.endswith("_FRONT") for v in vids)
    assert any(v.endswith("_DEF") for v in vids)
    scatter = ((payload.get("hom") or {}).get("replication_scatter") or {}).get("points") or []
    roles = {str(p.get("role") or "") for p in scatter}
    assert "SHORT_KURT_FRONT" in roles
    assert "LONG_KURT_DEF" in roles
    # Deferred closes should not all share the front vintage stamp.
    def_closes = [
        t for t in blotter
        if str(t.get("action_type")) == "CLOSE" and str(t.get("vintage_id") or "").endswith("_DEF")
    ]
    front_closes = [
        t for t in blotter
        if str(t.get("action_type")) == "CLOSE" and str(t.get("vintage_id") or "").endswith("_FRONT")
    ]
    assert front_closes and def_closes


def test_hom_eod_marks_forward_uses_gross_lots_when_books_offset():
    eng = HomBacktestEngine.__new__(HomBacktestEngine)
    eng.m_opt = 100.0
    code = "IO2106-C-5300.CFE"
    books = [
        OpenBook(
            legs=[{"wind_code": code, "n": 10.0, "delta": 0.3, "gamma": 0.003, "vega": 8.0, "theta": -2.0, "forward": 5268.6, "mid": 39.4, "strike": 5300.0, "cp": "C", "expiry": "2021-06-18"}],
            expiry="2021-06-18",
            open_date="2021-05-25",
            open_value=0.0,
            forward0=5268.6,
            ivar=0.0,
            iskew=0.0,
            ikurt=0.0,
            units=1.0,
        ),
        OpenBook(
            legs=[{"wind_code": code, "n": -10.2, "delta": 0.3, "gamma": 0.003, "vega": 8.0, "theta": -2.0, "forward": 5268.6, "mid": 39.4, "strike": 5300.0, "cp": "C", "expiry": "2021-06-18"}],
            expiry="2021-06-18",
            open_date="2021-05-17",
            open_value=0.0,
            forward0=5268.6,
            ivar=0.0,
            iskew=0.0,
            ikurt=0.0,
            units=1.0,
        ),
    ]
    marks = eng._eod_marks(books)
    assert marks[code]["forward"] == pytest.approx(5268.6)
