import uuid
from fastapi import APIRouter, File, HTTPException, UploadFile

from app.agents.orchestrator import (
    route_user_utterance,
    run_daily_planner_agent,
    run_general_chat_agent,
    run_interview_coach_agent,
    run_weekly_analyst_agent,
    run_weekly_goal_agent,
)
from app.schemas.requests import ChatRequest, InterviewTurnRequest
from app.services.database import get_active_weekly_goals, get_today_tasks
from app.services.guardrails import redact_secrets, validate_user_input
from app.services.voice_engine import synthesize_speech_b64, transcribe_audio

router = APIRouter(prefix="/api", tags=["agents"])


@router.post("/transcribe")
async def api_transcribe(audio: UploadFile = File(...)):
    try:
        raw = await audio.read()
        if len(raw) > 25 * 1024 * 1024:
            raise ValueError("Audio file is too large. Maximum size is 25 MB.")
        text = transcribe_audio(raw, audio.filename or "voice.webm")
        return {"transcript": text}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=redact_secrets(str(e)))
    except Exception as e:
        raise HTTPException(status_code=500, detail=redact_secrets(str(e)))


@router.post("/chat")
async def api_chat(req: ChatRequest):
    try:
        guard = validate_user_input(req.message, max_length=10000)
        if not guard.allowed:
            audio_b64, mime = await synthesize_speech_b64(guard.reason)
            return {
                "intent": "blocked",
                "blocked": True,
                "blocked_category": guard.blocked_category,
                "reply_markdown": guard.reason,
                "voice_summary": guard.reason,
                "audio_b64": audio_b64,
                "audio_mime": mime,
                "open_interview_popup": False,
                "tasks": get_today_tasks(),
                "goals": get_active_weekly_goals(),
            }

        route = route_user_utterance(guard.sanitized_text)
        open_interview_popup = False

        if route.intent == "set_weekly_goal":
            res = run_weekly_goal_agent(guard.sanitized_text)
            reply_md, spoken = res.reply_markdown, res.voice_summary
        elif route.intent == "add_daily_tasks":
            res = run_daily_planner_agent(guard.sanitized_text)
            reply_md, spoken = res.reply_markdown, res.voice_summary
        elif route.intent == "weekly_report":
            res = run_weekly_analyst_agent()
            reply_md, spoken = res.reply_markdown, res.voice_summary
        elif route.intent == "open_interview":
            open_interview_popup = True
            spoken = "Launching your one-on-one Lila Interview Studio now, sir."
            reply_md = "Opening the dedicated **Lila 1-on-1 Interview Studio** window, sir..."
        else:
            res = run_general_chat_agent(guard.sanitized_text)
            reply_md, spoken = res.reply_markdown, res.voice_summary

        audio_b64, mime = await synthesize_speech_b64(spoken)
        return {
            "intent": route.intent,
            "reply_markdown": reply_md,
            "voice_summary": spoken,
            "audio_b64": audio_b64,
            "audio_mime": mime,
            "open_interview_popup": open_interview_popup,
            "tasks": get_today_tasks(),
            "goals": get_active_weekly_goals(),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=redact_secrets(str(e)))


@router.post("/interview/turn")
async def api_interview_turn(req: InterviewTurnRequest):
    try:
        if req.jd_text.strip():
            jd_guard = validate_user_input(req.jd_text, max_length=20000)
            if not jd_guard.allowed:
                raise ValueError(jd_guard.reason)
            safe_jd = jd_guard.sanitized_text
        else:
            safe_jd = ""

        if req.user_answer.strip():
            ans_guard = validate_user_input(req.user_answer, max_length=10000)
            if not ans_guard.allowed:
                raise ValueError(ans_guard.reason)
            safe_answer = ans_guard.sanitized_text
        else:
            safe_answer = ""

        sid = req.session_id or str(uuid.uuid4())[:8]
        cv_name, match_score, res = run_interview_coach_agent(
            session_id=sid,
            jd_text=safe_jd,
            level=req.level,
            user_answer=safe_answer,
            last_question=req.last_question,
            forced_cv_name=req.forced_cv_name,
        )
        audio_b64, mime = await synthesize_speech_b64(res.voice_summary)
        return {
            "session_id": sid,
            "selected_cv": cv_name,
            "match_score": match_score,
            "evaluation_score": res.evaluation_score,
            "answer_feedback": res.answer_feedback,
            "cv_update_suggestions": res.cv_update_suggestions,
            "next_question": res.next_question,
            "voice_summary": res.voice_summary,
            "audio_b64": audio_b64,
            "audio_mime": mime,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=redact_secrets(str(e)))
