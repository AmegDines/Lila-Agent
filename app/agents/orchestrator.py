import os
from typing import List, Literal
from pydantic import BaseModel, Field

from app.agents.llm_router import generate_structured
from app.services.database import (
    get_active_weekly_goals,
    save_weekly_goal,
    save_tasks,
    get_today_tasks,
    get_7day_analytics,
    save_interview_turn,
)
from app.services.cv_vault import match_best_cv_for_jd, get_cv_text
from app.services.guardrails import (
    clamp_float,
    clamp_int,
    enforce_reply_guardrails,
    redact_secrets,
    sanitize_voice_summary,
)
from app.services.langfuse_eval import log_eval_score

GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
GROQ_REASONING_MODEL = os.getenv("GROQ_REASONING_MODEL", "openai/gpt-oss-120b")
GROQ_INTERVIEW_MODEL = os.getenv("GROQ_INTERVIEW_MODEL", "llama-3.3-70b-versatile")


class IntentClassification(BaseModel):
    intent: Literal["set_weekly_goal", "add_daily_tasks", "weekly_report", "open_interview", "general_chat"]


class GoalItem(BaseModel):
    goal_text: str
    target_hours: float = 5.0


class WeeklyGoalExtraction(BaseModel):
    goals: List[GoalItem]
    voice_summary: str = Field(description="Concise 1-sentence spoken confirmation under 35 words.")
    reply_markdown: str


class TaskItem(BaseModel):
    title: str
    priority_rank: int = Field(description="1 = highest priority")
    estimated_mins: int
    rationale: str


class DailyPlanOutput(BaseModel):
    prioritized_tasks: List[TaskItem]
    voice_summary: str = Field(description="Concise 1-2 sentence spoken summary under 40 words.")
    reply_markdown: str


class WeeklyReportOutput(BaseModel):
    completion_pct: float
    areas_to_improve: List[str]
    next_week_plan: List[str]
    voice_summary: str = Field(description="Concise 2-sentence spoken briefing under 45 words.")
    reply_markdown: str


class GeneralChatOutput(BaseModel):
    voice_summary: str = Field(description="Concise spoken summary under 40 words.")
    reply_markdown: str


class InterviewStepOutput(BaseModel):
    evaluation_score: int = Field(description="Score 0-10 for previous answer (0 if first question)")
    answer_feedback: str = Field(description="Actionable technical & delivery critique of previous answer")
    cv_update_suggestions: List[str] = Field(
        description="Specific bullet-point rewrites to make the CV stronger for this JD"
    )
    next_question: str = Field(description="Single focused technical/behavioral question for the current level")
    voice_summary: str = Field(
        description="Brief feedback + next interview question spoken naturally (max 55 words)."
    )


def route_user_utterance(user_text: str) -> IntentClassification:
    system = (
        "Classify the user's message into one intent:\n"
        "- set_weekly_goal: setting or updating weekly learning, coding, or career goals\n"
        "- add_daily_tasks: adding tasks, study items, coding work, or deadlines for today\n"
        "- weekly_report: asking for weekly review, progress report, or areas to improve\n"
        "- open_interview: asking to start a mock interview or practice interview questions\n"
        "- general_chat: general questions, career advice, or CV questions."
    )
    return generate_structured(system, user_text, IntentClassification, GROQ_FAST_MODEL)


def run_weekly_goal_agent(user_text: str) -> WeeklyGoalExtraction:
    system = (
        "You are Lila, a sharp, supportive AI Career & Productivity Assistant. "
        "Always address the user respectfully as 'sir' in both reply_markdown and voice_summary. "
        "Extract weekly educational, technical, or career goals from the user's message. "
        "Estimate target_hours if not stated. Format reply_markdown cleanly."
    )
    res = generate_structured(system, user_text, WeeklyGoalExtraction, GROQ_FAST_MODEL)
    for g in res.goals:
        g.target_hours = clamp_float(g.target_hours, 0.5, 80.0)
        save_weekly_goal(goal_text=redact_secrets(g.goal_text), target_hours=g.target_hours)
    res.reply_markdown, res.voice_summary = enforce_reply_guardrails(res.reply_markdown, res.voice_summary)
    return res


def run_daily_planner_agent(user_text: str) -> DailyPlanOutput:
    weekly_goals = get_active_weekly_goals()
    existing_tasks = get_today_tasks()
    system = (
        "You are Lila, an autonomous Daily Task Prioritizer Agent focused strictly on productivity, "
        "learning, projects, and career preparation. Always address the user respectfully as 'sir' in both reply_markdown and voice_summary.\n"
        "1. Parse all tasks from the user's message.\n"
        "2. Rank priority_rank (1 = highest) using Goal Alignment (45%), Urgency (35%), and Skill Impact (20%).\n"
        "3. Return a clean Markdown table or numbered list in reply_markdown explaining the priority order."
    )
    prompt = f"Active Weekly Goals: {weekly_goals}\nExisting Tasks Today: {existing_tasks}\nNew User Input: {user_text}"
    res = generate_structured(system, prompt, DailyPlanOutput, GROQ_FAST_MODEL)
    for t in res.prioritized_tasks:
        t.priority_rank = clamp_int(t.priority_rank, 1, 20)
        t.estimated_mins = clamp_int(t.estimated_mins, 5, 480)
        t.title = redact_secrets(t.title)
        t.rationale = redact_secrets(t.rationale)
    save_tasks([t.model_dump() for t in res.prioritized_tasks])
    res.reply_markdown, res.voice_summary = enforce_reply_guardrails(res.reply_markdown, res.voice_summary)
    return res


def run_weekly_analyst_agent() -> WeeklyReportOutput:
    data = get_7day_analytics()
    goals = get_active_weekly_goals()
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


def run_general_chat_agent(user_text: str) -> GeneralChatOutput:
    goals = get_active_weekly_goals()
    tasks = get_today_tasks()
    system = (
        "You are Lila, a sharp, supportive AI Career & Productivity Assistant. Always address the user respectfully as 'sir' "
        "in both reply_markdown and voice_summary. Answer clearly using Markdown. "
        "Reference the user's active goals and tasks when helpful."
    )
    prompt = f"Goals: {goals}\nToday's Tasks: {tasks}\nUser Message: {user_text}"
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
    if forced_cv_name:
        cv_name = forced_cv_name
        cv_text = get_cv_text(cv_name)
        match_score = 100.0
    else:
        cv_name, cv_text, match_score = match_best_cv_for_jd(jd_text)

    if not cv_name:
        raise ValueError("No CV found in your vault. Upload at least one CV in the main dashboard first.")

    level_desc = {
        1: "Level 1 (Foundations & Screening: resume walkthrough, core concepts, SQL/coding fundamentals)",
        2: "Level 2 (Applied Engineering & Scenarios: debugging, edge cases, architecture trade-offs)",
        3: "Level 3 (Bar-Raiser / System Design: scalability, deep optimization, STAR behavioral rigor)",
    }.get(level, "Level 2 (Applied Engineering)")

    system = (
        f"You are Lila, an elite Technical Interviewer conducting a 1-on-1 {level_desc} session. "
        "Always address the candidate respectfully as 'sir'.\n"
        "1. If Last Question is empty, set evaluation_score=0, greet the candidate concisely as 'sir', and ask Question 1 tailored to their CV and target JD.\n"
        "2. If Last Question is provided, score User Answer (0-10), give direct technical feedback, "
        "provide specific CV bullet-point edits to address gaps against the JD, and ask the next progressive question."
    )
    prompt = (
        f"Selected CV ({cv_name}):\n{cv_text[:3500]}\n\n"
        f"Target Job Description:\n{jd_text[:2000]}\n\n"
        f"Last Question: {last_question}\n"
        f"User Answer: {user_answer}"
    )
    res = generate_structured(system, prompt, InterviewStepOutput, GROQ_INTERVIEW_MODEL)
    res.evaluation_score = clamp_int(res.evaluation_score, 0, 10)
    res.answer_feedback = redact_secrets(res.answer_feedback)
    res.next_question = redact_secrets(res.next_question)
    res.cv_update_suggestions = [redact_secrets(s) for s in res.cv_update_suggestions]
    res.voice_summary = sanitize_voice_summary(res.voice_summary, max_words=65)

    if last_question and user_answer:
        save_interview_turn(
            session_id=session_id,
            cv_filename=cv_name,
            jd_summary=jd_text[:150],
            level=level,
            question=last_question,
            user_answer=user_answer,
            score=res.evaluation_score,
            feedback=res.answer_feedback,
            cv_suggestions="\n".join(res.cv_update_suggestions),
        )
        log_eval_score(
            trace_name="lila.interview_turn",
            score_name="interview_answer_score",
            value=res.evaluation_score / 10.0,
            comment=f"Level {level} score={res.evaluation_score}/10",
            metadata={"session_id": session_id, "cv": cv_name, "match_score": match_score},
        )
    return cv_name, match_score, res
