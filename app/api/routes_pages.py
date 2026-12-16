from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.core.config import DB_PATH, STATIC_DIR

router = APIRouter(tags=["pages"])


@router.get("/")
async def serve_index():
    return FileResponse(STATIC_DIR / "index.html")


@router.get("/interview")
async def serve_interview():
    return FileResponse(STATIC_DIR / "interview.html")


@router.get("/health")
async def health_check():
    return {"status": "ok"}


@router.get("/ready")
async def readiness_check():
    return {"status": "ready", "db_exists": DB_PATH.exists()}
