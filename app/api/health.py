"""Health and readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.core import config
from app.db.migrations import db_healthcheck

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check():
    return {"status": "ok"}


@router.get("/ready")
async def readiness_check():
    db_ok = db_healthcheck()
    return {"status": "ready" if db_ok and config.DB_PATH.exists() else "not_ready", "db_exists": config.DB_PATH.exists()}
