"""SQLAlchemy sync/async engines for Cloud SQL PostgreSQL."""
from __future__ import annotations

from functools import lru_cache
from typing import Any
from urllib.parse import parse_qs, urlparse

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from config.storage_config import get_storage_settings


def _strip_driver(url: str) -> tuple[str, str]:
    """Return (scheme_without_driver, rest) from a SQLAlchemy-ish URL."""
    if "://" not in url:
        return "postgresql", url
    scheme, rest = url.split("://", 1)
    base = scheme.split("+", 1)[0]
    return base, rest


def normalize_async_dsn(url: str) -> str:
    """Force asyncpg driver; preserve Cloud SQL ``?host=/cloudsql/...``."""
    url = (url or "").strip()
    if not url:
        raise ValueError("DATABASE_URL is empty")
    base, rest = _strip_driver(url)
    if base not in ("postgresql", "postgres"):
        raise ValueError(f"Unsupported DATABASE_URL scheme: {base}")
    return f"postgresql+asyncpg://{rest}"


def normalize_sync_dsn(url: str) -> str:
    """Force psycopg (v3) driver for sync store paths."""
    url = (url or "").strip()
    if not url:
        raise ValueError("DATABASE_URL is empty")
    base, rest = _strip_driver(url)
    if base not in ("postgresql", "postgres"):
        raise ValueError(f"Unsupported DATABASE_URL scheme: {base}")
    return f"postgresql+psycopg://{rest}"


def cloudsql_socket_kwargs(url: str) -> dict[str, Any]:
    """Extract useful connect args (mostly for logging / diagnostics)."""
    parsed = urlparse(url.replace("postgresql+asyncpg://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    ))
    qs = parse_qs(parsed.query)
    host = (qs.get("host") or [None])[0]
    out: dict[str, Any] = {}
    if host and str(host).startswith("/cloudsql/"):
        out["cloudsql_instance"] = str(host).removeprefix("/cloudsql/")
        out["unix_socket"] = host
    return out


@lru_cache(maxsize=1)
def get_sync_engine() -> Engine:
    settings = get_storage_settings()
    if not settings.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")
    dsn = normalize_sync_dsn(settings.DATABASE_URL)
    return create_engine(dsn, pool_pre_ping=True, future=True)


@lru_cache(maxsize=1)
def get_async_engine() -> AsyncEngine:
    settings = get_storage_settings()
    if not settings.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")
    dsn = normalize_async_dsn(settings.DATABASE_URL)
    return create_async_engine(dsn, pool_pre_ping=True)


def reset_engines() -> None:
    get_sync_engine.cache_clear()
    get_async_engine.cache_clear()


def dispose_engines() -> None:
    """Dispose pooled connections then clear LRU caches (app shutdown)."""
    for getter in (get_sync_engine, get_async_engine):
        try:
            eng = getter()
        except Exception:
            continue
        try:
            eng.dispose()
        except Exception:
            pass
    reset_engines()


def get_sync_connection():
    """Return a SQLAlchemy Connection (caller must close / context-manage)."""
    return get_sync_engine().connect()
