import io
import math
import struct
import wave
from unittest.mock import AsyncMock, MagicMock, patch
import pytest


def _make_wav(duration_s=0.4, freq=440.0, amplitude=0.2, sample_rate=16000):
    """Create a small mono 16-bit PCM WAV clip for STT tests."""
    frames = bytearray()
    count = int(sample_rate * duration_s)
    for i in range(count):
        sample = int(amplitude * 32767 * math.sin(2 * math.pi * freq * i / sample_rate))
        frames.extend(struct.pack("<h", sample))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))
    return buf.getvalue()


def _silent_wav(duration_s=1.0, sample_rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x00\x00" * int(sample_rate * duration_s))
    return buf.getvalue()


def test_safe_sandbox_path_blocks_traversal(isolated_env):
    config = isolated_env["config"]
    valid = config.safe_sandbox_path("my_resume.pdf")
    assert valid.name == "my_resume.pdf"

    for bad in ("", "a/b.pdf", "a\\b.pdf", "../evil.txt", "..", ".", "C:evil.txt", "bad\x00.pdf"):
        with pytest.raises((ValueError, PermissionError)):
            config.safe_sandbox_path(bad)


def test_database_crud_and_analytics(isolated_env):
    db = isolated_env["database"]
    db.save_weekly_goal("Finish system design", 10.0)
    goals = db.get_active_weekly_goals()
    assert len(goals) == 1
    assert goals[0]["goal_text"] == "Finish system design"

    db.save_tasks([
        {"title": "Study SQL joins", "priority_rank": 1, "estimated_mins": 60, "rationale": "Core skill"},
        {"title": "Review Docker", "priority_rank": 2, "estimated_mins": 30, "rationale": "Infra"},
    ])
    tasks = db.get_today_tasks()
    assert len(tasks) == 2
    assert tasks[0]["status"] == "pending"

    archived = db.toggle_task_status(tasks[0]["id"], True)
    assert archived is not None
    assert archived["title"] == "Study SQL joins"
    tasks_after = db.get_today_tasks()
    assert len(tasks_after) == 1
    assert all(t["status"] == "pending" for t in tasks_after)
    archived_rows = db.get_completed_tasks()
    assert len(archived_rows) == 1
    assert archived_rows[0]["title"] == "Study SQL joins"

    db.save_interview_turn(
        session_id="sess1",
        cv_filename="cv.txt",
        jd_summary="Backend Engineer",
        level=2,
        question="Explain indexing.",
        user_answer="B-trees speed up lookups.",
        score=8,
        feedback="Good concise answer.",
        cv_suggestions="Add latency metrics.",
    )
    analytics = db.get_7day_analytics()
    assert len(analytics["tasks"]) == 2
    assert len(analytics["interviews"]) == 1

    db.delete_task(tasks_after[0]["id"])
    assert len(db.get_today_tasks()) == 0
    db.delete_weekly_goal(goals[0]["id"])
    assert len(db.get_active_weekly_goals()) == 0


def test_cv_vault_upload_match_and_delete(isolated_env):
    vault = isolated_env["cv_vault"]
    vault.store_cv("backend_cv.txt", b"Python FastAPI PostgreSQL Docker Kubernetes microservices")
    vault.store_cv("frontend_cv.md", b"# Frontend\nReact TypeScript CSS Tailwind Accessibility")

    assert vault.list_stored_cvs() == ["backend_cv.txt", "frontend_cv.md"]
    assert "FastAPI" in vault.get_cv_text("backend_cv.txt")

    matched, _, score = vault.match_best_cv_for_jd("Looking for a Python FastAPI Docker engineer")
    assert matched == "backend_cv.txt"
    assert 0.0 <= score <= 100.0

    vault.delete_cv("backend_cv.txt")
    assert vault.list_stored_cvs() == ["frontend_cv.md"]

    with pytest.raises(ValueError):
        vault.store_cv("malware.exe", b"MZ")
    with pytest.raises(ValueError):
        vault.store_cv("empty.txt", b"   ")


def test_llm_router_fallback(isolated_env):
    router = isolated_env["llm_router"]
    agents = isolated_env["agents"]

    expected = agents.IntentClassification(intent="add_daily_tasks")
    with patch.object(router, "_groq_result", side_effect=RuntimeError("Groq down")), \
         patch.object(router, "_gemini_result", return_value=expected) as gem:
        res = router.generate_structured("sys", "prompt", agents.IntentClassification, "openai/gpt-oss-20b")
        assert res.intent == "add_daily_tasks"
        assert gem.called


def test_llm_router_retries_gemini_transient_error_with_fallback_model(isolated_env, monkeypatch):
    router = isolated_env["llm_router"]
    agents = isolated_env["agents"]
    config = isolated_env["config"]
    config.GROQ_API_KEY = ""
    config.GEMINI_API_KEY = "test-gemini-key"
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")

    expected = agents.IntentClassification(intent="add_daily_tasks")
    with patch.object(
        router,
        "_genai_api_error_status",
        return_value=503,
    ), patch.object(
        router,
        "_gemini_result",
        side_effect=[RuntimeError("503 UNAVAILABLE"), expected],
    ) as gemini:
        result = router.generate_structured(
            "sys", "prompt", agents.IntentClassification, "openai/gpt-oss-20b"
        )

    assert result == expected
    assert gemini.call_count == 2
    assert gemini.call_args_list[1].kwargs["model"] == "gemini-2.5-flash"


def test_llm_router_hides_provider_details_when_all_providers_fail(isolated_env, monkeypatch):
    router = isolated_env["llm_router"]
    agents = isolated_env["agents"]
    config = isolated_env["config"]
    config.GROQ_API_KEY = ""
    config.GEMINI_API_KEY = "test-gemini-key"
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")

    with patch.object(router, "_genai_api_error_status", return_value=503), patch.object(
        router,
        "_gemini_result",
        side_effect=RuntimeError("503 UNAVAILABLE raw provider detail"),
    ):
        with pytest.raises(
            router.AIProviderUnavailable,
            match="AI provider is temporarily busy",
        ) as error:
            router.generate_structured(
                "sys", "prompt", agents.IntentClassification, "openai/gpt-oss-20b"
            )

    assert "raw provider detail" not in str(error.value)


def test_agents_end_to_end_with_mocked_llm(isolated_env):
    agents = isolated_env["agents"]
    db = isolated_env["database"]
    vault = isolated_env["cv_vault"]
    vault.store_cv("alex_cv.txt", b"Senior Python Backend Engineer with FastAPI and SQL experience.")

    def fake_generate(system, prompt, schema, model):
        if schema is agents.IntentClassification:
            return agents.IntentClassification(intent="add_daily_tasks")
        if schema is agents.WeeklyGoalExtraction:
            return agents.WeeklyGoalExtraction(
                goals=[agents.GoalItem(goal_text="Master SQL", target_hours=8.0)],
                voice_summary="Added your SQL weekly goal.",
                reply_markdown="Saved weekly goal: **Master SQL**.",
            )
        if schema is agents.DailyPlanOutput:
            return agents.DailyPlanOutput(
                prioritized_tasks=[
                    agents.TaskItem(title="Practice window functions", priority_rank=1, estimated_mins=60, rationale="High impact")
                ],
                voice_summary="Scheduled 1 priority task.",
                reply_markdown="1. **Practice window functions** (60m)",
            )
        if schema is agents.WeeklyReportOutput:
            return agents.WeeklyReportOutput(
                completion_pct=75.0,
                areas_to_improve=["System design depth"],
                next_week_plan=["Run 2 mock interviews"],
                voice_summary="You completed 75 percent of tasks.",
                reply_markdown="## Weekly Report\nCompletion: 75%",
            )
        if schema is agents.GeneralChatOutput:
            return agents.GeneralChatOutput(
                voice_summary="Here is your advice.",
                reply_markdown="Focus on high-impact projects.",
            )
        if schema is agents.InterviewStepOutput:
            return agents.InterviewStepOutput(
                evaluation_score=8,
                answer_feedback="Solid explanation of indexing.",
                cv_update_suggestions=["Quantify query speedup by 40%."],
                next_question="How would you shard a multi-tenant database?",
                voice_summary="Good answer. Next: how would you shard a multi-tenant database?",
            )
        raise AssertionError(f"Unexpected schema {schema}")

    with patch("app.agents.orchestrator.generate_structured", side_effect=fake_generate):
        assert agents.route_user_utterance("Add SQL task").intent == "add_daily_tasks"
        agents.run_weekly_goal_agent("Master SQL 8h")
        assert len(db.get_active_weekly_goals()) == 1

        agents.run_daily_planner_agent("Practice window functions")
        assert len(db.get_today_tasks()) == 1

        report = agents.run_weekly_analyst_agent()
        assert report.completion_pct == 75.0

        chat = agents.run_general_chat_agent("Any tips?")
        assert "high-impact" in chat.reply_markdown

        cv_name, score, step = agents.run_interview_coach_agent(
            session_id="s1",
            jd_text="Python Backend Engineer",
            level=2,
            user_answer="I use B-tree indexes.",
            last_question="How do you optimize SQL?",
        )
        assert cv_name == "alex_cv.txt"
        assert step.evaluation_score == 8
        assert len(db.get_7day_analytics()["interviews"]) == 1


def test_voice_engine_transcribe_and_tts(isolated_env):
    ve = isolated_env["voice_engine"]
    tone = _make_wav()
    mock_client = MagicMock()
    mock_client.audio.transcriptions.create.return_value = "  hello world  "
    with patch.object(ve, "groq_client", mock_client):
        text = ve.transcribe_audio(tone, "clip.webm")
        assert text == "hello world"
        mock_client.audio.transcriptions.create.assert_called_once()

    with pytest.raises(ValueError):
        ve.transcribe_audio(b"", "empty.webm")

    # Silent / too-short audio is rejected before calling Whisper.
    silent_client = MagicMock()
    with patch.object(ve, "groq_client", silent_client):
        with pytest.raises(ValueError):
            ve.transcribe_audio(_silent_wav(), "silent.wav")
        with pytest.raises(ValueError):
            ve.transcribe_audio(b"fake-audio", "clip.webm")
        silent_client.audio.transcriptions.create.assert_not_called()

    mock_client.audio.transcriptions.create.side_effect = RuntimeError("Error code: 401 - Invalid API Key")
    with patch.object(ve, "groq_client", mock_client):
        with pytest.raises(RuntimeError, match="Groq API key is invalid or expired"):
            ve.transcribe_audio(tone, "clip.webm")


def test_fastapi_endpoints(isolated_env):
    client = isolated_env["client"]
    agents = isolated_env["agents"]

    assert client.get("/").status_code == 200
    assert client.get("/interview").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json()["status"] == "ready"

    status = client.get("/api/status").json()
    assert status["status"] == "ok"
    assert status["groq_configured"] is True
    assert status["gemini_configured"] is True

    up = client.post("/api/cv/upload", files={"file": ("resume.txt", b"Python FastAPI SQL Docker", "text/plain")})
    assert up.status_code == 200
    assert "resume.txt" in up.json()["cvs"]

    match = client.post("/api/cv/match", data={"jd_text": "Python FastAPI"})
    assert match.status_code == 200
    assert match.json()["matched_cv"] == "resume.txt"

    fake_chat = agents.GeneralChatOutput(voice_summary="Happy to help, sir.", reply_markdown="Let us prepare, sir.")
    with patch("app.api.chat.route_user_utterance", return_value=agents.IntentClassification(intent="open_interview")), \
         patch("app.api.chat.run_general_chat_agent", return_value=fake_chat), \
         patch("app.api.chat.synthesize_speech_b64", new=AsyncMock(return_value=("", ""))):
        # LLM keyword guessing must never auto-navigate to the Interview view.
        guess_res = client.post("/api/chat", json={"message": "I have a mock interview coming up"})
        assert guess_res.status_code == 200
        assert guess_res.json()["open_interview_popup"] is False
        assert guess_res.json()["navigate_to"] is None

        explicit_res = client.post("/api/chat", json={"message": "open interview section"})
        assert explicit_res.status_code == 200
        assert explicit_res.json()["navigate_to"] == "interview"
        assert explicit_res.json()["open_interview_popup"] is False

    step_out = agents.InterviewStepOutput(
        evaluation_score=0,
        answer_feedback="",
        cv_update_suggestions=["Highlight FastAPI throughput."],
        next_question="Tell me about your FastAPI project.",
        voice_summary="Tell me about your FastAPI project.",
    )
    with patch("app.api.interview.run_interview_coach_agent", return_value=("resume.txt", 95.0, step_out)), \
         patch("app.api.interview.synthesize_speech_b64", new=AsyncMock(return_value=("", ""))):
        turn_res = client.post("/api/interview/turn", json={"jd_text": "Python Backend", "level": 1})
        assert turn_res.status_code == 200
        assert turn_res.json()["selected_cv"] == "resume.txt"
        assert turn_res.json()["next_question"] == "Tell me about your FastAPI project."

    del_res = client.delete("/api/cv/resume.txt")
    assert del_res.status_code == 200
    assert del_res.json()["cvs"] == []
