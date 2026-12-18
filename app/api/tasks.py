"""Workspace state, status, task, and weekly-goal endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.deps import reference_date_from_request
from app.core import config
from app.core.constants import APP_VERSION
from app.db import repository as repo
from app.schemas.requests import TaskCreateRequest, TaskToggleRequest
from app.services import task_planner
from app.services.cv_vault import list_stored_cvs
from app.services.langfuse_eval import is_langfuse_configured

router = APIRouter(prefix="/api", tags=["tasks"])


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"


@router.get("/state")
async def get_state(request: Request, response: Response):
    _no_store(response)
    ref = reference_date_from_request(request)
    last_completed = repo.get_last_completed()
    return {
        "today": ref.isoformat(),
        "tasks": repo.get_today_tasks(ref),
        "goals": repo.get_active_weekly_goals(ref),
        "cvs": list_stored_cvs(),
        "can_undo": last_completed is not None,
        "last_completed_title": last_completed["title"] if last_completed else "",
    }


@router.get("/status")
async def get_status(request: Request):
    ref = reference_date_from_request(request)
    return {
        "status": "ok",
        "version": APP_VERSION,
        "today": ref.isoformat(),
        "groq_configured": bool(config.GROQ_API_KEY),
        "gemini_configured": bool(config.GEMINI_API_KEY),
        "langfuse_configured": is_langfuse_configured(),
        "cv_count": len(list_stored_cvs()),
        "task_count": len(repo.get_today_tasks(ref)),
        "goal_count": len(repo.get_active_weekly_goals(ref)),
    }


@router.get("/tasks")
async def api_get_tasks(request: Request, response: Response, scope: str = "", date: str = ""):
    _no_store(response)
    ref = reference_date_from_request(request)
    if date:
        scope_obj = task_planner.parse_scope(date, ref)
        if scope_obj is None:
            day = ref
            scope_obj = task_planner.PlanScope("day", day, day, day)
    elif scope:
        scope_obj = task_planner.parse_scope(scope, ref)
        if scope_obj is None:
            scope_obj = task_planner.PlanScope("today", ref, ref, ref)
    else:
        scope_obj = task_planner.PlanScope("today", ref, ref, ref)
    tasks = repo.get_tasks_in_range(scope_obj.start.isoformat(), scope_obj.end.isoformat())
    payload = scope_obj.to_dict()
    payload["tasks"] = tasks
    payload["message"] = (
        f"No tasks scheduled for {scope_obj.label}, sir."
        if not tasks
        else f"{len(tasks)} task(s) scheduled for {scope_obj.label}."
    )
    return payload


@router.post("/tasks")
async def api_create_task(req: TaskCreateRequest, request: Request, response: Response):
    """Create an active task, upserting an exact normalized title + date match."""
    _no_store(response)
    ref = reference_date_from_request(request)
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Task title is required.")
    saved = repo.save_tasks(
        [
            {
                "title": title,
                "task_date": req.task_date,
                "priority_rank": req.priority_rank,
                "estimated_mins": req.estimated_mins,
                "rationale": req.rationale.strip(),
            }
        ],
        reference_date=ref,
    )
    if not saved:
        raise HTTPException(status_code=400, detail="Task could not be saved.")
    return {
        "ok": True,
        "task": saved[0],
        "tasks": repo.get_today_tasks(ref),
    }


@router.post("/tasks/toggle")
async def api_toggle_task(req: TaskToggleRequest, request: Request, response: Response):
    _no_store(response)
    ref = reference_date_from_request(request)
    completed_task = None
    if req.completed:
        completed_task = repo.toggle_task_status(req.task_id, True, ref)
    else:
        repo.toggle_task_status(req.task_id, False, ref)
    return {
        "ok": True,
        "completed_task": completed_task,
        "tasks": repo.get_today_tasks(ref),
    }


@router.post("/tasks/undo")
async def api_undo_task(request: Request, response: Response):
    _no_store(response)
    ref = reference_date_from_request(request)
    restored = repo.undo_last_completed()
    return {
        "ok": True,
        "restored_task": restored,
        "tasks": repo.get_today_tasks(ref),
    }


@router.delete("/tasks/{task_id}")
async def api_delete_task(task_id: int, request: Request, response: Response):
    _no_store(response)
    ref = reference_date_from_request(request)
    repo.delete_task(task_id)
    return {"ok": True, "tasks": repo.get_today_tasks(ref)}


@router.delete("/goals/{goal_id}")
async def api_delete_goal(goal_id: int, response: Response):
    _no_store(response)
    repo.delete_weekly_goal(goal_id)
    return {"ok": True}
