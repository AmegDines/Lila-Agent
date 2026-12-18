"""1-on-1 interview turn endpoint."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException

from app.agents.orchestrator import run_interview_coach_agent
from app.schemas.requests import InterviewTurnRequest
from app.services.guardrails import redact_secrets, validate_user_input
from app.services.voice_engine import synthesize_speech_b64

router = APIRouter(prefix="/api", tags=["interview"])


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
    except Exception as exc:
        raise HTTPException(status_code=400, detail=redact_secrets(str(exc)))
