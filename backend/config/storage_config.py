"""Cloud-native storage settings (Cloud SQL + GCS) with local fallback."""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class StorageSettings(BaseSettings):
    """Env-driven storage configuration.

    When ``DATABASE_URL`` or ``GCS_BUCKET_NAME`` is unset and
    ``ENABLE_LOCAL_FALLBACK`` is True, callers should use local ``data/`` files
    so offline dev / CI work without GCP credentials.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    DATABASE_URL: Optional[str] = Field(
        default=None,
        description=(
            "PostgreSQL DSN. TCP: postgresql+asyncpg://user:pass@host:5432/db "
            "or Cloud SQL Unix socket: "
            "postgresql+asyncpg://user:pass@/dbname?host=/cloudsql/PROJECT:REGION:INSTANCE"
        ),
    )
    GCS_BUCKET_NAME: Optional[str] = Field(
        default=None,
        description="GCS bucket name, e.g. clsa-eqd-data",
    )
    GCS_MARKET_PREFIX: str = Field(default="market/")
    GCS_CACHE_PREFIX: str = Field(default="qis_cache/")
    ENGINE_VERSION: str = Field(default="v1.0.0")
    LOCAL_CACHE_DIR: str = Field(default="/tmp/clsa_eqd_cache")
    ENABLE_LOCAL_FALLBACK: bool = Field(default=True)

    @property
    def use_postgres(self) -> bool:
        url = (self.DATABASE_URL or "").strip()
        if url:
            return True
        return False

    @property
    def use_gcs(self) -> bool:
        return bool((self.GCS_BUCKET_NAME or "").strip())

    @property
    def local_fallback_active(self) -> bool:
        """True when cloud backends are missing and fallback is allowed."""
        if not self.ENABLE_LOCAL_FALLBACK:
            return False
        return not self.use_postgres or not self.use_gcs


@lru_cache(maxsize=1)
def get_storage_settings() -> StorageSettings:
    return StorageSettings()


def reset_storage_settings_cache() -> None:
    """Clear cached settings (tests / env reloads)."""
    get_storage_settings.cache_clear()
