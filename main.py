import uuid
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from core.config import GROQ_API_KEY, GEMINI_API_KEY
from core.database import (
    init_db,
    get_today_tasks,
    get_active_weekly_goals,
    toggle_task_status,
    delete_task,
    delete_weekly_goal,
    get_7day_analytics,
)
from core.voice_engine import transcribe_audio, synthesize_speech_b64
from core.cv_vault import store_cv, list_stored_cvs, match_best_cv_for_jd, delete_cv
from core.guardrails import validate_user_input, redact_secrets
from core.evals import compute_live_eval_metrics
from core.langfuse_eval import is_langfuse_configured
from core.agents import (
    route_user_utterance,
    run_weekly_goal_agent,
    run_daily_planner_agent,
    run_weekly_analyst_agent,
    run_general_chat_agent,
    run_interview_coach_agent,
)

init_db()
app = FastAPI(title="Lila — Sandboxed Voice AI Agent")
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "media-src 'self' data: blob:; "
        "connect-src 'self'; "
        "frame-ancestors 'self'"
    )
    return response

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)

class TaskToggleRequest(BaseModel):
    task_id: int
    completed: bool

class InterviewTurnRequest(BaseModel):
    session_id: str = ""
    jd_text: str = Field(default="", max_length=20000)
    level: int = Field(default=1, ge=1, le=3)
    user_answer: str = ""
    last_question: str = ""
    forced_cv_name: str = ""

@app.get("/")
async def serve_index():
    return FileResponse(STATIC_DIR / "index.html")

@app.get("/health")
async def health_check():
    return {"status": "ok"}

@app.get("/interview")
async def serve_interview():
    return FileResponse(STATIC_DIR / "interview.html")

@app.get("/api/state")
async def get_state():
    return {
        "tasks": get_today_tasks(),
        "goals": get_active_weekly_goals(),
        "cvs": list_stored_cvs(),
    }

@app.get("/api/status")
async def get_status():
    return {
        "status": "ok",
        "groq_configured": bool(GROQ_API_KEY),
        "gemini_configured": bool(GEMINI_API_KEY),
        "langfuse_configured": is_langfuse_configured(),
        "cv_count": len(list_stored_cvs()),
        "task_count": len(get_today_tasks()),
        "goal_count": len(get_active_weekly_goals()),
    }

@app.get("/api/analytics")
async def get_analytics():
    return get_7day_analytics()

@app.get("/api/evals")
async def get_evals():
    return compute_live_eval_metrics()

@app.post("/api/tasks/toggle")
async def api_toggle_task(req: TaskToggleRequest):
    toggle_task_status(req.task_id, req.completed)
    return {"ok": True}

@app.delete("/api/tasks/{task_id}")
async def api_delete_task(task_id: int):
    delete_task(task_id)
    return {"ok": True}

@app.delete("/api/goals/{goal_id}")
async def api_delete_goal(goal_id: int):
    delete_weekly_goal(goal_id)
    return {"ok": True}

@app.delete("/api/cv/{filename}")
async def api_delete_cv(filename: str):
    try:
        delete_cv(filename)
        return {"ok": True, "cvs": list_stored_cvs()}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=redact_secrets(str(e)))

@app.post("/api/cv/upload")
async def api_upload_cv(file: UploadFile = File(...)):
    try:
        if not file.filename:
            raise ValueError("The uploaded file needs a filename.")
        content = await file.read()
        store_cv(file.filename, content)
        return {"ok": True, "filename": file.filename, "cvs": list_stored_cvs()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=redact_secrets(str(e)))

@app.post("/api/cv/match")
async def api_match_cv(jd_text: str = Form("")):
    name, _, score = match_best_cv_for_jd(jd_text)
    return {"matched_cv": name, "match_score": score}

@app.post("/api/transcribe")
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

@app.post("/api/chat")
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

@app.post("/api/interview/turn")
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
