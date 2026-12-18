"""FastAPI application entrypoint and factory."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import analyze, chat, cv, evals, health, interview, pages, tasks
from app.core.config import STATIC_DIR
from app.core.constants import APP_NAME, APP_VERSION
from app.core.logging import configure_logging
from app.core.security import SecurityHeadersMiddleware
from app.db.migrations import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    init_db()
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title=f"{APP_NAME} — Sandboxed Voice AI Agent",
        version=APP_VERSION,
        lifespan=lifespan,
    )
    application.add_middleware(SecurityHeadersMiddleware)
    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    application.include_router(pages.router)
    application.include_router(health.router)
    application.include_router(tasks.router)
    application.include_router(cv.router)
    application.include_router(evals.router)
    application.include_router(analyze.router)
    application.include_router(interview.router)
    application.include_router(chat.router)
    return application


app = create_app()
