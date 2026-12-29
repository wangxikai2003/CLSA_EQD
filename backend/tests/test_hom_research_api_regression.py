"""API round trip and protection checks for Call Skew and Vol RV."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_hom_research_support import synthetic_market

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from api.v1 import hom_research
    from engine.hom_research import backtest, experiments

    monkeypatch.setenv("HOM_RESEARCH_DB", str(tmp_path / "hom.sqlite"))
    mkt = synthetic_market(n_days=20)
    monkeypatch.setattr(backtest, "load_market", lambda universe: mkt)
    assert experiments.db_path().parent == tmp_path
    app = FastAPI()
    app.include_router(hom_research.router, prefix="/api/v1/hom-research")
    return TestClient(app)


def test_api_round_trip(client):
    base = "/api/v1/hom-research"
    opts = client.get(f"{base}/options").json()
    assert set(opts["defaults"]) == {"hom_research_skewness", "hom_research_kurtosis"}
    job = client.post(f"{base}/backtest", json={"strategy_id": "hom_research_skewness", "name": "t1"}).json()
    eid = job["id"]
    for _ in range(200):
        st = client.get(f"{base}/experiments/{eid}/status").json()
        if st["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert st["status"] == "done", st.get("error")
    s = client.get(f"{base}/experiments/{eid}").json()
    assert s["strategy_id"] == "hom_research_skewness" and s["name"] == "t1"
    lst = client.get(f"{base}/experiments", params={"strategy_id": "hom_research_kurtosis"}).json()
    assert lst["items"] == []
    day = s["daily"]["date"][10]
    pos = client.get(f"{base}/experiments/{eid}/positions", params={"date": day}).json()
    assert pos["total"] > 0 and pos["by_contract"]
    vid = pos["items"][0]["vintage_id"]
    one = client.get(f"{base}/experiments/{eid}/positions", params={"vintage_id": vid}).json()
    assert {r["vintage_id"] for r in one["items"]} == {vid}
    assert client.get(f"{base}/experiments/{eid}/vintages", params={"date": day}).json()["total"] > 0
    assert client.get(f"{base}/experiments/{eid}/legs", params={"vintage_id": vid}).json()["items"]
    w = client.get(f"{base}/experiments/{eid}/weights").json()
    assert w["snapshot"]["actual"] and w["snapshot"]["theoretical"]
    assert client.post(f"{base}/experiments/{eid}", json={"name": "t2", "saved": False}).json()["name"] == "t2"
    assert client.post(f"{base}/backtest", json={"strategy_id": "skewness", "config": {"bogus": 1}}).status_code == 400
    assert client.delete(f"{base}/experiments/{eid}").status_code == 200
    assert client.get(f"{base}/experiments/{eid}/status").status_code == 404


def test_router_defers_engine_import():
    src = (ROOT / "backend" / "api" / "v1" / "hom_research.py").read_text()
    top = [ln for ln in src.splitlines() if ln.startswith(("import ", "from "))]
    assert not any("engine" in ln for ln in top)
    app_src = (ROOT / "backend" / "app.py").read_text()
    assert '"/api/v1/hom-research"' in app_src


def _regression_module():
    spec = importlib.util.spec_from_file_location("hom_research_regression",
                                                  ROOT / "scripts" / "hom_research_regression.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_20_call_skew_and_vol_rv_regression():
    from engine.call_skew_strategy import STRATEGY_ID as CS_ID, call_skew_cache_sig
    from engine.csi300_vol_rv_strategy import VOL_RV_STRATEGY_IDS, is_vol_rv_strategy_id
    from engine.hom_research import STRATEGY_IDS

    assert CS_ID == "qis_call_skew"
    assert "csi300_vol_rv" in VOL_RV_STRATEGY_IDS
    for sid in STRATEGY_IDS:
        assert not is_vol_rv_strategy_id(sid) and sid != CS_ID
    assert call_skew_cache_sig(universe="300").startswith("call_skew|u300|")

    reg = _regression_module()
    meta_path = reg.BASE_DIR / "baseline.json"
    if not meta_path.exists():
        # CI has no local baseline; only guard against importing HOM Research from protected engines.
        for rel in ("backend/engine/call_skew_strategy.py", "backend/engine/csi300_vol_rv_strategy.py"):
            assert "hom_research" not in (ROOT / rel).read_text()
        return
    meta = json.loads(meta_path.read_text())
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    if branch != "cursor/hom-research":
        pytest.skip("baseline belongs to the cursor/hom-research branch")
    assert reg.diff_hashes(meta["hashes"], reg.hash_protected()) == []
    assert reg.unexpected_changes() == []
    now = reg.data_fingerprints()
    if any(now.get(k) != meta["data_after"].get(k) for k in ("cffex_vol.sqlite", "index_spot.parquet")):
        pytest.skip("market data changed since the baseline")
    for name, out in reg.run_engines().items():
        ref = reg._load(reg.BASE_DIR / f"{name}.baseline.json.gz")
        assert reg.diff(ref, json.loads(json.dumps(out))) == [], name


def test_regression_digest_is_stable():
    reg = _regression_module()
    a = reg._canonical({"x": float("nan"), "y": [1.0]})
    assert reg.diff(a, a) == []
    assert reg.diff(a, {"x": "nan", "y": [2.0]})
