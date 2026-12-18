"""Pydantic v2 models for LLM structured outputs with safe defaults."""

from __future__ import annotations

from typing import List, Literal
from pydantic import BaseModel, Field


class IntentClassification(BaseModel):
    intent: Literal[
        "set_weekly_goal",
        "add_daily_tasks",
        "weekly_report",
        "open_interview",
        "general_chat",
    ] = "general_chat"


class GoalItem(BaseModel):
    goal_text: str = ""
    target_hours: float = 5.0


class WeeklyGoalExtraction(BaseModel):
    goals: List[GoalItem] = Field(default_factory=list)
    voice_summary: str = Field(default="", description="Concise 1-sentence spoken confirmation under 35 words.")
    reply_markdown: str = ""


class TaskItem(BaseModel):
    title: str = ""
    priority_rank: int = Field(default=5, description="1 = highest priority")
    estimated_mins: int = 45
    rationale: str = ""
    task_date: str = Field(default="", description="Exact local calendar date YYYY-MM-DD for this task")


class DailyPlanOutput(BaseModel):
    prioritized_tasks: List[TaskItem] = Field(default_factory=list)
    voice_summary: str = Field(default="", description="Concise 1-2 sentence spoken summary under 40 words.")
    reply_markdown: str = ""


class WeeklyReportOutput(BaseModel):
    completion_pct: float = 0.0
    areas_to_improve: List[str] = Field(default_factory=list)
    next_week_plan: List[str] = Field(default_factory=list)
    voice_summary: str = Field(default="", description="Concise 2-sentence spoken briefing under 45 words.")
    reply_markdown: str = ""


class GeneralChatOutput(BaseModel):
    voice_summary: str = Field(default="", description="Concise spoken summary under 40 words.")
    reply_markdown: str = ""


class InterviewStepOutput(BaseModel):
    evaluation_score: int = Field(default=0, description="Score 0-10 for previous answer (0 if first question)")
    answer_feedback: str = Field(default="", description="Actionable technical & delivery critique of previous answer")
    cv_update_suggestions: List[str] = Field(
        default_factory=list,
        description="Specific bullet-point rewrites to make the CV stronger for this JD",
    )
    next_question: str = Field(default="", description="Single focused technical/behavioral question for the current level")
    voice_summary: str = Field(
        default="",
        description="Brief feedback + next interview question spoken naturally (max 55 words).",
    )


__all__ = [
    "DailyPlanOutput",
    "GeneralChatOutput",
    "GoalItem",
    "IntentClassification",
    "InterviewStepOutput",
    "TaskItem",
    "WeeklyGoalExtraction",
    "WeeklyReportOutput",
]
