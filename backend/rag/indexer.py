"""Incremental RAG indexer → PostgreSQL or local JSON fallback."""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from config.storage_config import get_storage_settings
from rag.chunking import CodeChunk, REPO_ROOT, iter_source_chunks
from rag import llm_client as gemini_client  # semantic+embed (Grok); legacy alias

log = logging.getLogger("clsa.rag.indexer")

FALLBACK_PATH = REPO_ROOT / "data" / "rag_index_fallback.json"


def _load_fallback() -> List[dict]:
    if not FALLBACK_PATH.exists():
        return []
    try:
        data = json.loads(FALLBACK_PATH.read_text(encoding="utf-8"))
        return list(data.get("chunks") or [])
    except Exception:
        return []


def _save_fallback(chunks: List[dict]) -> None:
    FALLBACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    FALLBACK_PATH.write_text(
        json.dumps({"version": 1, "chunks": chunks}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _existing_hash_map_pg() -> Dict[tuple[str, str], str]:
    from db.session import get_sync_engine
    from sqlalchemy import text

    engine = get_sync_engine()
    out: Dict[tuple[str, str], str] = {}
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT source_path, COALESCE(symbol_name, ''), content_hash "
                "FROM rag_knowledge_chunks"
            )
        ).fetchall()
        for r in rows:
            out[(str(r[0]), str(r[1]))] = str(r[2])
    return out


def _existing_hash_map_fallback() -> Dict[tuple[str, str], str]:
    out: Dict[tuple[str, str], str] = {}
    for c in _load_fallback():
        out[(str(c.get("source_path") or ""), str(c.get("symbol_name") or ""))] = str(
            c.get("content_hash") or ""
        )
    return out


def _upsert_pg_safe(row: dict) -> None:
    """Delete+insert upsert compatible with expression unique index on (path, coalesce(symbol))."""
    from db.session import get_sync_engine
    from sqlalchemy import text

    engine = get_sync_engine()
    emb = row["embedding"]
    emb_lit = "[" + ",".join(f"{float(x):.8f}" for x in emb) + "]"
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM rag_knowledge_chunks "
                "WHERE source_path = :p AND COALESCE(symbol_name, '') = :s"
            ),
            {"p": row["source_path"], "s": row["symbol_name"]},
        )
        conn.execute(
            text(
                """
                INSERT INTO rag_knowledge_chunks (
                  chunk_id, source_path, symbol_name, module_tag, content_hash,
                  semantic_summary, latex_formulas, raw_code, embedding, tsv, updated_at
                ) VALUES (
                  CAST(:chunk_id AS uuid), :source_path, :symbol_name, :module_tag, :content_hash,
                  :semantic_summary, :latex_formulas, :raw_code,
                  CAST(:embedding AS vector),
                  to_tsvector(
                    'english',
                    coalesce(:symbol_name, '') || ' ' || :semantic_summary || ' ' || :raw_code
                  ),
                  NOW()
                )
                """
            ),
            {
                "chunk_id": row["chunk_id"],
                "source_path": row["source_path"],
                "symbol_name": row["symbol_name"],
                "module_tag": row["module_tag"],
                "content_hash": row["content_hash"],
                "semantic_summary": row["semantic_summary"],
                "latex_formulas": row["latex_formulas"],
                "raw_code": row["raw_code"],
                "embedding": emb_lit,
            },
        )


def index_chunks(
    chunks: Iterable[CodeChunk],
    *,
    force: bool = False,
    summarize_fn=None,
    embed_fn=None,
) -> dict[str, int]:
    """Index chunks; returns counters {seen, skipped, written, failed}."""
    settings = get_storage_settings()
    use_pg = settings.use_postgres
    existing = _existing_hash_map_pg() if use_pg else _existing_hash_map_fallback()
    summarize = summarize_fn or gemini_client.generate_semantic_card
    embed = embed_fn or (lambda texts: gemini_client.embed_texts(texts))

    stats = {"seen": 0, "skipped": 0, "written": 0, "failed": 0}
    fallback_rows = _load_fallback() if not use_pg else []
    fb_index = {
        (str(c.get("source_path")), str(c.get("symbol_name"))): i
        for i, c in enumerate(fallback_rows)
    }

    for chunk in chunks:
        stats["seen"] += 1
        key = (chunk.source_path, chunk.symbol_name)
        if not force and existing.get(key) == chunk.content_hash:
            stats["skipped"] += 1
            continue
        try:
            card = summarize(
                symbol_name=chunk.symbol_name,
                source_path=chunk.source_path,
                raw_code=chunk.raw_code,
                docstring=chunk.docstring,
            )
            blob = (
                f"{card['semantic_summary']}\n{card.get('latex_formulas') or ''}\n{chunk.raw_code}"
            )
            vec = embed([blob])[0]
            row = {
                "chunk_id": str(uuid.uuid4()),
                "source_path": chunk.source_path,
                "symbol_name": chunk.symbol_name or "",
                "module_tag": chunk.module_tag,
                "content_hash": chunk.content_hash,
                "semantic_summary": card["semantic_summary"],
                "latex_formulas": card.get("latex_formulas") or "",
                "raw_code": chunk.raw_code,
                "embedding": vec,
            }
            if use_pg:
                _upsert_pg_safe(row)
            else:
                store = {k: v for k, v in row.items()}
                if key in fb_index:
                    fallback_rows[fb_index[key]] = store
                else:
                    fb_index[key] = len(fallback_rows)
                    fallback_rows.append(store)
            existing[key] = chunk.content_hash
            stats["written"] += 1
        except Exception as e:
            log.exception("index failed for %s:%s — %s", chunk.source_path, chunk.symbol_name, e)
            stats["failed"] += 1

    if not use_pg:
        _save_fallback(fallback_rows)
    return stats


def build_index(
    *,
    force: bool = False,
    path_filter: Optional[List[str]] = None,
    summarize_fn=None,
    embed_fn=None,
) -> dict[str, int]:
    chunks = list(iter_source_chunks(path_filter=path_filter))
    return index_chunks(
        chunks, force=force, summarize_fn=summarize_fn, embed_fn=embed_fn
    )


def rag_chunk_count() -> tuple[int, str]:
    """Return (count, mode) where mode is postgresql|fallback|unavailable."""
    settings = get_storage_settings()
    if settings.use_postgres:
        try:
            from db.session import get_sync_engine
            from sqlalchemy import text

            with get_sync_engine().connect() as conn:
                n = conn.execute(text("SELECT COUNT(*) FROM rag_knowledge_chunks")).scalar()
            return int(n or 0), "postgresql"
        except Exception:
            pass
    rows = _load_fallback()
    if rows or FALLBACK_PATH.exists():
        return len(rows), "fallback"
    return 0, "unavailable"
