"""Cost modes: default, no fees and zero transaction cost."""
from __future__ import annotations

import copy

import numpy as np
import pytest

from engine.hom_research import execution, experiments
from engine.hom_research.backtest import Backtest
from engine.hom_research.config import COST_MODES, build_config, config_hash, option_catalog
from test_hom_research_support import make_cfg, synthetic_market


@pytest.fixture(scope="module")
def mkt():
    return synthetic_market(n_days=40)


def run(cfg, mkt):
    return Backtest(cfg, mkt, record_positions=False, do_attribution=False).run()


def cfg_for(strategy, mode, **kw):
    cfg = make_cfg(strategy, costs={"mode": mode, "close_cost_per_lot": 5.0}, risk={"enabled": False}, **kw)
    return cfg


@pytest.mark.parametrize("strategy", ["skewness", "kurtosis"])
def test_cost_modes(mkt, strategy):
    base = run(cfg_for(strategy, "default"), mkt)["daily"]
    for k in execution.COST_KEYS:
        assert base[k].sum() > 0, k

    free = run(cfg_for(strategy, "no_fees"), mkt)["daily"]
    for k in execution.FEE_KEYS:
        assert (free[k] == 0).all(), k
    for k in (*execution.SPREAD_KEYS, "option_mtm", "futures_mtm"):
        np.testing.assert_allclose(free[k], base[k])
    np.testing.assert_allclose(free.net_pnl - base.net_pnl, base.fees, atol=1e-6)

    zero = run(cfg_for(strategy, "zero"), mkt)
    d = zero["daily"]
    assert (d[list(execution.COST_KEYS)] == 0).all().all()
    np.testing.assert_allclose(d.net_pnl, base.option_mtm + base.futures_mtm, atol=1e-6)
    legs = zero["legs"]
    np.testing.assert_allclose(legs.entry_price, legs.entry_mark)
    assert (legs.total_cost == 0).all()


def test_zero_cost_ignores_real_bid_ask():
    mkt = synthetic_market(n_days=25, bid_ask=True)
    cfg = cfg_for("skewness", "zero", execution={"mode": "bid_ask"})
    d = run(cfg, mkt)["daily"]
    assert d.total_cost.sum() == 0
    fees_off = run(cfg_for("skewness", "no_fees", execution={"mode": "bid_ask"}), mkt)["daily"]
    assert fees_off.fees.sum() == 0 and fees_off.cost_option_spread.sum() > 0


def test_legacy_config_without_cost_mode(mkt):
    cfg = cfg_for("kurtosis", "default")
    legacy = copy.deepcopy(cfg)
    del legacy["costs"]["mode"]
    rebuilt = build_config(legacy["strategy_id"], legacy)
    assert rebuilt["costs"]["mode"] == "default"
    assert config_hash(legacy) == config_hash(rebuilt)
    assert config_hash(cfg_for("kurtosis", "no_fees")) != config_hash(cfg)
    np.testing.assert_array_equal(run(legacy, mkt)["daily"].net_pnl, run(rebuilt, mkt)["daily"].net_pnl)
    assert execution.execution_note(legacy, False)["cost_mode"] == "default"


def test_cost_mode_catalog_and_validation():
    assert [m["key"] for m in option_catalog()["cost_modes"]] == list(COST_MODES)
    with pytest.raises(ValueError):
        build_config("skewness", {"costs": {"mode": "free"}})
    note = execution.execution_note(cfg_for("skewness", "no_fees"), False)
    assert note["cost_mode_label"] == "无手续费"


def test_experiments_report_cost_mode(tmp_path, monkeypatch, mkt):
    monkeypatch.setenv("HOM_RESEARCH_DB", str(tmp_path / "cost.sqlite"))
    monkeypatch.setattr(experiments, "_INIT", set())
    new = experiments.submit("kurtosis", {"costs": {"mode": "zero"}, "output": {"run_theoretical": False}},
                             market=mkt, background=False)
    old_cfg = build_config("skewness", {"output": {"run_theoretical": False}})
    del old_cfg["costs"]["mode"]
    old = experiments.create(old_cfg)
    experiments.execute(old, old_cfg, mkt)
    metas = {m["id"]: m for m in experiments.list_experiments()}
    assert metas[new]["status"] == metas[old]["status"] == "done"
    assert metas[new]["cost_mode"] == "zero" and metas[new]["metrics"]["cost_mode"] == "zero"
    assert "零交易成本" in metas[new]["name"]
    assert metas[old]["cost_mode"] == "default"
    assert experiments.status(new)["config"]["costs"]["mode"] == "zero"
