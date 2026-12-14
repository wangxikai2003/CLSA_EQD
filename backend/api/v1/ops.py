"""Ops endpoints: live data sync / status (token-gated)."""
from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter, Header, HTTPException

router = APIRouter(tags=["ops"])


def _check_ops_token(x_ops_token: Optional[str]) -> None:
    expected = (
        os.environ.get("OPS_SYNC_TOKEN")
        or os.environ.get("DATA_RELOAD_TOKEN")
        or ""
    ).strip()
    if not expected:
        raise HTTPException(503, "ops token not configured")
    if not x_ops_token or x_ops_token.strip() != expected:
        raise HTTPException(401, "invalid ops token")


@router.post("/api/v1/ops/sync-live")
def sync_live(x_ops_token: Optional[str] = Header(default=None, alias="X-Ops-Token")):
    _check_ops_token(x_ops_token)
    from storage.live_sync import sync_live_from_gcs

    return sync_live_from_gcs(force=True)


@router.get("/api/v1/ops/data-status")
def data_status(x_ops_token: Optional[str] = Header(default=None, alias="X-Ops-Token")):
    _check_ops_token(x_ops_token)
    from data_paths import describe

    return describe()
