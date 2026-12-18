"""Chat, voice transcription, and deterministic command routing endpoints."""

from __future__ import annotations

import re

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.core import dates
from app.agents.orchestrator import (
    route_user_utterance,
    run_daily_planner_agent,
    run_general_chat_agent,
    run_weekly_goal_agent,
)
from app.api.deps import reference_date_from_request
from app.core.constants import MAX_AUDIO_BYTES
from app.db import repository as repo
from app.schemas.requests import ChatRequest
from app.services import analytics, interview_engine, task_planner
from app.services.greeting import build_startup_greeting
from app.services.guardrails import redact_secrets, validate_user_input
from app.services.llm_router import AIProviderUnavailable
from app.services.voice_engine import (
    NoSpeechError,
    synthesize_speech_b64,
    transcribe_audio,
)

router = APIRouter(prefix="/api", tags=["chat"])


def _base_payload(reference_date) -> dict:
    return {
        "intent": "general_chat",
        "reply_markdown": "",
        "voice_summary": "",
        "audio_b64": "",
        "audio_mime": "",
        "open_interview_popup": False,
        "navigate_to": None,
        "tasks": repo.get_today_tasks(reference_date),
        "goals": repo.get_active_weekly_goals(reference_date),
    }


def _format_active_tasks(tasks: list[dict]) -> str:
    if not tasks:
        return "None"
    return "\n".join(
        f"- {task['id']} | {task['title']} | {task['task_date']}"
        for task in tasks
    )


def _parse_task_delete_command(text: str) -> tuple[bool, bool, list[str]]:
    match = re.match(r"^\s*(?:please\s+)?(remove|delete|clear)\s+(.+?)\s*[.!?]*\s*$", text, re.I)
    if not match:
        return False, False, []

    remainder = match.group(2).strip().lower().replace("’", "'")
    bulk = bool(
        re.match(r"^all(?:\s|$)", remainder)
        or re.fullmatch(
            r"(?:the\s+)?(?:today'?s|today)\s+(?:active\s+)?(?:task\s+)?list",
            remainder,
        )
    )
    if bulk:
        return True, True, []

    targets = [
        target.strip(" \t\r\n.,;!?")
        for target in re.split(r"\s+and\s+|[,;]", match.group(2), flags=re.I)
        if target.strip(" \t\r\n.,;!?")
    ]
    return True, False, targets


def _resolve_task_delete_targets(
    tasks: list[dict],
    targets: list[str],
    delete_all: bool,
) -> tuple[list[dict], list[str]]:
    if delete_all:
        return tasks, []

    selected: dict[int, dict] = {}
    unmatched: list[str] = []
    for target in targets:
        number_match = re.fullmatch(r"(?:task\s+number\s+|#)(\d+)", target.strip(), re.I)
        if number_match:
            number = int(number_match.group(1))
            if 1 <= number <= len(tasks):
                task = tasks[number - 1]
                selected[int(task["id"])] = task
            else:
                unmatched.append(target)
            continue

        normalized_target = target.casefold()
        matches = [
            task for task in tasks
            if normalized_target in str(task.get("title", "")).casefold()
        ]
        if not matches:
            unmatched.append(target)
            continue
        selected.update((int(task["id"]), task) for task in matches)

    return list(selected.values()), unmatched


async def _attach_audio(payload: dict, spoken_text: str) -> dict:
    audio_b64, mime = await synthesize_speech_b64(spoken_text)
    payload["audio_b64"] = audio_b64
    payload["audio_mime"] = mime
    return payload


async def _finish_chat_response(
    session_id: str,
    user_content: str,
    payload: dict,
    active_tasks_before: list[dict],
) -> dict:
    active_tasks_after = repo.get_chat_active_tasks()
    if active_tasks_after != active_tasks_before:
        payload["active_tasks"] = active_tasks_after
    repo.save_chat_turn(session_id, user_content, payload.get("reply_markdown", ""))
    return await _attach_audio(payload, payload.get("voice_summary", ""))


def _clear_pending_plan(session_id: str) -> None:
    repo.clear_session_state(session_id or "default", task_planner.PLAN_PENDING_KEY)


def _no_speech_payload(message: str = "No speech detected in the audio.") -> dict:
    """Clean response for empty/silent/hallucinated audio (never sent to an LLM)."""
    return {
        "transcript": "",
        "no_speech": True,
        "ignored": True,
        "message": redact_secrets(message),
    }


@router.get("/greeting")
async def api_greeting(request: Request, hour: int | None = None):
    """Return a time-aware English startup greeting with today's active task count."""
    if hour is not None and not 0 <= hour <= 23:
        raise HTTPException(status_code=400, detail="hour must be between 0 and 23.")
    ref = reference_date_from_request(request)
    tasks = repo.get_today_tasks(ref)
    active_count = sum(
        1 for task in tasks if (task.get("status") or "pending") != "completed"
    )
    return build_startup_greeting(active_task_count=active_count, hour=hour)


@router.post("/transcribe")
async def api_transcribe(audio: UploadFile = File(...)):
    try:
        raw = await audio.read()
        if len(raw) > MAX_AUDIO_BYTES:
            raise ValueError("Audio file is too large. Maximum size is 25 MB.")
        if not raw:
            return _no_speech_payload("No audio was recorded. Please speak and try again.")
        text = transcribe_audio(raw, audio.filename or "voice.webm")
        clean = (text or "").strip()
        if not clean:
            return _no_speech_payload()
        return {"transcript": clean, "no_speech": False}
    except NoSpeechError as exc:
        # Silent/empty/too-short audio or filtered Whisper hallucination:
        # return a clean no_speech result instead of calling an LLM with noise.
        return _no_speech_payload(str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_secrets(str(exc)))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=redact_secrets(str(exc)))


@router.post("/chat")
async def api_chat(req: ChatRequest, request: Request):
    try:
        ref = reference_date_from_request(request, req.client_date)
        session_id = (req.session_id or "").strip() or "default"
        stored_user_content = redact_secrets(req.message)
        guard = validate_user_input(req.message, max_length=10000)
        if not guard.allowed:
            active_tasks = repo.get_chat_active_tasks()
            payload = {
                "intent": "blocked",
                "blocked": True,
                "blocked_category": guard.blocked_category,
                "reply_markdown": guard.reason,
                "voice_summary": guard.reason,
                "open_interview_popup": False,
                "navigate_to": None,
                "tasks": repo.get_today_tasks(ref),
                "goals": repo.get_active_weekly_goals(ref),
            }
            return await _finish_chat_response(
                session_id, stored_user_content, payload, active_tasks
            )

        text = guard.sanitized_text

        # Handle task deletion before routing, planning, or any LLM call.
        active_tasks = repo.get_chat_active_tasks()
        is_delete, delete_today, delete_targets = _parse_task_delete_command(text)
        if is_delete:
            today_tasks = repo.get_today_tasks(ref)
            candidate_tasks = today_tasks if today_tasks else active_tasks
            selected_tasks, unmatched = _resolve_task_delete_targets(
                candidate_tasks,
                delete_targets,
                delete_today,
            )
            deleted_tasks = []
            deleted_count = 0
            for task in selected_tasks:
                result = repo.delete_task(int(task["id"]))
                if isinstance(result, bool):
                    count = 1 if result else 0
                elif isinstance(result, int):
                    count = result
                else:
                    remaining_ids = {
                        int(active_task["id"])
                        for active_task in repo.get_chat_active_tasks()
                    }
                    count = 0 if int(task["id"]) in remaining_ids else 1
                deleted_count += count
                if count > 0:
                    deleted_tasks.append(task)

            deleted_titles = [task["title"] for task in deleted_tasks]
            if deleted_count:
                reply = f"Removed {deleted_count} task(s): {', '.join(deleted_titles)}, sir."
                if unmatched:
                    missing = " and ".join(f"'{target}'" for target in unmatched)
                    reply += f" I couldn't find {missing} in your active list."
            elif delete_today:
                reply = "There are no active tasks scheduled for today, sir."
            else:
                missing = " and ".join(f"'{target}'" for target in unmatched) or "'that task'"
                reply = f"I couldn't find {missing} in your active list, sir."

            payload = _base_payload(ref)
            payload.update(
                {
                    "intent": "task_delete",
                    "reply_markdown": reply,
                    "voice_summary": reply,
                    "deleted_count": deleted_count,
                    "deleted_tasks": deleted_tasks,
                    "tasks": repo.get_today_tasks(ref),
                }
            )
            return await _finish_chat_response(session_id, text, payload, active_tasks)

        conversation_history = repo.get_chat_history(session_id, limit=8)
        active_task_summary = _format_active_tasks(active_tasks)

        # 2) Undo a completed task (lossless restore from SQLite archive).
        undo_result = task_planner.handle_undo_command(text)
        if undo_result is not None:
            _clear_pending_plan(session_id)
            payload = _base_payload(ref)
            payload.update(undo_result)
            return await _finish_chat_response(
                session_id, text, payload, active_tasks
            )

        # 3) Complete a task by natural language.
        completion_result = task_planner.handle_completion_command(text, ref)
        if completion_result is not None:
            _clear_pending_plan(session_id)
            payload = _base_payload(ref)
            payload.update(completion_result)
            return await _finish_chat_response(
                session_id, text, payload, active_tasks
            )

        # 4) Interactive task plan retrieval (with one-step scope question).
        plan_result = task_planner.handle_task_plan_request(text, session_id, ref)
        if plan_result is not None:
            payload = _base_payload(ref)
            payload.update(plan_result)
            return await _finish_chat_response(
                session_id, text, payload, active_tasks
            )

        # 5) Strict interview navigation only on explicit commands.
        if interview_engine.is_explicit_interview_navigation(text):
            _clear_pending_plan(session_id)
            payload = _base_payload(ref)
            payload.update(
                {
                    "intent": "open_interview",
                    "reply_markdown": "Opening the **Interview** section in this tab, sir.",
                    "voice_summary": "Opening the Interview section, sir.",
                    "navigate_to": "interview",
                    "open_interview_popup": False,
                }
            )
            return await _finish_chat_response(
                session_id, text, payload, active_tasks
            )

        # 6) Performance/results only on explicit request.
        if analytics.is_performance_request(text):
            _clear_pending_plan(session_id)
            result = analytics.build_performance_chat_response(ref)
            payload = _base_payload(ref)
            payload.update(result)
            return await _finish_chat_response(
                session_id, text, payload, active_tasks
            )

        # 7) General LLM routing. The router may never auto-navigate to Interview
        # or auto-generate performance reports.
        route = route_user_utterance(
            text,
            conversation_history=conversation_history,
            active_task_summary=active_task_summary,
        )
        intent = route.intent
        if intent in ("open_interview", "weekly_report"):
            intent = "general_chat"

        if intent == "set_weekly_goal":
            res = run_weekly_goal_agent(
                text,
                ref,
                conversation_history=conversation_history,
                active_task_summary=active_task_summary,
            )
            reply_md, spoken = res.reply_markdown, res.voice_summary
        elif intent == "add_daily_tasks":
            res = run_daily_planner_agent(
                text,
                ref,
                conversation_history=conversation_history,
                active_task_summary=active_task_summary,
            )
            reply_md, spoken = res.reply_markdown, res.voice_summary
        else:
            intent = "general_chat"
            res = run_general_chat_agent(
                text,
                ref,
                conversation_history=conversation_history,
                active_task_summary=active_task_summary,
            )
            reply_md, spoken = res.reply_markdown, res.voice_summary

        payload = _base_payload(ref)
        payload.update(
            {
                "intent": intent,
                "reply_markdown": reply_md,
                "voice_summary": spoken,
            }
        )
        return await _finish_chat_response(
            session_id, text, payload, active_tasks
        )
    except HTTPException:
        raise
    except AIProviderUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=redact_secrets(str(exc)))
