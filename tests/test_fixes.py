import re
import sqlite3
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.core import dates

REF = "2026-12-18"  # Friday
HEADERS = {"X-Client-Date": REF}


def _tts_patch():
    return patch("app.api.chat.synthesize_speech_b64", new=AsyncMock(return_value=("", "")))


def test_chat_remove_multiple_tasks_clears_sqlite_plan_and_dashboard(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    repo = isolated_env["db_repo"]
    tasks = db.save_tasks(
        [
            {
                "title": "Read FastAPI async docs",
                "priority_rank": 1,
                "task_date": REF,
            },
            {
                "title": "Implement async endpoint example",
                "priority_rank": 2,
                "task_date": REF,
            },
        ],
        reference_date=REF,
    )
    titles = {task["title"] for task in tasks}

    with _tts_patch(), \
         patch("app.api.chat.route_user_utterance") as mock_route, \
         patch("app.api.chat.repo.delete_task", wraps=repo.delete_task) as mock_delete:
        response = client.post(
            "/api/chat",
            json={
                "message": (
                    "remove Read FastAPI async docs and "
                    "Implement async endpoint example"
                ),
                "session_id": "delete-regression",
                "client_date": REF,
            },
            headers=HEADERS,
        )

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "task_delete"
    assert body["deleted_count"] == 2
    assert {row["title"] for row in body["deleted_tasks"]} == titles
    assert body["tasks"] == []
    assert all(repo.get_task_by_id(task["id"]) is None for task in tasks)
    assert sorted(call.args[0] for call in mock_delete.call_args_list) == sorted(
        task["id"] for task in tasks
    )
    mock_route.assert_not_called()

    with _tts_patch():
        plan_response = client.post(
            "/api/chat",
            json={
                "message": "show task list for today",
                "session_id": "delete-regression",
                "client_date": REF,
            },
            headers=HEADERS,
        )
    assert plan_response.status_code == 200
    assert plan_response.json()["task_plan"]["tasks"] == []
    for title in titles:
        assert title not in plan_response.json()["reply_markdown"]
        assert all(title not in task["title"] for task in plan_response.json()["task_plan"]["tasks"])

    dashboard_tasks = client.get("/api/tasks", headers=HEADERS)
    assert dashboard_tasks.status_code == 200
    assert dashboard_tasks.json()["tasks"] == []
    for title in titles:
        assert all(title not in task["title"] for task in dashboard_tasks.json()["tasks"])


@pytest.mark.parametrize(
    ("command", "expected_title"),
    [
        ("remove task number 2", "Implement async endpoint example"),
        ("delete #1", "Read FastAPI async docs"),
    ],
)
def test_chat_delete_task_number_uses_today_plan_position(isolated_env, command, expected_title):
    db = isolated_env["database"]
    client = isolated_env["client"]
    tasks = db.save_tasks(
        [
            {"title": "Read FastAPI async docs", "priority_rank": 1, "task_date": REF},
            {"title": "Implement async endpoint example", "priority_rank": 2, "task_date": REF},
        ],
        reference_date=REF,
    )

    with _tts_patch():
        response = client.post(
            "/api/chat",
            json={"message": command, "client_date": REF},
            headers=HEADERS,
        )

    assert response.status_code == 200
    body = response.json()
    assert body["deleted_count"] == 1
    assert [task["title"] for task in body["deleted_tasks"]] == [expected_title]
    assert [task["title"] for task in body["tasks"]] == [
        task["title"] for task in tasks if task["title"] != expected_title
    ]


def test_chat_clear_today_uses_dashboard_delete_function(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    repo = isolated_env["db_repo"]
    tasks = db.save_tasks(
        [
            {"title": "Task Alpha", "priority_rank": 1, "task_date": REF},
            {"title": "Task Beta", "priority_rank": 2, "task_date": REF},
        ],
        reference_date=REF,
    )

    with _tts_patch(), patch(
        "app.api.chat.repo.delete_task", wraps=repo.delete_task
    ) as mock_delete:
        response = client.post(
            "/api/chat",
            json={"message": "clear today's list", "client_date": REF},
            headers=HEADERS,
        )

    assert response.status_code == 200
    assert response.json()["deleted_count"] == 2
    assert sorted(call.args[0] for call in mock_delete.call_args_list) == sorted(
        task["id"] for task in tasks
    )
    assert response.json()["tasks"] == []


def test_chat_remove_all_tasks_bypasses_structured_generation(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    db.save_tasks(
        [
            {"title": "Task Alpha", "priority_rank": 1, "task_date": REF},
            {"title": "Task Beta", "priority_rank": 2, "task_date": REF},
        ],
        reference_date=REF,
    )

    with _tts_patch(), patch(
        "app.agents.orchestrator.generate_structured",
        side_effect=AssertionError("delete commands must not call the LLM"),
    ) as generate_structured:
        response = client.post(
            "/api/chat",
            json={
                "message": "remove all tasks",
                "session_id": "sess-test-123",
                "client_date": REF,
            },
            headers=HEADERS,
        )

    assert response.status_code == 200
    assert response.json()["deleted_count"] == 2
    assert response.json()["tasks"] == []
    generate_structured.assert_not_called()


def test_chat_returns_service_unavailable_for_ai_provider_failures(isolated_env):
    client = isolated_env["client"]
    from app.api.chat import AIProviderUnavailable

    with patch(
        "app.api.chat.route_user_utterance",
        side_effect=AIProviderUnavailable(
            "AI provider is temporarily busy. Please try again."
        ),
    ):
        response = client.post(
            "/api/chat",
            json={"message": "Hello", "client_date": REF},
            headers=HEADERS,
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "AI provider is temporarily busy. Please try again."


# ---------------------------------------------------------------------------
# Fix 1: task completion + lossless SQLite archive + persistent undo
# ---------------------------------------------------------------------------

def test_chat_complete_and_undo_losslessly_round_trips(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    repo = isolated_env["db_repo"]

    saved = db.save_tasks(
        [
            {
                "title": "Practice SQL window functions",
                "priority_rank": 1,
                "estimated_mins": 60,
                "rationale": "Core analytics skill",
                "task_date": REF,
            },
            {
                "title": "Review Docker networking",
                "priority_rank": 2,
                "estimated_mins": 30,
                "rationale": "Deployment readiness",
                "task_date": REF,
            },
        ],
        reference_date=REF,
    )
    target = saved[0]
    assert len(repo.get_task_records()) == 2

    with _tts_patch():
        res = client.post(
            "/api/chat",
            json={"message": "complete SQL window functions", "session_id": "s1", "client_date": REF},
            headers=HEADERS,
        )
    assert res.status_code == 200
    body = res.json()
    assert body["intent"] == "task_complete"
    assert body["completed_task"]["title"] == target["title"]
    assert target["title"] in body["reply_markdown"]
    assert "undo" in body["reply_markdown"].lower()
    assert body["open_interview_popup"] is False
    assert "performance" not in body
    assert [t["title"] for t in body["tasks"]] == ["Review Docker networking"]
    assert [t["title"] for t in body["active_tasks"]] == ["Review Docker networking"]

    # Active table no longer has the completed task; archive preserves every field.
    active_ids = [t["id"] for t in db.get_today_tasks(REF)]
    assert target["id"] not in active_ids
    archived = db.get_completed_tasks()
    assert len(archived) == 1
    row = archived[0]
    assert row["original_task_id"] == target["id"]
    assert row["task_date"] == REF
    assert row["title"] == target["title"]
    assert row["priority_rank"] == target["priority_rank"]
    assert row["estimated_mins"] == target["estimated_mins"]
    assert row["rationale"] == target["rationale"]
    assert row["created_at"] == target["created_at"]
    assert row["completed_at"]
    assert row["undone_at"] is None

    # Undo restores identical metadata/id and marks archive row undone.
    with _tts_patch():
        undo_res = client.post(
            "/api/chat",
            json={"message": "undo", "session_id": "s1", "client_date": REF},
            headers=HEADERS,
        )
    assert undo_res.status_code == 200
    undo_body = undo_res.json()
    assert undo_body["intent"] == "task_undo"
    restored = undo_body["restored_task"]
    assert restored["title"] == target["title"]
    assert restored["task_date"] == REF
    assert restored["priority_rank"] == target["priority_rank"]
    assert restored["estimated_mins"] == target["estimated_mins"]
    assert restored["rationale"] == target["rationale"]
    assert restored["created_at"] == target["created_at"]
    assert restored["id"] == target["id"]
    assert target["title"] in undo_body["reply_markdown"]
    assert {t["title"] for t in undo_body["active_tasks"]} == {
        "Practice SQL window functions",
        "Review Docker networking",
    }

    active_again = db.get_today_tasks(REF)
    assert target["id"] in [t["id"] for t in active_again]
    assert db.get_completed_tasks() == []
    assert len(db.get_completed_tasks(include_undone=True)) == 1
    assert db.get_completed_tasks(include_undone=True)[0]["undone_at"] is not None

    # No further undo is available.
    with _tts_patch():
        none_res = client.post(
            "/api/chat",
            json={"message": "undo last task", "client_date": REF},
            headers=HEADERS,
        )
    assert none_res.status_code == 200
    assert none_res.json()["restored_task"] is None
    assert "no completed task" in none_res.json()["reply_markdown"].lower()


def test_chat_persists_turns_and_passes_history_and_active_tasks(isolated_env):
    repo = isolated_env["db_repo"]
    client = isolated_env["client"]
    task = repo.save_tasks(
        [{"title": "Review SQL", "task_date": REF, "priority_rank": 1}],
        reference_date=REF,
    )[0]
    agents = isolated_env["agents"]
    reply = agents.GeneralChatOutput(
        voice_summary="I can help, sir.",
        reply_markdown="I can help, sir.",
    )

    with patch(
        "app.api.chat.route_user_utterance",
        return_value=agents.IntentClassification(intent="general_chat"),
    ) as route, patch(
        "app.api.chat.run_general_chat_agent", return_value=reply
    ) as chat, _tts_patch():
        for message in ("First turn", "Second turn"):
            response = client.post(
                "/api/chat",
                json={"message": message, "session_id": "history-session", "client_date": REF},
                headers=HEADERS,
            )
            assert response.status_code == 200

    history = repo.get_chat_history("history-session", limit=8)
    assert [(item["role"], item["content"]) for item in history] == [
        ("user", "First turn"),
        ("assistant", "I can help, sir."),
        ("user", "Second turn"),
        ("assistant", "I can help, sir."),
    ]
    assert route.call_args.kwargs["conversation_history"] == history[:2]
    assert chat.call_args.kwargs["conversation_history"] == history[:2]
    task_summary = f"- {task['id']} | Review SQL | {REF}"
    assert task_summary in route.call_args.kwargs["active_task_summary"]
    assert task_summary in chat.call_args.kwargs["active_task_summary"]
    assert repo.get_chat_history("other-session") == []


def test_undo_stack_and_toggle_api(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]

    tasks = db.save_tasks(
        [
            {"title": "Task Alpha", "priority_rank": 1, "estimated_mins": 45, "task_date": REF},
            {"title": "Task Beta", "priority_rank": 2, "estimated_mins": 25, "task_date": REF},
        ],
        reference_date=REF,
    )
    first_id, second_id = tasks[0]["id"], tasks[1]["id"]

    r1 = client.post("/api/tasks/toggle", json={"task_id": first_id, "completed": True}, headers=HEADERS)
    assert r1.status_code == 200
    assert r1.json()["completed_task"]["title"] == "Task Alpha"
    assert [t["id"] for t in r1.json()["tasks"]] == [second_id]

    r2 = client.post("/api/tasks/toggle", json={"task_id": second_id, "completed": True}, headers=HEADERS)
    assert r2.json()["completed_task"]["title"] == "Task Beta"
    assert r2.json()["tasks"] == []

    u1 = client.post("/api/tasks/undo", headers=HEADERS).json()
    assert u1["restored_task"]["title"] == "Task Beta"
    u2 = client.post("/api/tasks/undo", headers=HEADERS).json()
    assert u2["restored_task"]["title"] == "Task Alpha"
    assert {t["id"] for t in db.get_today_tasks(REF)} == {first_id, second_id}
    assert db.get_completed_tasks() == []

    # Generic "done" completes the highest-priority remaining task by default.
    with _tts_patch():
        done = client.post(
            "/api/chat",
            json={"message": "done", "client_date": REF},
            headers=HEADERS,
        ).json()
    assert done["intent"] == "task_complete"
    assert done["completed_task"]["title"] == "Task Alpha"
    assert "Task Alpha" in done["reply_markdown"]


def test_complete_unknown_task_reports_without_mutation(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    db.save_tasks([{"title": "Read FastAPI docs", "priority_rank": 1, "task_date": REF}], reference_date=REF)
    with _tts_patch():
        res = client.post("/api/chat", json={"message": "complete nonexistent quantum task", "client_date": REF}, headers=HEADERS)
    body = res.json()
    assert body["intent"] == "task_complete"
    assert body["completed_task"] is None
    assert "could not find" in body["reply_markdown"].lower()
    assert len(db.get_today_tasks(REF)) == 1


# ---------------------------------------------------------------------------
# Fix 2: voice auto-stop / no auto-restart (static frontend contract)
# ---------------------------------------------------------------------------

def test_voice_frontend_auto_stop_contract():
    root = Path(__file__).resolve().parent.parent
    voice_js = (root / "static" / "js" / "voice.js").read_text(encoding="utf-8")
    interview_js = (root / "static" / "js" / "views" / "interview.js").read_text(encoding="utf-8")
    chat_js = (root / "static" / "js" / "views" / "chat.js").read_text(encoding="utf-8")
    index_html = (root / "static" / "index.html").read_text(encoding="utf-8")

    assert "rec.continuous = false" in voice_js
    assert "rec.interimResults = true" in voice_js
    assert "SILENCE_MS = 1700" in voice_js
    assert ".stop()" in voice_js
    assert "autoActivateMic" not in voice_js + interview_js + chat_js + index_html
    assert "window.open" not in interview_js + chat_js + index_html
    assert "openInterviewPopup" not in interview_js + chat_js + index_html
    # Chat and Interview each mount their own VoiceInput with separate mic buttons.
    assert "new global.LilaVoice.VoiceInput" in chat_js
    assert "new global.LilaVoice.VoiceInput" in interview_js
    assert 'id="micBtn"' in index_html
    assert 'id="ivMicBtn"' in index_html
    assert "Thinking..." in chat_js


# ---------------------------------------------------------------------------
# Fix 3 & 7: on-demand analytics + Analyze API sections/empty states
# ---------------------------------------------------------------------------

def test_analyze_endpoint_empty_state_and_real_data(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]

    empty = client.get("/api/analyze", headers=HEADERS)
    assert empty.status_code == 200
    empty_data = empty.json()
    assert empty_data["reference_date"] == REF
    assert empty_data["interview"]["has_data"] is False
    assert empty_data["task"]["has_data"] is False
    assert "no interview" in empty_data["interview"]["gap_note"].lower()
    assert "no task" in empty_data["task"]["gap_note"].lower()

    tasks = db.save_tasks(
        [
            {"title": "SQL practice", "priority_rank": 1, "estimated_mins": 60, "task_date": REF},
            {"title": "Docker drill", "priority_rank": 2, "estimated_mins": 30, "task_date": REF},
            {"title": "Overdue report", "priority_rank": 1, "estimated_mins": 20, "task_date": "2026-12-16"},
        ],
        reference_date=REF,
    )
    db.complete_task(tasks[0]["id"], completed_at="2026-12-18T10:00:00+00:00")

    db.save_interview_turn(
        session_id="sess-a", cv_filename="cv.txt", jd_summary="Backend", level=2,
        question="Explain indexes", user_answer="B-trees", score=5,
        feedback="Answer was vague on communication and structure.", cv_suggestions="Add latency numbers.",
    )
    db.save_interview_turn(
        session_id="sess-a", cv_filename="cv.txt", jd_summary="Backend", level=2,
        question="Explain sharding", user_answer="Hash partitions", score=9,
        feedback="Clear and structured.", cv_suggestions="Mention rebalancing.",
    )

    data = client.get("/api/analyze", headers=HEADERS).json()
    iv = data["interview"]
    assert iv["has_data"] is True
    assert iv["total_turns"] == 2
    assert iv["sessions_count"] == 1
    assert iv["average_score"] == 7.0
    assert iv["best_score"] == 9.0
    assert iv["latest_score"] == 9.0
    assert iv["average_score_pct"] == 70.0
    assert len(iv["trend"]) == 1
    assert iv["trend"][0]["turns"] == 2
    assert iv["trend"][0]["average_score"] == 7.0
    assert iv["section_scores"][0]["level"] == 2
    assert iv["section_scores"][0]["average_score"] == 7.0
    assert len(iv["gaps"]) == 1
    assert iv["gaps"][0]["type"] == "communication"
    assert "latency" in iv["gaps"][0]["recommendation"].lower()

    task = data["task"]
    assert task["has_data"] is True
    assert task["total_tasks"] == 3
    assert task["completed_tasks"] == 1
    assert task["pending_tasks"] == 2
    assert task["today_pending"] == 1
    assert task["overdue_count"] == 1
    assert task["completion_rate_pct"] == 33.3
    assert len(task["daily_completion"]) == 14
    assert len(task["weekly_consistency"]) == 8
    today_row = next(r for r in task["daily_completion"] if r["date"] == REF)
    assert today_row["completed"] == 1 and today_row["total"] == 2
    assert task["overdue_tasks"][0]["title"] == "Overdue report"
    assert task["overdue_tasks"][0]["days_overdue"] == 2
    assert task["productivity_gaps"]

    # Split endpoints and legacy 7-day feed exist.
    assert client.get("/api/analyze/interview").json()["interview"]["has_data"] is True
    assert client.get("/api/analyze/tasks", headers=HEADERS).json()["task"]["has_data"] is True
    legacy = client.get("/api/analytics", headers=HEADERS)
    assert legacy.status_code == 200
    assert len(legacy.json()["interviews"]) == 2


def test_performance_report_only_on_explicit_request(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    agents = isolated_env["agents"]

    tasks = db.save_tasks(
        [{"title": "Finish project", "priority_rank": 1, "estimated_mins": 45, "task_date": REF}],
        reference_date=REF,
    )
    db.complete_task(tasks[0]["id"])
    db.save_interview_turn(
        session_id="s", cv_filename="cv.txt", jd_summary="SWE", level=1,
        question="Q1", user_answer="A1", score=8, feedback="Good.", cv_suggestions="More metrics.",
    )

    for phrase in ("show results", "how did I do?", "give me my performance"):
        with _tts_patch(), patch("app.api.chat.route_user_utterance") as mock_route:
            res = client.post("/api/chat", json={"message": phrase, "client_date": REF}, headers=HEADERS)
            assert res.status_code == 200
            data = res.json()
            assert data["intent"] == "weekly_report"
            assert "performance" in data
            assert data["performance"]["task"]["has_data"] is True
            assert data["performance"]["interview"]["has_data"] is True
            assert "100.0%" in data["reply_markdown"]
            assert "8.0/10" in data["reply_markdown"]
            mock_route.assert_not_called()

    # Regular chat turn: no automatic performance block, and LLM weekly_report
    # classification is ignored instead of generating a report automatically.
    fake_chat = agents.GeneralChatOutput(voice_summary="Hello sir.", reply_markdown="Hello, sir. How can I help?")
    with _tts_patch(), \
         patch("app.api.chat.route_user_utterance", return_value=agents.IntentClassification(intent="weekly_report")), \
         patch("app.api.chat.run_general_chat_agent", return_value=fake_chat), \
         patch("app.api.chat.run_weekly_goal_agent") as mock_goal, \
         patch("app.api.chat.run_daily_planner_agent") as mock_plan:
        res = client.post("/api/chat", json={"message": "Hello Lila", "client_date": REF}, headers=HEADERS)
    body = res.json()
    assert res.status_code == 200
    assert body["intent"] == "general_chat"
    assert body["reply_markdown"] == "Hello, sir. How can I help?"
    assert "performance" not in body
    mock_goal.assert_not_called()
    mock_plan.assert_not_called()


def test_analyze_view_static_contract():
    root = Path(__file__).resolve().parent.parent
    index_html = (root / "static" / "index.html").read_text(encoding="utf-8")
    analyze_js = (root / "static" / "js" / "views" / "analyze.js").read_text(encoding="utf-8")
    api_js = (root / "static" / "js" / "api.js").read_text(encoding="utf-8")
    charts_js = (root / "static" / "js" / "charts.js").read_text(encoding="utf-8")

    assert "Interview Analysis" in index_html
    assert "Task Analysis" in index_html
    assert 'id="interviewAnalysisBody"' in index_html
    assert 'id="taskAnalysisBody"' in index_html
    assert "getAnalyze" in analyze_js
    assert "No interview data yet" in analyze_js
    assert "No task data yet" in analyze_js
    assert "drawLineChart" in charts_js and "drawBarChart" in charts_js
    assert "X-Client-Date" in api_js
    assert "todayISO" in api_js
    # Analyze fetch is only triggered from the Analyze view, not app startup.
    app_js = (root / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "getAnalyze" not in app_js
    assert "LilaAnalyzeView.onShow" in app_js


# ---------------------------------------------------------------------------
# Fix 4: strict interview routing + in-tab view
# ---------------------------------------------------------------------------

def test_interview_navigation_is_strictly_explicit(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    agents = isolated_env["agents"]

    explicit_phrases = ["go to interview section", "open interview", "start interview section", "interview tab"]
    for phrase in explicit_phrases:
        with _tts_patch():
            res = client.post("/api/chat", json={"message": phrase, "client_date": REF}, headers=HEADERS)
        assert res.status_code == 200
        body = res.json()
        assert body["intent"] == "open_interview", phrase
        assert body["navigate_to"] == "interview", phrase
        assert body["open_interview_popup"] is False

    db.save_tasks([{"title": "Prepare interview examples", "priority_rank": 1, "task_date": REF}], reference_date=REF)
    fake_chat = agents.GeneralChatOutput(voice_summary="Sure sir.", reply_markdown="Let us prepare, sir.")
    # Even if the LLM guesses open_interview, non-explicit messages must stay in chat.
    for phrase in ("I have an interview tomorrow", "start mock interview", "help me prepare for my interview"):
        with _tts_patch(), \
             patch("app.api.chat.route_user_utterance", return_value=agents.IntentClassification(intent="open_interview")), \
             patch("app.api.chat.run_general_chat_agent", return_value=fake_chat) as mock_chat, \
             patch("app.api.chat.run_daily_planner_agent") as mock_plan, \
             patch("app.api.chat.run_weekly_goal_agent") as mock_goal:
            res = client.post("/api/chat", json={"message": phrase, "client_date": REF}, headers=HEADERS)
        body = res.json()
        assert res.status_code == 200
        assert body["navigate_to"] is None, phrase
        assert body["open_interview_popup"] is False, phrase
        assert body["intent"] == "general_chat", phrase
        mock_chat.assert_called_once()
        mock_plan.assert_not_called()
        mock_goal.assert_not_called()
        assert len(db.get_today_tasks(REF)) == 1


def test_in_tab_interview_markup_and_no_popup_files():
    root = Path(__file__).resolve().parent.parent
    index_html = (root / "static" / "index.html").read_text(encoding="utf-8")
    assert not (root / "static" / "interview.html").exists()
    assert 'id="view-interview"' in index_html
    assert 'id="interact"' not in index_html
    assert "Back to Chat" in index_html
    assert 'data-nav="interview"' in index_html
    assert 'id="ivReactorStage"' in index_html
    assert 'id="ivQuestionBox"' in index_html
    assert "speaking" in (root / "static" / "js" / "views" / "interview.js").read_text(encoding="utf-8")
    for js in (root / "static" / "js").rglob("*.js"):
        content = js.read_text(encoding="utf-8")
        assert "window.open" not in content
        assert "autoActivateMic" not in content


# ---------------------------------------------------------------------------
# Fix 5: task plan scoping + SQLite range filtering
# ---------------------------------------------------------------------------

def test_task_plan_requires_scope_then_filters_exact_ranges(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]

    db.save_tasks(
        [
            {"title": "Prev month task", "priority_rank": 1, "task_date": "2026-11-30"},
            {"title": "Month early task", "priority_rank": 1, "task_date": "2026-12-01"},
            {"title": "Today task", "priority_rank": 1, "task_date": "2026-12-18"},
            {"title": "Tomorrow task", "priority_rank": 1, "task_date": "2026-12-19"},
            {"title": "Sunday task", "priority_rank": 1, "task_date": "2026-12-20"},
            {"title": "Next Monday task", "priority_rank": 1, "task_date": "2026-12-21"},
            {"title": "Next year task", "priority_rank": 1, "task_date": "2027-01-05"},
        ],
        reference_date=REF,
    )

    # No timeframe -> exact fixed scope question, persisted per session.
    with _tts_patch(), patch("app.api.chat.route_user_utterance") as mock_route:
        prompt = client.post(
            "/api/chat",
            json={"message": "show my task plan", "session_id": "scope-session", "client_date": REF},
            headers=HEADERS,
        ).json()
        mock_route.assert_not_called()
    assert prompt["intent"] == "task_plan_scope"
    assert prompt["reply_markdown"] == "Do you want to view Today, This Week, This Month, or a specific day?"
    assert prompt["task_plan"]["awaiting_scope"] is True

    with _tts_patch():
        today = client.post(
            "/api/chat",
            json={"message": "Today", "session_id": "scope-session", "client_date": REF},
            headers=HEADERS,
        ).json()
    assert today["intent"] == "task_plan"
    assert today["task_plan"]["range"] == "today"
    assert [t["title"] for t in today["task_plan"]["tasks"]] == ["Today task"]
    assert [t["title"] for t in today["tasks"]] == ["Today task"]

    # Session isolation: another session's question is unaffected by pending scope.
    with _tts_patch():
        other = client.post(
            "/api/chat",
            json={"message": "show tasks for today", "session_id": "other-session", "client_date": REF},
            headers=HEADERS,
        ).json()
    assert other["intent"] == "task_plan"
    assert [t["title"] for t in other["task_plan"]["tasks"]] == ["Today task"]

    with _tts_patch():
        week = client.post(
            "/api/chat",
            json={"message": "show tasks for this week", "session_id": "scope-session", "client_date": REF},
            headers=HEADERS,
        ).json()
    assert week["task_plan"]["range"] == "week"
    assert week["task_plan"]["start"] == "2026-12-14"
    assert week["task_plan"]["end"] == "2026-12-20"
    assert {t["title"] for t in week["task_plan"]["tasks"]} == {
        "Today task", "Tomorrow task", "Sunday task",
    }

    with _tts_patch():
        month = client.post(
            "/api/chat",
            json={"message": "show tasks for this month", "session_id": "scope-session", "client_date": REF},
            headers=HEADERS,
        ).json()
    assert month["task_plan"]["range"] == "month"
    assert month["task_plan"]["start"] == "2026-12-01"
    assert month["task_plan"]["end"] == "2026-12-31"
    assert {t["title"] for t in month["task_plan"]["tasks"]} == {
        "Month early task", "Today task", "Tomorrow task", "Sunday task", "Next Monday task",
    }

    for phrase, expected in (
        ("show tasks for Dec 20", "Sunday task"),
        ("show tasks for 2026-12-21", "Next Monday task"),
    ):
        with _tts_patch():
            res = client.post(
                "/api/chat",
                json={"message": phrase, "session_id": "scope-session", "client_date": REF},
                headers=HEADERS,
            ).json()
        assert res["task_plan"]["range"] == "day"
        assert [t["title"] for t in res["task_plan"]["tasks"]] == [expected]

    with _tts_patch():
        empty = client.post(
            "/api/chat",
            json={"message": "show tasks for 2026-12-25", "session_id": "scope-session", "client_date": REF},
            headers=HEADERS,
        ).json()
    assert empty["task_plan"]["tasks"] == []
    assert "No tasks scheduled for" in empty["reply_markdown"]
    assert "2026-12-25" in empty["reply_markdown"]

    # Test /api/tasks scope/date query endpoints.
    week_q = client.get("/api/tasks?scope=this week", headers=HEADERS).json()
    assert week_q["range"] == "week"
    assert {t["title"] for t in week_q["tasks"]} == {"Today task", "Tomorrow task", "Sunday task"}
    day_q = client.get("/api/tasks?date=2026-12-20", headers=HEADERS).json()
    assert [t["title"] for t in day_q["tasks"]] == ["Sunday task"]


# ---------------------------------------------------------------------------
# Fix 6: local date synchronisation
# ---------------------------------------------------------------------------

def test_local_date_parser_examples():
    assert dates.parse_single_date("today", REF) == date(2026, 12, 18)
    assert dates.parse_single_date("tomorrow", REF) == date(2026, 12, 19)
    assert dates.parse_single_date("Dec 20", REF) == date(2026, 12, 20)
    assert dates.parse_single_date("2026-12-20", REF) == date(2026, 12, 20)
    assert dates.parse_single_date("next Monday", REF) == date(2026, 12, 21)
    assert dates.week_bounds(REF) == (date(2026, 12, 14), date(2026, 12, 20))
    assert dates.month_bounds(REF) == (date(2026, 12, 1), date(2026, 12, 31))
    assert dates.resolve_task_date(None, "Submit SQL lab tomorrow", REF) == "2026-12-19"
    assert dates.resolve_task_date("Dec 20", "", REF) == "2026-12-20"
    assert dates.resolve_task_date("2026-12-20", "do it tomorrow", REF) == "2026-12-20"

    from datetime import datetime, timezone

    aware_ts = datetime(2026, 12, 18, 23, 30, tzinfo=timezone.utc)
    assert dates.local_date_from_timestamp(aware_ts.isoformat()) == aware_ts.astimezone(dates.LOCAL_TZ).date()
    aware_ts2 = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)
    assert dates.local_date_from_timestamp(aware_ts2.isoformat()) == aware_ts2.astimezone(dates.LOCAL_TZ).date()
    assert dates.local_date_from_timestamp("2026-12-18T10:00:00") == date(2026, 12, 18)


def test_client_date_header_keeps_frontend_db_and_analyze_aligned(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]
    planner = isolated_env["task_planner"]

    db.save_tasks(
        [
            {"title": "Dec 20 task", "priority_rank": 1, "task_date": "2026-12-20"},
            {"title": "Dec 18 task", "priority_rank": 1, "task_date": "2026-12-18"},
        ],
        reference_date=REF,
    )
    state = client.get("/api/state", headers={"X-Client-Date": "2026-12-20"}).json()
    assert state["today"] == "2026-12-20"
    assert [t["title"] for t in state["tasks"]] == ["Dec 20 task"]

    # Body client_date takes precedence over header in reference_date_from_request.
    with _tts_patch():
        state_explicit = client.post(
            "/api/chat",
            json={"message": "show tasks for today", "client_date": "2026-12-18"},
            headers={"X-Client-Date": "2026-12-20"},
        ).json()
    assert state_explicit["task_plan"]["start"] == "2026-12-18"
    assert [t["title"] for t in state_explicit["task_plan"]["tasks"]] == ["Dec 18 task"]

    analyze = client.get("/api/analyze", headers={"X-Client-Date": "2026-12-20"}).json()
    assert analyze["reference_date"] == "2026-12-20"
    today_row = next(r for r in analyze["task"]["daily_completion"] if r["date"] == "2026-12-20")
    assert today_row["pending"] == 1

    # Planner assigns different dates within one message deterministically.
    from app.schemas.llm import TaskItem

    items = [
        TaskItem(title="Practice SQL joins", priority_rank=1),
        TaskItem(title="Study system design", priority_rank=2),
    ]
    planner.assign_task_dates(items, "Practice SQL joins today and study system design tomorrow", REF)
    assert [t.task_date for t in items] == ["2026-12-18", "2026-12-19"]

    # Single relative date applies to every extracted task when only one is mentioned.
    items2 = [TaskItem(title="Task A", priority_rank=1), TaskItem(title="Task B", priority_rank=2)]
    planner.assign_task_dates(items2, "Add Task A and Task B tomorrow", REF)
    assert [t.task_date for t in items2] == ["2026-12-19", "2026-12-19"]


# ---------------------------------------------------------------------------
# Pydantic v2 safe defaults & LLM planner wiring
# ---------------------------------------------------------------------------

def test_pydantic_safe_defaults():
    from app.schemas.llm import (
        DailyPlanOutput,
        GeneralChatOutput,
        IntentClassification,
        InterviewStepOutput,
        TaskItem,
        WeeklyGoalExtraction,
        WeeklyReportOutput,
    )

    assert IntentClassification.model_validate({}).intent == "general_chat"
    assert DailyPlanOutput.model_validate({}).prioritized_tasks == []
    task = TaskItem.model_validate({"title": "Only title"})
    assert task.priority_rank == 5
    assert task.estimated_mins == 45
    assert task.task_date == ""
    assert task.rationale == ""
    assert WeeklyGoalExtraction.model_validate({}).goals == []
    assert WeeklyReportOutput.model_validate({}).completion_pct == 0.0
    assert GeneralChatOutput.model_validate({}).reply_markdown == ""
    assert InterviewStepOutput.model_validate({}).next_question == ""


def test_daily_planner_assigns_local_dates_and_saves(isolated_env):
    planner = isolated_env["task_planner"]
    db = isolated_env["database"]
    agents = isolated_env["agents"]

    def fake_generate(system, prompt, schema, model):
        assert schema is agents.DailyPlanOutput
        assert "Reference Local Date (YYYY-MM-DD): 2026-12-18" in prompt
        return agents.DailyPlanOutput(
            prioritized_tasks=[
                agents.TaskItem(title="Practice SQL joins", priority_rank=1, estimated_mins=60, rationale="Core"),
                agents.TaskItem(title="Study system design", priority_rank=2, estimated_mins=45, rationale="Arch"),
            ],
            voice_summary="Added 2 tasks, sir.",
            reply_markdown="Added 2 tasks.",
        )

    res = planner.run_daily_planner(
        "Practice SQL joins today and study system design tomorrow",
        reference_date=REF,
        generate_fn=fake_generate,
    )
    assert [t.task_date for t in res.prioritized_tasks] == ["2026-12-18", "2026-12-19"]
    assert [t["title"] for t in db.get_tasks_for_date("2026-12-18")] == ["Practice SQL joins"]
    assert [t["title"] for t in db.get_tasks_for_date("2026-12-19")] == ["Study system design"]


# ---------------------------------------------------------------------------
# Safe migrations on a legacy production-shaped SQLite DB
# ---------------------------------------------------------------------------

def test_migrations_archive_legacy_completed_rows_safely(isolated_env):
    cfg = isolated_env["config"]
    db = isolated_env["database"]

    db_path = cfg.DB_PATH
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE weekly_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start TEXT NOT NULL,
            goal_text TEXT NOT NULL,
            target_hours REAL DEFAULT 5.0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE daily_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_date TEXT NOT NULL,
            title TEXT NOT NULL,
            priority_rank INTEGER NOT NULL,
            estimated_mins INTEGER DEFAULT 45,
            rationale TEXT DEFAULT '',
            status TEXT CHECK(status IN ('pending', 'completed')) DEFAULT 'pending',
            created_at TEXT NOT NULL
        );
        CREATE TABLE interview_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            cv_filename TEXT NOT NULL,
            jd_summary TEXT NOT NULL,
            level INTEGER NOT NULL,
            question TEXT NOT NULL,
            user_answer TEXT NOT NULL,
            score INTEGER NOT NULL,
            feedback TEXT NOT NULL,
            cv_suggestions TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO weekly_goals (week_start, goal_text, target_hours, created_at) VALUES (?, ?, ?, ?)",
        ("2026-12-14", "Legacy goal", 6.0, "2026-12-14T09:00:00+00:00"),
    )
    conn.execute(
        "INSERT INTO daily_tasks (task_date, title, priority_rank, estimated_mins, rationale, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (REF, "Legacy pending task", 1, 50, "Keep me", "pending", "2026-12-18T08:00:00+00:00"),
    )
    completed_id = conn.execute(
        "INSERT INTO daily_tasks (task_date, title, priority_rank, estimated_mins, rationale, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("2026-12-17", "Legacy completed task", 2, 35, "Finished", "completed", "2026-12-17T08:00:00+00:00"),
    ).lastrowid
    conn.execute(
        """INSERT INTO interview_logs
           (session_id, cv_filename, jd_summary, level, question, user_answer, score, feedback, cv_suggestions, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("old", "cv.txt", "SWE", 1, "Q", "A", 7, "Fine", "Sug", "2026-12-17T10:00:00+00:00"),
    )
    conn.commit()
    conn.close()

    db.init_db()
    # Idempotent re-run must not duplicate or lose data.
    db.init_db()

    active = db.get_today_tasks(REF)
    assert [t["title"] for t in active] == ["Legacy pending task"]
    archived = db.get_completed_tasks()
    assert len(archived) == 1
    assert archived[0]["original_task_id"] == completed_id
    assert archived[0]["title"] == "Legacy completed task"
    assert archived[0]["task_date"] == "2026-12-17"
    assert archived[0]["priority_rank"] == 2
    assert archived[0]["estimated_mins"] == 35
    assert archived[0]["rationale"] == "Finished"
    assert archived[0]["created_at"] == "2026-12-17T08:00:00+00:00"
    assert archived[0]["completed_at"]
    assert len(db.get_interview_logs()) == 1
    assert "Legacy goal" in [g["goal_text"] for g in db.get_active_weekly_goals("2026-12-18")]

    # Additive columns/tables exist; restored undo still works for legacy archive.
    raw = sqlite3.connect(str(db_path))
    try:
        cols = {row[1] for row in raw.execute("PRAGMA table_info(daily_tasks)").fetchall()}
        assert {"completed_at", "updated_at"} <= cols
        tables = {row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"completed_tasks", "session_state"} <= tables
        assert raw.execute("SELECT COUNT(*) FROM daily_tasks WHERE status='completed'").fetchone()[0] == 0
    finally:
        raw.close()

    restored = db.undo_last_completed()
    assert restored is not None
    assert restored["title"] == "Legacy completed task"
    assert [t["title"] for t in db.get_today_tasks("2026-12-17")] == ["Legacy completed task"]


# ---------------------------------------------------------------------------
# Architecture smoke: no raw SQL in API routes
# ---------------------------------------------------------------------------

def test_api_routes_do_not_contain_raw_sql():
    api_dir = Path(__file__).resolve().parent.parent / "app" / "api"
    for py in api_dir.glob("*.py"):
        source = py.read_text(encoding="utf-8")
        upper = source.upper()
        for keyword in ("SELECT ", "INSERT INTO", "UPDATE ", "DELETE FROM"):
            assert keyword not in upper, f"{py.name} contains raw SQL ({keyword})"
