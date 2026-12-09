"""Persist Quant Copilot chats in Cloud SQL (agent_chat_sessions / messages).

Sessions are scoped by workspace_key so the whole desk can share history
across devices and people (default workspace: clsa-eqd).
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import text

log = logging.getLogger("clsa.agent.chat_store")

DEFAULT_WORKSPACE_KEY = "clsa-eqd"


def _engine():
    from config.storage_config import get_storage_settings
    from db.session import get_sync_engine

    if not get_storage_settings().use_postgres:
        return None
    return get_sync_engine()


def _norm_workspace(workspace_key: Optional[str]) -> str:
    k = (workspace_key or DEFAULT_WORKSPACE_KEY).strip()[:64]
    return k or DEFAULT_WORKSPACE_KEY


def create_session(
    *,
    client_key: Optional[str] = None,
    workspace_key: Optional[str] = None,
    author_label: Optional[str] = None,
    module_tag: Optional[str] = None,
    view_name: Optional[str] = None,
    title: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    eng = _engine()
    if eng is None:
        return None
    wk = _norm_workspace(workspace_key)
    with eng.begin() as conn:
        row = conn.execute(
            text(
                """
                INSERT INTO agent_chat_sessions
                  (client_key, workspace_key, author_label, module_tag, view_name, title, meta_json)
                VALUES
                  (:client_key, :workspace_key, :author_label, :module_tag, :view_name, :title,
                   CAST(:meta AS jsonb))
                RETURNING session_id
                """
            ),
            {
                "client_key": (client_key or "")[:64] or None,
                "workspace_key": wk,
                "author_label": (author_label or "")[:80] or None,
                "module_tag": (module_tag or "")[:48] or None,
                "view_name": (view_name or "")[:80] or None,
                "title": (title or "")[:200] or None,
                "meta": json.dumps(meta or {}),
            },
        ).fetchone()
    return str(row[0]) if row else None


def touch_session(
    session_id: str,
    *,
    module_tag: Optional[str] = None,
    view_name: Optional[str] = None,
    title: Optional[str] = None,
) -> bool:
    eng = _engine()
    if eng is None:
        return False
    try:
        UUID(str(session_id))
    except ValueError:
        return False
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE agent_chat_sessions
                   SET updated_at = NOW(),
                       module_tag = COALESCE(:module_tag, module_tag),
                       view_name = COALESCE(:view_name, view_name),
                       title = COALESCE(:title, title)
                 WHERE session_id = CAST(:sid AS uuid)
                """
            ),
            {
                "sid": session_id,
                "module_tag": (module_tag or "")[:48] or None,
                "view_name": (view_name or "")[:80] or None,
                "title": (title or "")[:200] or None,
            },
        )
    return True


def append_messages(
    session_id: str,
    messages: List[Dict[str, Any]],
) -> int:
    """Append role/content messages; returns rows inserted."""
    eng = _engine()
    if eng is None or not messages:
        return 0
    try:
        UUID(str(session_id))
    except ValueError:
        return 0

    n = 0
    with eng.begin() as conn:
        for m in messages:
            role = str(m.get("role") or "user")[:16]
            content = str(m.get("content") or "")
            if not content.strip():
                continue
            ui = m.get("ui_context")
            cites = m.get("citations")
            conn.execute(
                text(
                    """
                    INSERT INTO agent_chat_messages
                      (session_id, role, content, ui_context_json, citations_json)
                    VALUES (
                      CAST(:sid AS uuid), :role, :content,
                      CAST(:ui AS jsonb), CAST(:cites AS jsonb)
                    )
                    """
                ),
                {
                    "sid": session_id,
                    "role": role,
                    "content": content,
                    "ui": json.dumps(ui) if ui is not None else None,
                    "cites": json.dumps(cites) if cites is not None else None,
                },
            )
            n += 1
        conn.execute(
            text(
                """
                UPDATE agent_chat_sessions
                   SET updated_at = NOW()
                 WHERE session_id = CAST(:sid AS uuid)
                """
            ),
            {"sid": session_id},
        )
    return n


def list_messages(session_id: str, *, limit: int = 200) -> List[Dict[str, Any]]:
    eng = _engine()
    if eng is None:
        return []
    try:
        UUID(str(session_id))
    except ValueError:
        return []
    lim = max(1, min(int(limit), 500))
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT message_id, role, content, ui_context_json, citations_json, created_at
                  FROM agent_chat_messages
                 WHERE session_id = CAST(:sid AS uuid)
                 ORDER BY created_at ASC
                 LIMIT :lim
                """
            ),
            {"sid": session_id, "lim": lim},
        ).mappings().all()
    out: List[Dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "message_id": str(r["message_id"]),
                "role": r["role"],
                "content": r["content"],
                "ui_context": r["ui_context_json"],
                "citations": r["citations_json"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
        )
    return out


def list_sessions(
    *,
    workspace_key: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """List recent sessions in a shared workspace (cross-device / cross-person)."""
    eng = _engine()
    if eng is None:
        return []
    wk = _norm_workspace(workspace_key)
    lim = max(1, min(int(limit), 200))
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT s.session_id, s.workspace_key, s.client_key, s.author_label,
                       s.module_tag, s.view_name, s.title, s.created_at, s.updated_at,
                       (
                         SELECT COUNT(*) FROM agent_chat_messages m
                          WHERE m.session_id = s.session_id
                       ) AS message_count,
                       (
                         SELECT LEFT(m.content, 120) FROM agent_chat_messages m
                          WHERE m.session_id = s.session_id AND m.role = 'user'
                          ORDER BY m.created_at ASC
                          LIMIT 1
                       ) AS first_user_message
                  FROM agent_chat_sessions s
                 WHERE s.workspace_key = :wk
                 ORDER BY s.updated_at DESC
                 LIMIT :lim
                """
            ),
            {"wk": wk, "lim": lim},
        ).mappings().all()
    out: List[Dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "session_id": str(r["session_id"]),
                "workspace_key": r["workspace_key"],
                "client_key": r["client_key"],
                "author_label": r["author_label"],
                "module_tag": r["module_tag"],
                "view_name": r["view_name"],
                "title": r["title"],
                "message_count": int(r["message_count"] or 0),
                "first_user_message": r["first_user_message"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
            }
        )
    return out


def get_session(session_id: str) -> Optional[Dict[str, Any]]:
    eng = _engine()
    if eng is None:
        return None
    try:
        UUID(str(session_id))
    except ValueError:
        return None
    with eng.connect() as conn:
        r = conn.execute(
            text(
                """
                SELECT session_id, workspace_key, client_key, author_label,
                       module_tag, view_name, title, created_at, updated_at
                  FROM agent_chat_sessions
                 WHERE session_id = CAST(:sid AS uuid)
                """
            ),
            {"sid": session_id},
        ).mappings().first()
    if not r:
        return None
    return {
        "session_id": str(r["session_id"]),
        "workspace_key": r["workspace_key"],
        "client_key": r["client_key"],
        "author_label": r["author_label"],
        "module_tag": r["module_tag"],
        "view_name": r["view_name"],
        "title": r["title"],
        "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
    }


def ensure_schema() -> bool:
    """Create chat tables if missing (idempotent) and backfill workspace columns."""
    eng = _engine()
    if eng is None:
        return False
    stmts = [
        """
        CREATE TABLE IF NOT EXISTS agent_chat_sessions (
          session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          client_key VARCHAR(64),
          workspace_key VARCHAR(64) NOT NULL DEFAULT 'clsa-eqd',
          author_label VARCHAR(80),
          module_tag VARCHAR(48),
          view_name VARCHAR(80),
          title TEXT,
          meta_json JSONB NOT NULL DEFAULT '{}'::jsonb,
          created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "ALTER TABLE agent_chat_sessions ADD COLUMN IF NOT EXISTS workspace_key VARCHAR(64)",
        "ALTER TABLE agent_chat_sessions ADD COLUMN IF NOT EXISTS author_label VARCHAR(80)",
        "UPDATE agent_chat_sessions SET workspace_key = 'clsa-eqd' WHERE workspace_key IS NULL OR workspace_key = ''",
        "ALTER TABLE agent_chat_sessions ALTER COLUMN workspace_key SET DEFAULT 'clsa-eqd'",
        """
        CREATE INDEX IF NOT EXISTS idx_agent_chat_sessions_client
          ON agent_chat_sessions (client_key, updated_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_agent_chat_sessions_workspace
          ON agent_chat_sessions (workspace_key, updated_at DESC)
        """,
        """
        CREATE TABLE IF NOT EXISTS agent_chat_messages (
          message_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
          session_id UUID NOT NULL REFERENCES agent_chat_sessions(session_id) ON DELETE CASCADE,
          role VARCHAR(16) NOT NULL,
          content TEXT NOT NULL,
          ui_context_json JSONB,
          citations_json JSONB,
          created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_agent_chat_messages_session
          ON agent_chat_messages (session_id, created_at ASC)
        """,
    ]
    try:
        with eng.begin() as conn:
            for s in stmts:
                try:
                    conn.execute(text(s))
                except Exception as inner:
                    # Column/default already correct on older rows is fine.
                    log.debug("ensure_schema stmt skipped: %s (%s)", s[:60], inner)
        return True
    except Exception as e:
        log.warning("ensure_schema failed: %s", e)
        return False
