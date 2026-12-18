"""HTML page routes for the single-page workspace."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.core.config import STATIC_DIR

router = APIRouter(tags=["pages"])


@router.get("/")
async def serve_index():
    return FileResponse(STATIC_DIR / "index.html")


@router.get("/interview")
async def serve_interview_view():
    """Deep link to the in-tab Interview view (no pop-up windows)."""
    return FileResponse(STATIC_DIR / "index.html")
