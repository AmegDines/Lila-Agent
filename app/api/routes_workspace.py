from fastapi import APIRouter

from app.core.config import GEMINI_API_KEY, GROQ_API_KEY
from app.schemas.requests import TaskToggleRequest
from app.services.cv_vault import list_stored_cvs
from app.services.database import (
    delete_task,
    delete_weekly_goal,
    get_7day_analytics,
    get_active_weekly_goals,
    get_today_tasks,
    toggle_task_status,
)
from app.services.evals import compute_live_eval_metrics
from app.services.langfuse_eval import is_langfuse_configured

router = APIRouter(prefix="/api", tags=["workspace"])


@router.get("/state")
async def get_state():
    return {
        "tasks": get_today_tasks(),
        "goals": get_active_weekly_goals(),
        "cvs": list_stored_cvs(),
    }


@router.get("/status")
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


@router.get("/analytics")
async def get_analytics():
    return get_7day_analytics()


@router.get("/evals")
async def get_evals():
    return compute_live_eval_metrics()


@router.post("/tasks/toggle")
async def api_toggle_task(req: TaskToggleRequest):
    toggle_task_status(req.task_id, req.completed)
    return {"ok": True}


@router.delete("/tasks/{task_id}")
async def api_delete_task(task_id: int):
    delete_task(task_id)
    return {"ok": True}


@router.delete("/goals/{goal_id}")
async def api_delete_goal(goal_id: int):
    delete_weekly_goal(goal_id)
    return {"ok": True}
