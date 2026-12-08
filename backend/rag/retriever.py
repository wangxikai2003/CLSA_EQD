"""Hybrid pgvector + full-text retrieval with Reciprocal Rank Fusion."""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional, Sequence

import numpy as np

from config.storage_config import get_storage_settings
from rag import gemini_client
from rag.indexer import _load_fallback

log = logging.getLogger("clsa.rag.retriever")

RRF_K = 60
MODULE_BOOST = 0.15


def _rrf_fuse(
    ranked_lists: Sequence[Sequence[str]],
    *,
    weights: Optional[Sequence[float]] = None,
) -> List[str]:
    scores: Dict[str, float] = {}
    wts = list(weights) if weights else [1.0] * len(ranked_lists)
    for w, ranked in zip(wts, ranked_lists):
        for rank, key in enumerate(ranked, start=1):
            scores[key] = scores.get(key, 0.0) + float(w) / (RRF_K + rank)
    return [k for k, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def _row_key(row: dict) -> str:
    return f"{row.get('source_path')}::{row.get('symbol_name')}"


def _cosine_vec(query_vec: List[float], rows: List[dict], top_k: int) -> List[str]:
    q = np.asarray(query_vec, dtype=float)
    qn = np.linalg.norm(q) + 1e-12
    scored: List[tuple[float, str]] = []
    for row in rows:
        emb = row.get("embedding") or []
        if not emb:
            continue
        v = np.asarray(emb, dtype=float)
        sim = float(np.dot(q, v) / (qn * (np.linalg.norm(v) + 1e-12)))
        scored.append((sim, _row_key(row)))
    scored.sort(key=lambda x: -x[0])
    return [k for _, k in scored[:top_k]]


def _lexical_rank(query: str, rows: List[dict], top_k: int) -> List[str]:
    toks = [t for t in re.findall(r"[A-Za-z0-9_]+", query.lower()) if len(t) > 1]
    if not toks:
        return []
    scored: List[tuple[float, str]] = []
    for row in rows:
        blob = " ".join(
            [
                str(row.get("symbol_name") or ""),
                str(row.get("semantic_summary") or ""),
                str(row.get("raw_code") or "")[:4000],
            ]
        ).lower()
        hits = sum(1 for t in toks if t in blob)
        if hits:
            scored.append((float(hits), _row_key(row)))
    scored.sort(key=lambda x: -x[0])
    return [k for _, k in scored[:top_k]]


def _search_fallback(
    query: str,
    query_vec: List[float],
    *,
    module_hint: Optional[str],
    top_k: int,
) -> List[dict]:
    rows = _load_fallback()
    if not rows:
        return []
    by_key = {_row_key(r): r for r in rows}
    vec_rank = _cosine_vec(query_vec, rows, top_k=max(top_k * 3, 20))
    lex_rank = _lexical_rank(query, rows, top_k=max(top_k * 3, 20))
    fused = _rrf_fuse([vec_rank, lex_rank])
    out: List[dict] = []
    for key in fused:
        row = by_key.get(key)
        if not row:
            continue
        item = {
            "source_path": row.get("source_path"),
            "symbol_name": row.get("symbol_name"),
            "module_tag": row.get("module_tag"),
            "latex_formulas": row.get("latex_formulas") or "",
            "raw_code": (row.get("raw_code") or "")[:2500],
            "semantic_summary": (row.get("semantic_summary") or "")[:1500],
            "score": 0.0,
        }
        if module_hint and item.get("module_tag") == module_hint:
            item["score"] = MODULE_BOOST
        out.append(item)
        if len(out) >= top_k:
            break
    # Re-sort with module boost already applied via insertion order of fused + boost flag
    out.sort(key=lambda r: -float(r.get("score") or 0))
    # Stable: put boosted first while preserving RRF among equals
    boosted = [r for r in out if module_hint and r.get("module_tag") == module_hint]
    rest = [r for r in out if r not in boosted]
    return (boosted + rest)[:top_k]


def _search_pg(
    query: str,
    query_vec: List[float],
    *,
    module_hint: Optional[str],
    top_k: int,
) -> List[dict]:
    from db.session import get_sync_engine
    from sqlalchemy import text

    engine = get_sync_engine()
    with engine.connect() as conn:
        vec_rows = []
        if query_vec:
            emb_lit = "[" + ",".join(f"{float(x):.8f}" for x in query_vec) + "]"
            vec_rows = conn.execute(
                text(
                    """
                    SELECT source_path, symbol_name, module_tag, latex_formulas,
                           LEFT(raw_code, 2500) AS raw_code,
                           LEFT(semantic_summary, 1500) AS semantic_summary,
                           1 - (embedding <=> CAST(:emb AS vector)) AS vec_score
                      FROM rag_knowledge_chunks
                     WHERE embedding IS NOT NULL
                     ORDER BY embedding <=> CAST(:emb AS vector)
                     LIMIT :lim
                    """
                ),
                {"emb": emb_lit, "lim": max(top_k * 4, 24)},
            ).mappings().all()
        fts_rows = conn.execute(
            text(
                """
                SELECT source_path, symbol_name, module_tag, latex_formulas,
                       LEFT(raw_code, 2500) AS raw_code,
                       LEFT(semantic_summary, 1500) AS semantic_summary,
                       ts_rank_cd(tsv, plainto_tsquery('english', :q)) AS fts_score
                  FROM rag_knowledge_chunks
                 WHERE tsv @@ plainto_tsquery('english', :q)
                 ORDER BY fts_score DESC
                 LIMIT :lim
                """
            ),
            {"q": query, "lim": max(top_k * 4, 24)},
        ).mappings().all()

    def as_dict(r) -> dict:
        return {
            "source_path": r["source_path"],
            "symbol_name": r["symbol_name"],
            "module_tag": r["module_tag"],
            "latex_formulas": r["latex_formulas"] or "",
            "raw_code": r["raw_code"] or "",
            "semantic_summary": r["semantic_summary"] or "",
        }

    by_key: Dict[str, dict] = {}
    vec_rank: List[str] = []
    for r in vec_rows:
        d = as_dict(r)
        k = _row_key(d)
        by_key[k] = d
        vec_rank.append(k)
    fts_rank: List[str] = []
    for r in fts_rows:
        d = as_dict(r)
        k = _row_key(d)
        by_key.setdefault(k, d)
        fts_rank.append(k)

    fused = _rrf_fuse([vec_rank, fts_rank])
    scored: List[tuple[float, dict]] = []
    for rank, key in enumerate(fused, start=1):
        item = dict(by_key[key])
        base = 1.0 / (RRF_K + rank)
        if module_hint and item.get("module_tag") == module_hint:
            base += MODULE_BOOST
        item["score"] = base
        scored.append((base, item))
    scored.sort(key=lambda x: -x[0])
    return [it for _, it in scored[:top_k]]


def hybrid_search(
    query: str,
    *,
    module_hint: Optional[str] = None,
    top_k: int = 6,
    query_vec: Optional[List[float]] = None,
) -> List[dict]:
    """Hybrid RRF search; ``query_vec`` injectable for tests."""
    q = (query or "").strip()
    if not q:
        return []
    settings = get_storage_settings()
    if query_vec is None:
        try:
            query_vec = gemini_client.embed_query(q)
        except Exception as e:
            log.warning("embed_query failed, lexical-only fallback: %s", e)
            query_vec = []

    if settings.use_postgres:
        try:
            # Empty query_vec → Postgres FTS-only (Cloud Run without local ST).
            return _search_pg(q, query_vec or [], module_hint=module_hint, top_k=top_k)
        except Exception as e:
            log.warning("pg hybrid search failed: %s", e)

    if not query_vec:
        # lexical only on fallback store
        rows = _load_fallback()
        keys = _lexical_rank(q, rows, top_k=top_k * 2)
        by_key = {_row_key(r): r for r in rows}
        out = []
        for k in keys:
            r = by_key.get(k)
            if not r:
                continue
            item = {
                "source_path": r.get("source_path"),
                "symbol_name": r.get("symbol_name"),
                "module_tag": r.get("module_tag"),
                "latex_formulas": r.get("latex_formulas") or "",
                "raw_code": (r.get("raw_code") or "")[:2500],
                "semantic_summary": (r.get("semantic_summary") or "")[:1500],
                "score": MODULE_BOOST if module_hint and r.get("module_tag") == module_hint else 0.0,
            }
            out.append(item)
        out.sort(key=lambda r: -float(r.get("score") or 0))
        return out[:top_k]

    return _search_fallback(q, query_vec, module_hint=module_hint, top_k=top_k)
