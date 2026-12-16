import importlib
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Point SANDBOX_DIR to a fresh temporary directory and reload app modules."""
    monkeypatch.setenv("SANDBOX_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    import app.core.config as config
    import app.services.database as database
    import app.services.cv_vault as cv_vault
    import app.services.guardrails as guardrails
    import app.services.langfuse_eval as langfuse_eval
    import app.services.evals as evals
    import app.services.voice_engine as voice_engine
    import app.agents.llm_router as llm_router
    import app.agents.orchestrator as orchestrator
    import app.api.routes_pages as routes_pages
    import app.api.routes_workspace as routes_workspace
    import app.api.routes_cv as routes_cv
    import app.api.routes_agents as routes_agents
    import app.main as main_mod

    for mod in (
        config,
        database,
        cv_vault,
        guardrails,
        langfuse_eval,
        evals,
        voice_engine,
        llm_router,
        orchestrator,
        routes_pages,
        routes_workspace,
        routes_cv,
        routes_agents,
        main_mod,
    ):
        importlib.reload(mod)

    database.init_db()
    return {
        "config": config,
        "database": database,
        "cv_vault": cv_vault,
        "guardrails": guardrails,
        "langfuse_eval": langfuse_eval,
        "evals": evals,
        "voice_engine": voice_engine,
        "llm_router": llm_router,
        "agents": orchestrator,
        "main": main_mod,
        "client": TestClient(main_mod.app),
        "vault": tmp_path / "vault",
    }
