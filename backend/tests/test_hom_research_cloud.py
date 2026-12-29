"""Cloud storage path for HOM Research, exercised with stand-in backends."""
from __future__ import annotations

import shutil
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from test_hom_research_support import synthetic_market

BASE = "/api/v1/hom-research"


class FakeObjects:
    def __init__(self, root):
        self.root = root

    def _p(self, key):
        p = self.root / key
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def put_file(self, key, path):
        shutil.copyfile(path, self._p(key))

    def put_bytes(self, key, data):
        self._p(key).write_bytes(data)

    def get_bytes(self, key):
        return self._p(key).read_bytes()

    def get_file(self, key, path):
        shutil.copyfile(self._p(key), path)

    def delete(self, key):
        self._p(key).unlink(missing_ok=True)


@pytest.fixture()
def cloud(tmp_path, monkeypatch):
    from api.v1 import hom_research
    from engine.hom_research import backtest, cloud_store, experiments, research

    monkeypatch.delenv("HOM_RESEARCH_DB", raising=False)
    engine = create_engine(f"sqlite:///{tmp_path / 'meta.sqlite'}")
    objects = FakeObjects(tmp_path / "objects")

    def instance(name):
        store = cloud_store.CloudStore(engine, objects, tmp_path / name, experiments._SCHEMA)
        monkeypatch.setattr(cloud_store, "_STORE", store)
        research.clear_cache()
        return store

    store = instance("a")
    mkt = synthetic_market(n_days=20)
    monkeypatch.setattr(backtest, "load_market", lambda universe: mkt)
    monkeypatch.setattr(research, "load_market", lambda universe: mkt)
    monkeypatch.setattr(experiments, "_memory_headroom", lambda: None)
    app = FastAPI()
    app.include_router(hom_research.router, prefix=BASE)
    yield TestClient(app), store, instance
    research.clear_cache()
    engine.dispose()


def test_cloud_round_trip_across_instances(cloud, tmp_path):
    client, _, instance = cloud
    assert client.get(f"{BASE}/options").json()["storage"] == "cloud"
    job = client.post(f"{BASE}/backtest", json={"strategy_id": "hom_research_skewness", "name": "c1"}).json()
    eid = job["id"]
    assert job["status"] == "queued" and job["driver"] == "request"
    assert client.get(f"{BASE}/experiments/{eid}/vintages").json()["total"] == 0

    st = client.post(f"{BASE}/experiments/{eid}/run", json={}).json()
    assert st["status"] == "done", st["error"]
    assert client.post(f"{BASE}/experiments/{eid}/run", json={}).json()["status"] == "done"

    instance("b")
    s = client.get(f"{BASE}/experiments/{eid}").json()
    assert s["name"] == "c1"
    day = s["daily"]["date"][10]
    pos = client.get(f"{BASE}/experiments/{eid}/positions", params={"date": day}).json()
    assert pos["total"] > 0 and pos["by_contract"]
    vid = pos["items"][0]["vintage_id"]
    assert client.get(f"{BASE}/experiments/{eid}/legs", params={"vintage_id": vid}).json()["items"]
    assert client.get(f"{BASE}/experiments/{eid}/vintages", params={"date": day}).json()["total"] > 0
    assert client.get(f"{BASE}/experiments/{eid}/weights").json()["snapshot"]["actual"]
    assert client.get(f"{BASE}/experiments/{eid}/research").status_code == 200
    assert client.get(f"{BASE}/experiments/{eid}/ledger", params={"trade_date": day}).json()["rows"]
    assert client.get(f"{BASE}/compare", params={"ids": eid}).json()["items"][0]["id"] == eid

    meta = client.post(f"{BASE}/experiments/{eid}", json={"name": "c2", "saved": False}).json()
    assert meta["name"] == "c2" and meta["saved"] is False
    assert client.get(f"{BASE}/experiments/{eid}").json()["name"] == "c2"
    assert client.get(f"{BASE}/experiments", params={"saved_only": True}).json()["items"] == []
    assert [m["id"] for m in client.get(f"{BASE}/experiments").json()["items"]] == [eid]

    assert client.delete(f"{BASE}/experiments/{eid}").status_code == 200
    assert client.get(f"{BASE}/experiments/{eid}/status").status_code == 404
    assert not list((tmp_path / "objects" / eid).iterdir())


def test_cloud_limits_and_stale_jobs(cloud):
    from engine.hom_research import cloud_store

    client, store, _ = cloud
    ids = [client.post(f"{BASE}/backtest", json={"strategy_id": "hom_research_kurtosis"}).json()["id"]
           for _ in range(cloud_store.MAX_ACTIVE)]
    assert client.post(f"{BASE}/backtest", json={"strategy_id": "hom_research_kurtosis"}).status_code == 429
    assert client.delete(f"{BASE}/experiments/{ids[0]}").status_code == 400
    store._exec(f"UPDATE {cloud_store.TABLE} SET heartbeat=:t", t=time.time() - cloud_store.STALE_SEC - 1)
    items = client.get(f"{BASE}/experiments").json()["items"]
    assert {m["status"] for m in items} == {"error"} and {m["error"] for m in items} == {"interrupted"}


def test_cloud_prunes_old_unsaved_only(cloud):
    from engine.hom_research import cloud_store

    client, store, _ = cloud
    keep = client.post(f"{BASE}/backtest", json={"strategy_id": "hom_research_skewness"}).json()["id"]
    drop = client.post(f"{BASE}/backtest", json={"strategy_id": "hom_research_skewness", "save": False}).json()["id"]
    store._exec(f"UPDATE {cloud_store.TABLE} SET status='error', created_ts=:t",
                t=time.time() - cloud_store.UNSAVED_TTL_SEC - 1)
    client.post(f"{BASE}/backtest", json={"strategy_id": "hom_research_skewness"})
    assert store.status(keep) is not None and store.status(drop) is None
