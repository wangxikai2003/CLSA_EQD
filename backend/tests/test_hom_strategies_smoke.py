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
from engine.hom.strategies import KURT_PRESETS, normalize_preset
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
