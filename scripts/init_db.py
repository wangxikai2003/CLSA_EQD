#!/usr/bin/env python3
"""Idempotent Cloud SQL schema initialization.

Usage:
  DATABASE_URL=postgresql+psycopg://... PYTHONPATH=backend python scripts/init_db.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
SCHEMA = BACKEND / "db" / "schema.sql"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> int:
    from config.storage_config import get_storage_settings
    from db.session import get_sync_engine, normalize_sync_dsn

    settings = get_storage_settings()
    if not settings.DATABASE_URL:
        print("DATABASE_URL is unset; nothing to initialize.", file=sys.stderr)
        return 1
    if not SCHEMA.exists():
        print(f"Schema file missing: {SCHEMA}", file=sys.stderr)
        return 1

    sql = SCHEMA.read_text(encoding="utf-8")
    dsn = normalize_sync_dsn(settings.DATABASE_URL)
    print(f"Applying schema to {dsn.split('@')[-1]} …")
    engine = get_sync_engine()
    with engine.begin() as conn:
        # Execute statement-by-statement so IF NOT EXISTS works cleanly.
        for stmt in _split_sql(sql):
            conn.exec_driver_sql(stmt)
    print("Schema applied OK.")
    return 0


def _split_sql(script: str) -> list[str]:
    stmts: list[str] = []
    buf: list[str] = []
    for line in script.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buf.append(line)
        if stripped.endswith(";"):
            stmts.append("\n".join(buf).rstrip().rstrip(";"))
            buf = []
    if buf:
        stmts.append("\n".join(buf))
    return [s for s in stmts if s.strip()]


if __name__ == "__main__":
    raise SystemExit(main())
