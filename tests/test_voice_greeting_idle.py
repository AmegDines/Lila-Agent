"""Regression checks for English-only Whisper STT, startup greeting, and idle check-ins."""

from __future__ import annotations

import io
import logging
import math
import struct
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

REF = "2026-12-18"
HEADERS = {"X-Client-Date": REF}
EXPECTED_PROMPT = (
    "Add today task, complete, undo, retrieve task plan, "
    "interview section, analyze, SQL, Python, FastAPI, Docker, CV."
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


def test_transcribe_audio_uses_english_whisper_v3_with_zero_temperature(isolated_env, caplog):
    ve = isolated_env["voice_engine"]
    mock_client = MagicMock()
    mock_client.audio.transcriptions.create.return_value = "Add a task to practice SQL."

    with caplog.at_level(logging.INFO, logger=ve.logger.name):
        with patch.object(ve, "groq_client", mock_client):
            text = ve.transcribe_audio(_make_wav(), "tone.wav")

    assert text == "Add a task to practice SQL."
    mock_client.audio.transcriptions.create.assert_called_once()
    kwargs = mock_client.audio.transcriptions.create.call_args.kwargs
    assert kwargs["model"] == "whisper-large-v3"
    assert kwargs["language"] == "en"
    assert kwargs["temperature"] == 0
    assert kwargs["response_format"] == "text"
    assert kwargs["prompt"] == EXPECTED_PROMPT
    mock_client.audio.translations.create.assert_not_called()
    assert "STT raw transcript: 'Add a task to practice SQL.'" in caplog.text


def test_transcribe_silent_and_empty_audio_never_calls_whisper_or_llm(isolated_env):
    client = isolated_env["client"]
    ve = isolated_env["voice_engine"]
    mock_client = MagicMock()
    llm = MagicMock()

    with patch.object(ve, "groq_client", mock_client), \
         patch("app.api.chat.run_general_chat_agent", llm), \
         patch("app.api.chat.run_daily_planner_agent", llm), \
         patch("app.api.chat.run_weekly_goal_agent", llm):
        for filename, payload, mime in (
            ("empty.webm", b"", "application/octet-stream"),
            ("short.webm", b"fake", "application/octet-stream"),
            ("silent.wav", _silent_wav(), "audio/wav"),
        ):
            res = client.post(
                "/api/transcribe",
                files={"audio": (filename, payload, mime)},
            )
            assert res.status_code == 200, filename
            body = res.json()
            assert body["no_speech"] is True, filename
            assert body["transcript"] == "", filename
            assert body["ignored"] is True, filename

        mock_client.audio.transcriptions.create.assert_not_called()
        mock_client.audio.translations.create.assert_not_called()
        llm.assert_not_called()


def test_greeting_helper_is_time_aware_english():
    from app.services.greeting import build_startup_greeting

    morning = build_startup_greeting(active_task_count=0, hour=9)
    assert morning["time_of_day"] == "morning"
    assert morning["greeting"] == "Good morning! I'm ready. What would you like to work on today?"

    afternoon = build_startup_greeting(active_task_count=0, hour=14)
    assert afternoon["time_of_day"] == "afternoon"
    assert afternoon["greeting"].startswith("Good afternoon! I'm ready.")

    evening = build_startup_greeting(active_task_count=0, hour=20)
    assert evening["time_of_day"] == "evening"
    assert evening["greeting"].startswith("Good evening! I'm ready.")

    with_tasks = build_startup_greeting(active_task_count=2, hour=9)
    assert "2 active tasks for today" in with_tasks["greeting"]
    assert with_tasks["active_task_count"] == 2


def test_greeting_endpoint_returns_time_appropriate_greeting_and_task_count(isolated_env):
    db = isolated_env["database"]
    client = isolated_env["client"]

    db.save_tasks(
        [
            {"title": "Practice SQL", "priority_rank": 1, "task_date": REF},
            {"title": "Review FastAPI", "priority_rank": 2, "task_date": REF},
        ],
        reference_date=REF,
    )

    morning = client.get("/api/greeting?hour=9", headers=HEADERS)
    assert morning.status_code == 200
    body = morning.json()
    assert body["salutation"] == "Good morning"
    assert body["greeting"].startswith("Good morning! I'm ready.")
    assert "2 active tasks for today" in body["greeting"]
    assert body["active_task_count"] == 2

    afternoon = client.get("/api/greeting?hour=14", headers=HEADERS).json()
    assert afternoon["salutation"] == "Good afternoon"

    evening = client.get("/api/greeting?hour=21", headers=HEADERS).json()
    assert evening["salutation"] == "Good evening"

    assert client.get("/api/greeting?hour=24", headers=HEADERS).status_code == 400


def test_frontend_clean_capture_startup_greeting_and_idle_static_contract():
    root = Path(__file__).resolve().parent.parent
    voice_js = (root / "static" / "js" / "voice.js").read_text(encoding="utf-8")
    chat_js = (root / "static" / "js" / "views" / "chat.js").read_text(encoding="utf-8")
    api_js = (root / "static" / "js" / "api.js").read_text(encoding="utf-8")
    idle_js = (root / "static" / "js" / "idle_checkin.js").read_text(encoding="utf-8")
    index_html = (root / "static" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "static" / "js" / "app.js").read_text(encoding="utf-8")

    # Clean microphone constraints and strict client-side silence gate.
    assert "echoCancellation: true" in voice_js
    assert "noiseSuppression: true" in voice_js
    assert "autoGainControl: true" in voice_js
    assert "SILENCE_TRAILING_MS = 350" in voice_js
    assert "MIN_CLIP_MS = 500" in voice_js
    assert 'rec.lang = "en-IN"' in voice_js
    assert "this.maxRms < VAD_RMS_THRESHOLD" in voice_js
    assert "no_speech" in voice_js

    # Startup greeting: fetched from backend, displayed immediately, spoken
    # with first-gesture fallback if autoplay is blocked.
    assert "getGreeting" in api_js
    assert 'request(`/api/greeting${query}`' in api_js
    assert "initStartupGreeting" in chat_js
    assert "waitForGreetingGesture" in chat_js
    assert "speechSynthesis" in chat_js
    assert "getGreeting" in chat_js

    # Idle check-ins: configurable timer, consecutive cap, tab-hidden pause,
    # mute toggle, and no microphone/recording APIs in the module.
    assert "DEFAULT_IDLE_MS = 180000" in idle_js
    assert "MAX_CONSECUTIVE_CHECKINS = 3" in idle_js
    assert "document.hidden" in idle_js
    assert "markActivity" in idle_js
    assert "speakWithBrowserTTS" in idle_js
    assert "getUserMedia" not in idle_js
    assert "MediaRecorder" not in idle_js
    assert "VoiceInput" not in idle_js
    assert 'id="idleCheckinBtn"' in index_html
    assert '/static/js/idle_checkin.js' in index_html
    assert "LilaIdleCheckin.init()" in app_js
