"""Pydantic API request models."""

from pydantic import BaseModel, Field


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
