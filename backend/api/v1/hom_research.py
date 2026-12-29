"""HOM Research API. Engine modules are imported lazily inside handlers."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter(tags=["hom-research"])


class RunRequest(BaseModel):
    strategy_id: str
    config: Dict[str, Any] = {}
    name: Optional[str] = None
    save: bool = True


class MetaRequest(BaseModel):
    name: Optional[str] = None
    saved: Optional[bool] = None


def _store():
    from engine.hom_research import experiments

    return experiments


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _found(value):
    if value is None:
        raise HTTPException(404, "HOM Research experiment not found")
    return value


@router.get("/options")
def options() -> Dict[str, Any]:
    from engine.hom_research import STRATEGY_IDS
    from engine.hom_research.config import option_catalog, strategy_default

    cat = option_catalog()
    cat["defaults"] = {sid: strategy_default(sid) for sid in STRATEGY_IDS}
    from engine.hom_research import cloud_store

    cat["storage"] = "cloud" if cloud_store.enabled() else "local"
    return cat


@router.get("/data-range")
def data_range(universe: str = "300") -> Dict[str, Any]:
    from engine.hom_research.config import UNIVERSES
    from engine.hom_research.data import load_market

    if universe not in UNIVERSES:
        raise HTTPException(400, f"unknown universe {universe}")
    try:
        mkt = load_market(universe)
    except FileNotFoundError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"universe": universe, "start": mkt.dates[0], "end": mkt.dates[-1], "n_days": len(mkt.dates),
            "bid_ask_available": mkt.has_bid_ask}


@router.post("/backtest")
def backtest(req: RunRequest) -> Dict[str, Any]:
    st = _store()
    try:
        exp_id = _call(st.submit, req.strategy_id, req.config, req.name, req.save)
    except st.cloud_store.Busy as exc:
        raise HTTPException(429, str(exc)) from exc
    return _found(st.status(exp_id))


@router.post("/experiments/{exp_id}/run")
def run_experiment_job(exp_id: str) -> Dict[str, Any]:
    """Execute a queued experiment while this request holds CPU on Cloud Run."""
    st = _store()
    _found(st.status(exp_id))
    st.run_pending(exp_id)
    return _found(st.status(exp_id))


@router.get("/experiments")
def list_experiments(strategy_id: Optional[str] = None, limit: int = Query(100, ge=1, le=500),
                     saved_only: bool = False) -> Dict[str, Any]:
    return {"items": _call(_store().list_experiments, strategy_id, limit, saved_only)}


@router.get("/experiments/{exp_id}/status")
def experiment_status(exp_id: str) -> Dict[str, Any]:
    return _found(_store().status(exp_id))


@router.get("/experiments/{exp_id}")
def experiment_summary(exp_id: str) -> Dict[str, Any]:
    st = _store()
    meta = _found(st.status(exp_id))
    if meta["status"] != "done":
        raise HTTPException(409, f"experiment is {meta['status']}")
    return _found(st.get_summary(exp_id))


@router.post("/experiments/{exp_id}")
def update_experiment(exp_id: str, req: MetaRequest) -> Dict[str, Any]:
    st = _store()
    if not st.update_meta(exp_id, req.name, req.saved):
        raise HTTPException(404, "HOM Research experiment not found")
    return _found(st.status(exp_id))


@router.delete("/experiments/{exp_id}")
def delete_experiment(exp_id: str) -> Dict[str, Any]:
    if not _call(_store().delete, exp_id):
        raise HTTPException(404, "HOM Research experiment not found")
    return {"deleted": exp_id}


@router.get("/experiments/{exp_id}/vintages")
def experiment_vintages(exp_id: str, date: Optional[str] = None, offset: int = Query(0, ge=0),
                        limit: int = Query(200, ge=1, le=5000)) -> Dict[str, Any]:
    st = _store()
    _found(st.status(exp_id))
    return st.vintages(exp_id, offset, limit, date)


@router.get("/experiments/{exp_id}/positions")
def experiment_positions(exp_id: str, date: Optional[str] = None, vintage_id: Optional[str] = None,
                         contract: Optional[str] = None, offset: int = Query(0, ge=0),
                         limit: int = Query(500, ge=1, le=5000)) -> Dict[str, Any]:
    st = _store()
    _found(st.status(exp_id))
    return _call(st.positions, exp_id, date, vintage_id, contract, offset, limit)


@router.get("/experiments/{exp_id}/legs")
def experiment_legs(exp_id: str, vintage_id: Optional[str] = None, contract: Optional[str] = None,
                    limit: int = Query(500, ge=1, le=5000)) -> Dict[str, Any]:
    st = _store()
    _found(st.status(exp_id))
    return {"items": st.legs(exp_id, vintage_id, contract, limit)}


@router.get("/experiments/{exp_id}/weights")
def experiment_weights(exp_id: str, date: Optional[str] = None) -> Dict[str, Any]:
    return _found(_call(_store().weights, exp_id, date))


def _done(exp_id: str):
    meta = _found(_store().status(exp_id))
    if meta["status"] != "done":
        raise HTTPException(409, f"experiment is {meta['status']}")
    from engine.hom_research import research

    return research


@router.get("/experiments/{exp_id}/research")
def experiment_research(exp_id: str) -> Dict[str, Any]:
    return _call(_done(exp_id).research, exp_id)


@router.get("/experiments/{exp_id}/ledger")
def experiment_ledger(exp_id: str, trade_date: Optional[str] = None, view: str = "day",
                      ticker: Optional[str] = None) -> Dict[str, Any]:
    return _call(_done(exp_id).ledger, exp_id, trade_date, view, ticker)


@router.get("/experiments/{exp_id}/blotter")
def experiment_blotter(exp_id: str, offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=2000),
                       ticker: Optional[str] = None, action: Optional[str] = None) -> Dict[str, Any]:
    return _call(_done(exp_id).blotter, exp_id, offset, limit, ticker, action)


@router.get("/compare")
def compare_experiments(ids: str = Query(..., description="comma-separated experiment ids; first is primary")):
    keys = [x for x in dict.fromkeys(i.strip() for i in ids.split(",")) if x]
    if not keys or len(keys) > 8:
        raise HTTPException(400, "provide 1 to 8 experiment ids")
    rs = None
    for k in keys:
        rs = _done(k)
    return _call(rs.compare, keys)
