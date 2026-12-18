"""Analyze API response schemas."""

from __future__ import annotations

from typing import Any, Dict, List
from pydantic import BaseModel, Field


class InterviewAnalysis(BaseModel):
    has_data: bool = False
    total_turns: int = 0
    sessions_count: int = 0
    average_score: float = 0.0
    average_score_pct: float = 0.0
    best_score: float = 0.0
    latest_score: float = 0.0
    trend: List[Dict[str, Any]] = Field(default_factory=list)
    section_scores: List[Dict[str, Any]] = Field(default_factory=list)
    sessions: List[Dict[str, Any]] = Field(default_factory=list)
    gaps: List[Dict[str, Any]] = Field(default_factory=list)
    gap_note: str = ""


class TaskAnalysis(BaseModel):
    has_data: bool = False
    total_tasks: int = 0
    completed_tasks: int = 0
    pending_tasks: int = 0
    today_pending: int = 0
    overdue_count: int = 0
    completion_rate_pct: float = 0.0
    daily_consistency_pct: float = 0.0
    current_streak_days: int = 0
    daily_completion: List[Dict[str, Any]] = Field(default_factory=list)
    weekly_consistency: List[Dict[str, Any]] = Field(default_factory=list)
    overdue_tasks: List[Dict[str, Any]] = Field(default_factory=list)
    productivity_gaps: List[Dict[str, Any]] = Field(default_factory=list)
    gap_note: str = ""


class AnalyzeResponse(BaseModel):
    reference_date: str
    interview: InterviewAnalysis
    task: TaskAnalysis
