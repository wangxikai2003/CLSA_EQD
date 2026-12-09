"""Quant Copilot SSE chat + health + chat persistence."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

router = APIRouter(tags=["agent"])


class ChatMessage(BaseModel):
    role: str = "user"
    content: str = ""


class UiContext(BaseModel):
    view_name: Optional[str] = None
    module_tag: Optional[str] = None
    active_params: Optional[Dict[str, Any]] = None
    active_run_id: Optional[str] = None
    kpi_summary: Optional[Dict[str, Any]] = None
    focus_target: Optional[str] = None

    # camelCase aliases from frontend store
    viewName: Optional[str] = None
    moduleTag: Optional[str] = None
    activeParams: Optional[Dict[str, Any]] = None
    activeRunId: Optional[str] = None
    kpiSummary: Optional[Dict[str, Any]] = None
    focusTarget: Optional[str] = None

    def normalized(self) -> Dict[str, Any]:
        return {
            "view_name": self.view_name or self.viewName,
            "module_tag": self.module_tag or self.moduleTag,
            "active_params": self.active_params or self.activeParams or {},
            "active_run_id": self.active_run_id or self.activeRunId,
            "kpi_summary": self.kpi_summary or self.kpiSummary or {},
            "focus_target": self.focus_target or self.focusTarget,
        }


class ChatRequest(BaseModel):
    messages: List[ChatMessage] = Field(default_factory=list)
    ui_context: Optional[UiContext] = None
    session_id: Optional[str] = None


class CreateSessionRequest(BaseModel):
    client_key: Optional[str] = None
    module_tag: Optional[str] = None
    view_name: Optional[str] = None
    title: Optional[str] = None


class AppendMessagesRequest(BaseModel):
    messages: List[Dict[str, Any]] = Field(default_factory=list)


@router.post("/chat")
def agent_chat(body: ChatRequest):
    from agent.orchestrator import run_chat_sse

    msgs = [m.model_dump() for m in body.messages]
    ctx = body.ui_context.normalized() if body.ui_context else {}

    def gen():
        # Each HTTP /chat call = one user question; tool budget resets every call.
        yield from run_chat_sse(msgs, ctx)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/health")
def agent_health():
    from config.storage_config import get_storage_settings
    from rag.indexer import rag_chunk_count

    settings = get_storage_settings()
    n, mode = rag_chunk_count()
    return {
        "ok": True,
        "provider": "xai",
        "grok_ready": settings.grok_ready,
        "gemini_ready": settings.grok_ready,  # legacy alias for older UI
        "agent_model": settings.AGENT_MODEL_NAME,
        "indexer_model": settings.INDEXER_MODEL_NAME,
        "embedding_model": settings.EMBEDDING_MODEL_NAME,
        "embedding_dims": settings.EMBEDDING_DIMS,
        "rag_chunks": n,
        "rag_backend": mode,
        "postgres": settings.use_postgres,
        "max_tool_rounds_per_question": 6,
        "chat_persistence": settings.use_postgres,
    }


@router.post("/sessions")
def create_chat_session(body: CreateSessionRequest):
    from agent import chat_store

    chat_store.ensure_schema()
    sid = chat_store.create_session(
        client_key=body.client_key,
        module_tag=body.module_tag,
        view_name=body.view_name,
        title=body.title,
    )
    if not sid:
        raise HTTPException(503, "chat persistence unavailable (DATABASE_URL / Postgres)")
    return {"session_id": sid}


@router.get("/sessions/{session_id}/messages")
def get_chat_messages(session_id: str, limit: int = 200):
    from agent import chat_store

    chat_store.ensure_schema()
    return {"session_id": session_id, "messages": chat_store.list_messages(session_id, limit=limit)}


@router.post("/sessions/{session_id}/messages")
def append_chat_messages(session_id: str, body: AppendMessagesRequest):
    from agent import chat_store

    chat_store.ensure_schema()
    n = chat_store.append_messages(session_id, body.messages)
    if n == 0 and body.messages:
        # session missing or postgres down
        raise HTTPException(404, "session not found or persistence unavailable")
    chat_store.touch_session(session_id)
    return {"session_id": session_id, "inserted": n}
