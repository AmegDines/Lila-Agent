import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Point config/database/CV vault at a fresh temp vault and reload modules.

    ``app.core.config`` calls ``load_dotenv(override=True)`` at import time, so
    after reloading it we explicitly patch its path/key attributes. That keeps
    every test isolated from the real ``sandbox_vault`` directory.
    """
    vault = (tmp_path / "vault").resolve()
    monkeypatch.setenv("SANDBOX_DIR", str(vault))
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    import app.core.config as config

    config.BASE_SANDBOX = vault
    config.CV_STORE_DIR = (vault / "cv_store").resolve()
    config.CHROMA_DIR = (vault / "chroma_db").resolve()
    config.DB_PATH = (vault / "agent_state.db").resolve()
    config.GROQ_API_KEY = "test-groq-key"
    config.GEMINI_API_KEY = "test-gemini-key"
    for directory in (config.BASE_SANDBOX, config.CV_STORE_DIR, config.CHROMA_DIR):
        directory.mkdir(parents=True, exist_ok=True)

    module_names = (
        "app.core.logging",
        "app.core.security",
        "app.core.dates",
        "app.db.connection",
        "app.db.migrations",
        "app.db.repository",
        "app.db",
        "app.services.database",
        "app.services.cv_vault",
        "app.services.guardrails",
        "app.services.langfuse_eval",
        "app.services.evals",
        "app.services.voice_engine",
        "app.services.llm_router",
        "app.agents.llm_router",
        "app.services.task_planner",
        "app.services.analytics",
        "app.services.interview_engine",
        "app.agents.orchestrator",
        "app.api.deps",
        "app.api.health",
        "app.api.pages",
        "app.api.tasks",
        "app.api.cv",
        "app.api.evals",
        "app.api.analyze",
        "app.api.interview",
        "app.api.chat",
        "app.main",
    )
    modules = {}
    for name in module_names:
        mod = importlib.import_module(name)
        if name != "app.main":  # main imports everything; reload it last
            importlib.reload(mod)
        modules[name] = mod
    importlib.reload(modules["app.main"])

    database = modules["app.services.database"]
    database.init_db()

    return {
        "config": config,
        "database": database,
        "cv_vault": modules["app.services.cv_vault"],
        "guardrails": modules["app.services.guardrails"],
        "langfuse_eval": modules["app.services.langfuse_eval"],
        "evals": modules["app.services.evals"],
        "voice_engine": modules["app.services.voice_engine"],
        "llm_router": modules["app.services.llm_router"],
        "agents": modules["app.agents.orchestrator"],
        "task_planner": modules["app.services.task_planner"],
        "analytics": modules["app.services.analytics"],
        "interview_engine": modules["app.services.interview_engine"],
        "db_repo": modules["app.db.repository"],
        "dates": modules["app.core.dates"],
        "main": modules["app.main"],
        "client": TestClient(modules["app.main"].app),
        "vault": vault,
    }
