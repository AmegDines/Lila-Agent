"""Regression tests for active-task sync/dedupe and silent-audio STT gating."""

from __future__ import annotations

import io
import math
import sqlite3
import struct
import wave
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

REF = "2026-12-18"
HEADERS = {"X-Client-Date": REF}


def _tts_patch():
    return patch(
        "app.api.chat.synthesize_speech_b64",
        new=AsyncMock(return_value=("", "")),
    )


def _make_wav(duration_s=0.4, freq=440.0, amplitude=0.2, sample_rate=16000):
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


def test_get_tasks_immediately_excludes_completed_and_deleted_and_undo_restores(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]

    saved = db.save_tasks(
        [
            {"title": "Finish SQL lab", "priority_rank": 1, "estimated_mins": 60, "rationale": "Core", "task_date": REF},
            {"title": "Review Docker networking", "priority_rank": 2, "estimated_mins": 30, "rationale": "Infra", "task_date": REF},
            {"title": "Read FastAPI docs", "priority_rank": 3, "estimated_mins": 25, "rationale": "API", "task_date": REF},
        ],
        reference_date=REF,
    )
    complete_id = saved[0]["id"]
    delete_id = saved[1]["id"]
    keep_id = saved[2]["id"]

    initial = client.get("/api/tasks", headers=HEADERS)
    assert initial.status_code == 200
    assert "no-store" in initial.headers["cache-control"]
    assert len(initial.json()["tasks"]) == 3

    # Completing a task removes it from active rows immediately.
    toggled = client.post(
        "/api/tasks/toggle",
        json={"task_id": complete_id, "completed": True},
        headers=HEADERS,
    )
    assert toggled.status_code == 200
    assert toggled.json()["completed_task"]["title"] == "Finish SQL lab"
    active_ids = [t["id"] for t in client.get("/api/tasks", headers=HEADERS).json()["tasks"]]
    assert active_ids == [delete_id, keep_id]

    # Deleting another task commits immediately and removes it from active rows.
    deleted = client.delete(f"/api/tasks/{delete_id}", headers=HEADERS)
    assert deleted.status_code == 200
    assert [t["id"] for t in deleted.json()["tasks"]] == [keep_id]
    active_ids = [t["id"] for t in client.get("/api/tasks", headers=HEADERS).json()["tasks"]]
    assert active_ids == [keep_id]
    assert active_ids == [t["id"] for t in client.get("/api/state", headers=HEADERS).json()["tasks"]]

    # Undo restores the completed task losslessly; the deleted task stays gone.
    undone = client.post("/api/tasks/undo", headers=HEADERS)
    assert undone.status_code == 200
    restored = undone.json()["restored_task"]
    assert restored["id"] == complete_id
    assert restored["title"] == "Finish SQL lab"
    assert restored["task_date"] == REF
    assert restored["priority_rank"] == 1
    assert restored["estimated_mins"] == 60
    assert restored["rationale"] == "Core"
    assert restored["created_at"] == saved[0]["created_at"]
    active_ids = {t["id"] for t in client.get("/api/tasks", headers=HEADERS).json()["tasks"]}
    assert active_ids == {complete_id, keep_id}
    assert delete_id not in active_ids

    # The same contract applies when completion/undo comes from /api/chat.
    with _tts_patch():
        chat_complete = client.post(
            "/api/chat",
            json={"message": "complete Read FastAPI docs", "client_date": REF},
            headers=HEADERS,
        )
    assert chat_complete.status_code == 200
    assert chat_complete.json()["completed_task"]["id"] == keep_id
    active_ids = {t["id"] for t in client.get("/api/tasks", headers=HEADERS).json()["tasks"]}
    assert active_ids == {complete_id}

    with _tts_patch():
        chat_undo = client.post(
            "/api/chat",
            json={"message": "undo", "client_date": REF},
            headers=HEADERS,
        )
    assert chat_undo.status_code == 200
    assert chat_undo.json()["restored_task"]["id"] == keep_id
    active_ids = {t["id"] for t in client.get("/api/tasks", headers=HEADERS).json()["tasks"]}
    assert active_ids == {complete_id, keep_id}


def test_duplicate_active_tasks_are_upserted_not_duplicated(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]

    first = client.post(
        "/api/tasks",
        json={
            "title": "Practice SQL!",
            "task_date": REF,
            "priority_rank": 1,
            "estimated_mins": 45,
            "rationale": "First entry",
        },
        headers=HEADERS,
    )
    assert first.status_code == 200
    first_task = first.json()["task"]

    # Same normalized title + same local date must reuse the existing row.
    second = client.post(
        "/api/tasks",
        json={
            "title": "  practice   sql  ",
            "task_date": REF,
            "priority_rank": 2,
            "estimated_mins": 30,
            "rationale": "Second entry",
        },
        headers=HEADERS,
    )
    assert second.status_code == 200
    second_task = second.json()["task"]
    assert second_task["id"] == first_task["id"]
    assert len(second.json()["tasks"]) == 1
    tasks = client.get("/api/tasks", headers=HEADERS).json()["tasks"]
    assert [t["id"] for t in tasks] == [first_task["id"]]

    # A duplicate batch from the planner/repository also collapses to one row.
    batch = db.save_tasks(
        [
            {"title": "Practice SQL", "priority_rank": 1, "estimated_mins": 45, "task_date": REF},
            {"title": "PRACTICE SQL!", "priority_rank": 2, "estimated_mins": 30, "task_date": REF},
        ],
        reference_date=REF,
    )
    assert [t["id"] for t in batch] == [first_task["id"]]
    assert len(db.get_today_tasks(REF)) == 1

    raw = sqlite3.connect(str(isolated_env["config"].DB_PATH))
    try:
        count = raw.execute(
            "SELECT COUNT(*) FROM daily_tasks WHERE task_date = ? AND status = 'pending'",
            (REF,),
        ).fetchone()[0]
    finally:
        raw.close()
    assert count == 1

    # Pre-existing legacy duplicate rows are hidden by clean active reads
    # while the underlying production data remains untouched.
    raw = sqlite3.connect(str(isolated_env["config"].DB_PATH))
    try:
        for priority in (3, 4):
            raw.execute(
                """INSERT INTO daily_tasks
                   (task_date, title, priority_rank, estimated_mins, rationale,
                    status, created_at, completed_at, updated_at)
                   VALUES (?, ?, ?, ?, '', 'pending', ?, NULL, ?)""",
                (
                    REF,
                    "Practice SQL!",
                    priority,
                    20,
                    f"{REF}T09:00:00+00:00",
                    f"{REF}T09:00:00+00:00",
                ),
            )
        raw.commit()
        raw_count = raw.execute(
            "SELECT COUNT(*) FROM daily_tasks WHERE task_date = ? AND status = 'pending'",
            (REF,),
        ).fetchone()[0]
    finally:
        raw.close()
    assert raw_count == 3
    deduped = client.get("/api/tasks", headers=HEADERS).json()["tasks"]
    assert [t["id"] for t in deduped] == [first_task["id"]]

    # Same title on a different date is a genuinely different active task.
    other_date = client.post(
        "/api/tasks",
        json={"title": "Practice SQL!", "task_date": "2026-12-19", "priority_rank": 1},
        headers=HEADERS,
    )
    assert other_date.status_code == 200
    assert other_date.json()["task"]["id"] != first_task["id"]
    assert len(client.get("/api/tasks", headers=HEADERS).json()["tasks"]) == 1
    next_day = client.get("/api/tasks?date=2026-12-19", headers=HEADERS).json()["tasks"]
    assert [t["title"] for t in next_day] == ["Practice SQL!"]


def test_transcribe_endpoint_returns_no_speech_for_empty_silent_and_hallucinated_audio(isolated_env):
    client = isolated_env["client"]
    ve = isolated_env["voice_engine"]
    mock_client = MagicMock()
    llm = MagicMock()

    with patch.object(ve, "groq_client", mock_client), \
         patch("app.api.chat.run_general_chat_agent", llm), \
         patch("app.api.chat.run_daily_planner_agent", llm), \
         patch("app.api.chat.run_weekly_goal_agent", llm):
        # Empty, too-short, silent WAV, and non-audio garbage never reach STT/LLM.
        rejected = [
            ("empty.webm", b"", "application/octet-stream"),
            ("short.webm", b"fake-audio", "application/octet-stream"),
            ("silent.wav", _silent_wav(), "audio/wav"),
            ("garbage.webm", b"not-an-audio-container" * 100, "application/octet-stream"),
        ]
        for filename, payload, mime in rejected:
            res = client.post(
                "/api/transcribe",
                files={"audio": (filename, payload, mime)},
            )
            assert res.status_code == 200, filename
            body = res.json()
            assert body["no_speech"] is True, filename
            assert body["transcript"] == "", filename

        mock_client.audio.transcriptions.create.assert_not_called()
        llm.assert_not_called()

        # A real tone reaches Whisper, but a common silence hallucination is
        # filtered and still returned as a clean no_speech result.
        mock_client.audio.transcriptions.create.return_value = "Thank you."
        hallucinated = client.post(
            "/api/transcribe",
            files={"audio": ("tone.wav", _make_wav(), "audio/wav")},
        )
        assert hallucinated.status_code == 200
        assert hallucinated.json()["no_speech"] is True
        assert hallucinated.json()["transcript"] == ""
        assert mock_client.audio.transcriptions.create.call_count == 1
        llm.assert_not_called()

        # Normal speech is returned with no_speech=False and still never touches the LLM.
        mock_client.audio.transcriptions.create.return_value = "  hello world  "
        ok = client.post(
            "/api/transcribe",
            files={"audio": ("tone.wav", _make_wav(), "audio/wav")},
        )
        assert ok.status_code == 200
        assert ok.json() == {"transcript": "hello world", "no_speech": False}
        assert mock_client.audio.transcriptions.create.call_count == 2
        llm.assert_not_called()


def test_frontend_task_sync_dedupe_and_voice_vad_static_contract():
    root = Path(__file__).resolve().parent.parent
    api_js = (root / "static" / "js" / "api.js").read_text(encoding="utf-8")
    tasks_js = (root / "static" / "js" / "views" / "tasks.js").read_text(encoding="utf-8")
    chat_js = (root / "static" / "js" / "views" / "chat.js").read_text(encoding="utf-8")
    interview_js = (root / "static" / "js" / "views" / "interview.js").read_text(encoding="utf-8")
    voice_js = (root / "static" / "js" / "voice.js").read_text(encoding="utf-8")

    # Task reads bypass cache, clear old DOM, and dedupe by id before painting.
    assert '"/api/tasks"' in api_js
    assert 'cache: "no-store"' in api_js
    assert "getTasks" in api_js
    assert 'list.innerHTML = ""' in tasks_js
    assert "dedupeTasksById" in tasks_js
    assert "seen.has(key)" in tasks_js
    assert "pendingActions" in tasks_js

    # Chat always re-fetches tasks after a response and guards in-flight sends/mic.
    assert "await global.LilaTasks.refreshState()" in chat_js or "global.LilaTasks.refreshState()" in chat_js
    assert "if (isSending) return" in chat_js
    assert "micBtn.disabled = true" in chat_js
    assert "voiceInput.cancel()" in chat_js
    assert "if (busy) return" in interview_js
    assert "ivMicBtn" in interview_js

    # Voice capture uses an RMS/energy gate and silently discards silent takes.
    assert "createAnalyser" in voice_js
    assert "getByteTimeDomainData" in voice_js
    assert "VAD_RMS_THRESHOLD" in voice_js
    assert "VAD_INTERVAL_MS = 100" in voice_js
    assert "NO_SPEECH_MS = 4000" in voice_js
    assert "_discardCapture" in voice_js
    assert "no_speech" in voice_js
    assert "transcribeAudio" in voice_js
