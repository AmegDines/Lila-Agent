"""Task API request/response schemas."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class TaskItemSchema(BaseModel):
    id: int
    task_date: str
    title: str
    priority_rank: int = 1
    estimated_mins: int = 45
    rationale: str = ""
    status: str = "pending"
    created_at: str = ""


class TaskPlanResponse(BaseModel):
    range: str = "today"
    label: str = ""
    start: str = ""
    end: str = ""
    tasks: List[Dict[str, Any]] = Field(default_factory=list)
    message: str = ""


class TaskToggleResponse(BaseModel):
    ok: bool = True
    completed_task: Optional[Dict[str, Any]] = None
    restored_task: Optional[Dict[str, Any]] = None
    tasks: List[Dict[str, Any]] = Field(default_factory=list)
