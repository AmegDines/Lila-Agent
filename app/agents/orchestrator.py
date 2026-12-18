"""Multi-agent orchestration facade.

Deterministic task/plan/interview routing lives in service modules; this module
keeps the historic agent entrypoints and injects the configured LLM router so
existing callers and tests can patch ``generate_structured`` here.
"""

from __future__ import annotations

import os

from app.db import repository as repo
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
from app.services import interview_engine, task_planner
from app.services.guardrails import (
    clamp_float,
    enforce_reply_guardrails,
    redact_secrets,
    sanitize_voice_summary,
)
from app.services.llm_router import generate_structured

GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
GROQ_REASONING_MODEL = os.getenv("GROQ_REASONING_MODEL", "openai/gpt-oss-120b")
GROQ_INTERVIEW_MODEL = os.getenv("GROQ_INTERVIEW_MODEL", "llama-3.3-70b-versatile")


def _chat_context(
    conversation_history: list[dict] | None = None,
    active_task_summary: str = "None",
) -> str:
    history = conversation_history or []
    history_text = "\n".join(
        f"{message['role']}: {message['content']}" for message in history
    ) or "(none)"
    return f"Recent Conversation:\n{history_text}\nActive Tasks:\n{active_task_summary}"


def route_user_utterance(
    user_text: str,
    conversation_history: list[dict] | None = None,
    active_task_summary: str = "None",
) -> IntentClassification:
    context = _chat_context(conversation_history, active_task_summary)
    system = (
        "Classify the user's message into one intent:\n"
        "- set_weekly_goal: setting or updating weekly learning, coding, or career goals\n"
        "- add_daily_tasks: adding tasks, study items, coding work, or deadlines\n"
        "- general_chat: general questions, career advice, CV questions, or anything else.\n"
        "Never classify interview navigation; the UI handles interview navigation only on explicit commands.\n"
        f"{context}"
    )
    return generate_structured(
        system,
        f"{context}\nCurrent User Message: {user_text}",
        IntentClassification,
        GROQ_FAST_MODEL,
    )


def run_weekly_goal_agent(
    user_text: str,
    reference_date=None,
    conversation_history: list[dict] | None = None,
    active_task_summary: str = "None",
) -> WeeklyGoalExtraction:
    context = _chat_context(conversation_history, active_task_summary)
    system = (
        "You are Lila, a sharp, supportive AI Career & Productivity Assistant. "
        "Always address the user respectfully as 'sir' in both reply_markdown and voice_summary. "
        "Extract weekly educational, technical, or career goals from the user's message. "
        "Estimate target_hours if not stated. Format reply_markdown cleanly. "
        "Use conversation history only to interpret the current message; extract only goals requested now. "
        f"{context}"
    )
    res = generate_structured(
        system,
        f"{context}\nCurrent User Message: {user_text}",
        WeeklyGoalExtraction,
        GROQ_FAST_MODEL,
    )
    for goal in res.goals:
        goal.target_hours = clamp_float(goal.target_hours, 0.5, 80.0)
        repo.save_weekly_goal(
            goal_text=redact_secrets(goal.goal_text),
            target_hours=goal.target_hours,
            today=reference_date,
        )
    res.reply_markdown, res.voice_summary = enforce_reply_guardrails(res.reply_markdown, res.voice_summary)
    return res


def run_daily_planner_agent(
    user_text: str,
    reference_date=None,
    conversation_history: list[dict] | None = None,
    active_task_summary: str = "None",
) -> DailyPlanOutput:
    res = task_planner.run_daily_planner(
        user_text=user_text,
        reference_date=reference_date,
        generate_fn=generate_structured,
        model=GROQ_FAST_MODEL,
        conversation_history=conversation_history,
        active_task_summary=active_task_summary,
    )
    res.reply_markdown, res.voice_summary = enforce_reply_guardrails(res.reply_markdown, res.voice_summary)
    return res


def run_weekly_analyst_agent(reference_date=None) -> WeeklyReportOutput:
    data = repo.get_7day_analytics(reference_date)
    goals = repo.get_active_weekly_goals(reference_date)
    system = (
        "You are Lila, a Senior Performance & Career Analyst Agent. Always address the user respectfully as 'sir' "
        "in both reply_markdown and voice_summary. Analyze the past 7 days of task completion "
        "and mock interview scores. Identify concrete areas to improve and an action plan for next week."
    )
    prompt = f"Weekly Goals: {goals}\n7-Day Logs: {data}"
    res = generate_structured(system, prompt, WeeklyReportOutput, GROQ_REASONING_MODEL)
    res.completion_pct = clamp_float(res.completion_pct, 0.0, 100.0)
    res.reply_markdown, res.voice_summary = enforce_reply_guardrails(res.reply_markdown, res.voice_summary)
    return res


def run_general_chat_agent(
    user_text: str,
    reference_date=None,
    conversation_history: list[dict] | None = None,
    active_task_summary: str = "None",
) -> GeneralChatOutput:
    goals = repo.get_active_weekly_goals(reference_date)
    tasks = repo.get_today_tasks(reference_date)
    context = _chat_context(conversation_history, active_task_summary)
    system = (
        "You are Lila, a sharp, supportive AI Career & Productivity Assistant. Always address the user respectfully as 'sir' "
        "in both reply_markdown and voice_summary. Answer clearly using Markdown. "
        "Reference the user's active goals and tasks when helpful. "
        "Do not invent performance scores, metrics, or evaluation feedback unless the user explicitly asked for them. "
        f"{context}"
    )
    prompt = f"Goals: {goals}\nToday's Tasks: {tasks}\n{context}\nCurrent User Message: {user_text}"
    res = generate_structured(system, prompt, GeneralChatOutput, GROQ_FAST_MODEL)
    res.reply_markdown, res.voice_summary = enforce_reply_guardrails(res.reply_markdown, res.voice_summary)
    return res


def run_interview_coach_agent(
    session_id: str,
    jd_text: str,
    level: int,
    user_answer: str = "",
    last_question: str = "",
    forced_cv_name: str = "",
) -> tuple[str, float, InterviewStepOutput]:
    return interview_engine.run_interview_coach_agent(
        session_id=session_id,
        jd_text=jd_text,
        level=level,
        user_answer=user_answer,
        last_question=last_question,
        forced_cv_name=forced_cv_name,
        generate_fn=generate_structured,
    )


__all__ = [
    "DailyPlanOutput",
    "GeneralChatOutput",
    "GoalItem",
    "GROQ_FAST_MODEL",
    "GROQ_INTERVIEW_MODEL",
    "GROQ_REASONING_MODEL",
    "IntentClassification",
    "InterviewStepOutput",
    "TaskItem",
    "WeeklyGoalExtraction",
    "WeeklyReportOutput",
    "route_user_utterance",
    "run_daily_planner_agent",
    "run_general_chat_agent",
    "run_interview_coach_agent",
    "run_weekly_analyst_agent",
    "run_weekly_goal_agent",
    "sanitize_voice_summary",
]
