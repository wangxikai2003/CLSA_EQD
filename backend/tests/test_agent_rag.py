"""Quant Copilot RAG + tools + SSE framing tests (no live Gemini)."""
from __future__ import annotations

import json
from typing import Any, Dict, List

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.tools import (
    analyze_qis_backtest_attribution,
    set_ui_context,
    inspect_ui_context_snapshot,
)
from rag.chunking import chunk_markdown_text, chunk_python_source
from rag.indexer import index_chunks
from rag.retriever import hybrid_search
from rag.chunking import CodeChunk


SAMPLE_PY = '''
"""Module doc."""

def jwsvi_total_variance(k, a, b, rho, m, sigma):
    """JW SVI total variance."""
    x = k - m
    return a + b * (rho * x + (x * x + sigma * sigma) ** 0.5)


class LocalVolSurface:
    def dupire_local_vol(self, k, t):
        """Dupire local vol from call prices."""
        return k * t
'''


def test_ast_chunking_extracts_symbols():
    chunks = chunk_python_source(SAMPLE_PY, "backend/models/jwsvi.py")
    symbols = {c.symbol_name for c in chunks}
    assert "jwsvi_total_variance" in symbols
    assert "LocalVolSurface" in symbols
    assert "LocalVolSurface.dupire_local_vol" in symbols
    assert all(c.module_tag == "vol_surface" for c in chunks)


def test_markdown_chunking_by_headers():
    md = "# Title\n\nIntro text here that is long enough.\n\n## Section A\n\nBody of section A with formulas $x$.\n\n## Section B\n\nMore body text for B.\n"
    chunks = chunk_markdown_text(md, "docs/qis-notes.md")
    assert len(chunks) >= 2
    assert chunks[0].module_tag in {"qis", "general"}


def test_incremental_content_hash_dedup(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_FALLBACK", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from config.storage_config import reset_storage_settings_cache

    reset_storage_settings_cache()
    # Point fallback file into tmp
    import rag.indexer as idx

    monkeypatch.setattr(idx, "FALLBACK_PATH", tmp_path / "rag_index_fallback.json")

    chunk = CodeChunk(
        source_path="backend/models/jwsvi.py",
        symbol_name="jwsvi_total_variance",
        module_tag="vol_surface",
        raw_code="def jwsvi_total_variance():\n    return 1\n" + ("x" * 40),
        start_line=1,
        end_line=3,
    )

    def summarize(**kwargs):
        return {
            "semantic_summary": "JW SVI 总方差 / total variance",
            "latex_formulas": r"$w(k)=a+b(\rho x+\sqrt{x^2+\sigma^2})$",
            "io_definitions": "k,a,b,rho,m,sigma -> w",
        }

    def embed(texts: List[str]):
        return [[0.1] * 8 for _ in texts]

    s1 = index_chunks([chunk], force=False, summarize_fn=summarize, embed_fn=embed)
    assert s1["written"] == 1
    s2 = index_chunks([chunk], force=False, summarize_fn=summarize, embed_fn=embed)
    assert s2["skipped"] == 1
    assert s2["written"] == 0
    s3 = index_chunks([chunk], force=True, summarize_fn=summarize, embed_fn=embed)
    assert s3["written"] == 1


def test_hybrid_rrf_module_boost_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from config.storage_config import reset_storage_settings_cache

    reset_storage_settings_cache()
    import rag.retriever as ret

    rows = [
        {
            "source_path": "backend/models/jwsvi.py",
            "symbol_name": "jwsvi_total_variance",
            "module_tag": "vol_surface",
            "latex_formulas": "$w$",
            "raw_code": "def jwsvi_total_variance(): pass",
            "semantic_summary": "JW SVI total variance parameterization",
            "embedding": [1.0, 0.0, 0.0, 0.0],
            "content_hash": "a" * 64,
        },
        {
            "source_path": "backend/engine/calendar_vol_strategy.py",
            "symbol_name": "run_calendar",
            "module_tag": "qis",
            "latex_formulas": "",
            "raw_code": "def run_calendar(): pass",
            "semantic_summary": "calendar vol zscore signal",
            "embedding": [0.9, 0.1, 0.0, 0.0],
            "content_hash": "b" * 64,
        },
    ]
    monkeypatch.setattr(ret, "_load_fallback", lambda: rows)

    hits = hybrid_search(
        "JW SVI total variance",
        module_hint="vol_surface",
        top_k=2,
        query_vec=[1.0, 0.0, 0.0, 0.0],
    )
    assert hits
    assert hits[0]["module_tag"] == "vol_surface"
    assert hits[0]["symbol_name"] == "jwsvi_total_variance"


def test_analyze_qis_backtest_attribution_math(monkeypatch):
    nav_rows = [
        {
            "trade_date": "2024-01-02",
            "nav": 100.0,
            "daily_pnl": 0.0,
            "delta_pnl": 1.0,
            "gamma_pnl": 2.0,
            "vega_pnl": -0.5,
            "theta_pnl": 0.25,
            "regime_state": 0,
        },
        {
            "trade_date": "2024-01-03",
            "nav": 110.0,
            "daily_pnl": 10.0,
            "delta_pnl": 1.5,
            "gamma_pnl": 0.5,
            "vega_pnl": -0.5,
            "theta_pnl": 0.25,
            "regime_state": 1,
        },
        {
            "trade_date": "2024-01-04",
            "nav": 90.0,
            "daily_pnl": -20.0,
            "delta_pnl": -1.0,
            "gamma_pnl": -1.0,
            "vega_pnl": 0.0,
            "theta_pnl": 0.0,
            "regime_state": 1,
        },
    ]

    def fake_get(run_id: str):
        return {
            "run_id": run_id,
            "strategy_type": "demo",
            "universe_code": "300",
            "status": "READY",
            "summary": {},
            "nav_rows": nav_rows,
        }

    monkeypatch.setattr(
        "storage.qis_hot_cache.pg_get_run_by_id", fake_get, raising=False
    )
    # Also patch import path used inside tools
    import storage.qis_hot_cache as hc

    monkeypatch.setattr(hc, "pg_get_run_by_id", fake_get)

    out = analyze_qis_backtest_attribution("00000000-0000-0000-0000-000000000001")
    assert abs(out["total_return"] - (90 / 100 - 1)) < 1e-9
    assert out["drawdown"]["max_drawdown"] == pytest.approx(90 / 110 - 1)
    assert out["greeks_pnl"]["delta_pnl"] == pytest.approx(1.5)
    assert out["regime_state_counts"]["1"] == 2


def test_inspect_ui_context_and_sse_chat(monkeypatch):
    set_ui_context({"view_name": "QisView", "module_tag": "qis", "active_run_id": "abc"})
    snap = inspect_ui_context_snapshot()
    assert snap["ui_context"]["module_tag"] == "qis"

    class FakeResp:
        def __init__(self, text: str):
            self.text = text
            self.candidates = []

    def fake_gen(**kwargs):
        return FakeResp("公式 $a+b$ 来自 backend/models/jwsvi.py")

    from agent.orchestrator import run_chat_sse

    frames = []
    for raw in run_chat_sse(
        [{"role": "user", "content": "解释 JWSVI"}],
        {"view_name": "Vol", "module_tag": "vol_surface"},
        generate_fn=fake_gen,
    ):
        assert raw.startswith("data: ")
        frames.append(json.loads(raw[len("data: ") :].strip()))

    types = [f["type"] for f in frames]
    assert "status" in types
    assert "token" in types
    assert types[-1] == "done"
    assert any("jwsvi" in str(f.get("content", "")).lower() for f in frames if f["type"] == "token")


def test_sse_forces_final_answer_after_tool_budget():
    """After MAX_TOOL_ROUNDS of tool calls, orchestrator must answer without tools."""
    from agent import orchestrator as orch

    calls_seen = {"n": 0, "with_tools": 0, "without_tools": 0}

    def sticky_tools(**kwargs):
        tools = kwargs.get("tools")
        if tools:
            calls_seen["with_tools"] += 1
            calls_seen["n"] += 1
            cid = f"call_{calls_seen['n']}"
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": cid,
                        "name": "inspect_ui_context_snapshot",
                        "args": {},
                    }
                ],
            }
        calls_seen["without_tools"] += 1
        return {"content": "最终答复：基于已检索上下文的 WLS strip 说明。", "tool_calls": []}

    frames = []
    for raw in orch.run_chat_sse(
        [{"role": "user", "content": "解释 WLS 与 term structure"}],
        {"view_name": "EventDrivenStudyView", "module_tag": "event_driven"},
        generate_fn=sticky_tools,
    ):
        frames.append(json.loads(raw[len("data: ") :].strip()))

    assert calls_seen["with_tools"] == orch.MAX_TOOL_ROUNDS
    assert calls_seen["without_tools"] == 1
    assert frames[-1]["type"] == "done"
    tokens = "".join(str(f.get("content") or "") for f in frames if f["type"] == "token")
    assert "最终答复" in tokens
    assert "工具调用已达上限" not in tokens


def test_agent_routes_exist():
    from api.v1 import agent as agent_routes

    paths = set()
    for route in agent_routes.router.routes:
        p = getattr(route, "path", None)
        if p:
            paths.add(p)
    assert "/chat" in paths
    assert "/health" in paths
    assert "/sessions" in paths

    app = FastAPI()
    app.include_router(agent_routes.router, prefix="/api/v1/agent")
    client = TestClient(app)
    res = client.get("/api/v1/agent/health")
    assert res.status_code == 200
    body = res.json()
    assert "grok_ready" in body or "gemini_ready" in body
    assert "rag_chunks" in body
    assert body.get("provider") == "xai"
    assert body.get("chat_sharing") == "workspace"
    assert body.get("default_workspace_key") == "clsa-eqd"
