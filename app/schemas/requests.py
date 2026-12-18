"""Pydantic API request models."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.llm import (  # noqa: F401
    DailyPlanOutput,
    GeneralChatOutput,
    GoalItem,
    IntentClassification,
    InterviewStepOutput,
    TaskItem,
    WeeklyGoalExtraction,
    WeeklyReportOutput,
)
from app.schemas.tasks import TaskItemSchema, TaskPlanResponse, TaskToggleResponse  # noqa: F401


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    session_id: str = Field(default="", max_length=128)
    client_date: str = Field(default="", max_length=10)


class TaskToggleRequest(BaseModel):
    task_id: int
    completed: bool = True


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    task_date: str = Field(default="", max_length=10)
    priority_rank: int = Field(default=1, ge=1, le=20)
    estimated_mins: int = Field(default=45, ge=5, le=480)
    rationale: str = Field(default="", max_length=1000)


class InterviewTurnRequest(BaseModel):
    session_id: str = ""
    jd_text: str = Field(default="", max_length=20000)
    level: int = Field(default=1, ge=1, le=3)
    user_answer: str = ""
    last_question: str = ""
    forced_cv_name: str = ""


__all__ = [
    "ChatRequest",
    "DailyPlanOutput",
    "GeneralChatOutput",
    "GoalItem",
    "IntentClassification",
    "InterviewStepOutput",
    "InterviewTurnRequest",
    "TaskItem",
    "TaskItemSchema",
    "TaskPlanResponse",
    "TaskToggleRequest",
    "TaskToggleResponse",
    "TaskCreateRequest",
    "WeeklyGoalExtraction",
    "WeeklyReportOutput",
]
