"""FastAPI application entrypoint and factory."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.routes_agents import router as agents_router
from app.api.routes_cv import router as cv_router
from app.api.routes_pages import router as pages_router
from app.api.routes_workspace import router as workspace_router
from app.core.config import STATIC_DIR
from app.core.logging import configure_logging
from app.core.security import SecurityHeadersMiddleware
from app.services.database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    init_db()
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title="Lila — Sandboxed Voice AI Agent",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.add_middleware(SecurityHeadersMiddleware)
    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    application.include_router(pages_router)
    application.include_router(workspace_router)
    application.include_router(cv_router)
    application.include_router(agents_router)
    return application


app = create_app()
