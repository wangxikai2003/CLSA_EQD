"""Derived research, ledger and comparison views on stored experiments."""
from __future__ import annotations

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.hom_research import experiments, research
from test_hom_research_support import synthetic_market

BASE = "/api/v1/hom-research"


@pytest.fixture(scope="module")
def mkt():
    return synthetic_market(n_days=40)


@pytest.fixture()
def env(tmp_path, monkeypatch, mkt):
    monkeypatch.setenv("HOM_RESEARCH_DB", str(tmp_path / "views.sqlite"))
    monkeypatch.setattr(experiments, "_INIT", set())
    monkeypatch.setattr(research, "load_market", lambda universe: mkt)
    research._CACHE.clear()
    eid = experiments.submit("skewness", {"risk": {"enabled": False}, "costs": {"close_cost_per_lot": 5.0}},
                             market=mkt, background=False)
    from api.v1 import hom_research

    app = FastAPI()
    app.include_router(hom_research.router, prefix=BASE)
    return TestClient(app), eid


def test_research_views_reconcile(env):
    client, eid = env
    s = client.get(f"{BASE}/experiments/{eid}").json()
    r = client.get(f"{BASE}/experiments/{eid}/research")
    assert r.status_code == 200
    r = r.json()
    d = s["daily"]
    m = r["metrics"]["max"]
    p = s["performance"]
    for a, b in (("ann_return", "annualized_return"), ("ann_vol", "annualized_vol"), ("sharpe", "sharpe"),
                 ("mdd", "max_drawdown")):
        assert m[a] == pytest.approx(p[b], rel=1e-4, abs=1e-6)
    assert r["yearly_metrics"] and r["theoretical_metrics"]
    g = r["greeks_series"]
    np.testing.assert_allclose(g["total_eod_vega"], d["vega"], atol=1.0)
    np.testing.assert_allclose(g["total_eod_delta"], d["net_dollar_delta"], atol=2.0)
    sp = r["pnl_split"]
    np.testing.assert_allclose(np.add(sp["long"], sp["short"]), d["option_mtm"], atol=1.0)
    np.testing.assert_allclose(np.add(sp["call"], sp["put"]), d["option_mtm"], atol=1.0)
    c = r["pnl_contribution"]
    assert sum(x["pnl"] for x in c["items"]) == pytest.approx(c["total_pnl"], abs=5.0)
    assert r["regime_series"] and not r["notices"]
    lim = r["hom"]["limit_utilization"]
    keys = [k for k in lim if k != "dates"]
    np.testing.assert_allclose(np.max([lim[k] for k in keys], axis=0), d["max_utilisation"], atol=1e-3)
    assert r["hom"]["replication_scatter"]["daily"]["n"] == len(d["date"])


def test_ledger_reconciles(env):
    client, eid = env
    s = client.get(f"{BASE}/experiments/{eid}").json()
    d = s["daily"]
    r = client.get(f"{BASE}/experiments/{eid}/research").json()
    for i, dt in enumerate(d["date"]):
        L = client.get(f"{BASE}/experiments/{eid}/ledger", params={"trade_date": dt}).json()
        sm = L["summary"]
        assert sm["total_pnl"] == pytest.approx(d["net_pnl"][i], abs=0.5)
        assert sm["holding_pnl"] == pytest.approx(d["option_mtm"][i] + d["futures_mtm"][i], abs=0.5)
        assert sm["trading_pnl"] == pytest.approx(-d["spread_slippage"][i], abs=0.5)
        assert sm["fee"] == pytest.approx(d["fees"][i], abs=0.5)
        assert sm["margin_to_nav_ratio"] == pytest.approx(r["margin"]["margin_to_nav_ratio"][i], abs=1e-4)
    agg = client.get(f"{BASE}/experiments/{eid}/ledger", params={"view": "aggregate"}).json()
    assert agg["summary"]["total_pnl"] == pytest.approx(sum(d["net_pnl"]), abs=5.0)
    tk = agg["rows"][0]["ticker"]
    one = client.get(f"{BASE}/experiments/{eid}/ledger", params={"view": "aggregate", "ticker": tk}).json()
    assert one["blotter"] and all(x["ticker"] == tk for x in one["blotter"])
    bl = client.get(f"{BASE}/experiments/{eid}/blotter", params={"limit": 2000}).json()
    assert sum(x["cost"] for x in bl["items"]) == pytest.approx(sum(d["total_cost"]), abs=5.0)


def test_compare_and_errors(env, mkt):
    client, eid = env
    other = experiments.submit("kurtosis", {"output": {"run_theoretical": False}, "costs": {"mode": "zero"}},
                               market=mkt, background=False)
    c = client.get(f"{BASE}/compare", params={"ids": f"{eid},{other}"}).json()
    assert [x["id"] for x in c["items"]] == [eid, other]
    assert c["items"][1]["cost_mode"] == "zero"
    assert c["items"][0]["corr"] == pytest.approx(1.0)
    assert client.get(f"{BASE}/compare", params={"ids": "missing"}).status_code == 404
    assert client.get(f"{BASE}/experiments/missing/research").status_code == 404


def test_missing_positions_and_market_degrade(env, mkt, monkeypatch):
    client, _ = env
    eid = experiments.submit("kurtosis", {"output": {"run_theoretical": False, "record_positions": False}},
                             market=mkt, background=False)

    def absent(universe):
        raise FileNotFoundError("no data")

    monkeypatch.setattr(research, "load_market", absent)
    r = client.get(f"{BASE}/experiments/{eid}/research")
    assert r.status_code == 200
    r = r.json()
    assert r["greeks_series"] is None and r["regime_series"] is None and len(r["notices"]) == 2
    day = client.get(f"{BASE}/experiments/{eid}/ledger").json()
    assert day["available"] is False and day["notices"]
    assert client.get(f"{BASE}/experiments/{eid}/ledger", params={"view": "aggregate"}).json()["rows"]


def test_past_median_is_causal():
    v = np.arange(30, dtype=float)
    m = research.past_median(v, window=5, min_obs=3)
    assert np.isnan(m[:3]).all()
    assert m[3] == 1.0 and m[10] == 7.0
