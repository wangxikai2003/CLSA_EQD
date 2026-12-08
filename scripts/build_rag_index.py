#!/usr/bin/env python3
"""Build / refresh rag_knowledge_chunks (or data/rag_index_fallback.json).

Usage:
  XAI_API_KEY=... DATABASE_URL=... \\
    PYTHONPATH=backend python scripts/build_rag_index.py [--force] [--filter qis]

Uses xAI Grok for semantic cards + embeddings (not Cursor's chat key).
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Index CLSA_EQD code/docs into RAG store")
    ap.add_argument("--force", action="store_true", help="Re-embed even if content_hash matches")
    ap.add_argument(
        "--filter",
        action="append",
        default=[],
        help="Only paths containing this substring (repeatable)",
    )
    args = ap.parse_args()

    from config.storage_config import get_storage_settings
    from rag.indexer import build_index

    settings = get_storage_settings()
    if not settings.grok_ready:
        print("XAI_API_KEY is required (https://console.x.ai)", file=sys.stderr)
        return 1
    print(
        f"Indexing with {settings.INDEXER_MODEL_NAME} / embed {settings.EMBEDDING_MODEL_NAME}"
        f"@{settings.EMBEDDING_DIMS} → "
        f"{'PostgreSQL' if settings.use_postgres else 'data/rag_index_fallback.json'}"
    )
    stats = build_index(force=args.force, path_filter=args.filter or None)
    print(stats)
    return 0 if stats.get("failed", 0) == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
