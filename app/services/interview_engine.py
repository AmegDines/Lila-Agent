"""Mock interview engine: CV matching, scoring, feedback, and persistence."""

from __future__ import annotations

import os
import re
from typing import Any, Callable

from app.db import repository as repo
from app.schemas.llm import InterviewStepOutput
from app.services.cv_vault import get_cv_text, match_best_cv_for_jd
from app.services.guardrails import clamp_int, redact_secrets, sanitize_voice_summary
from app.services.langfuse_eval import log_eval_score

GROQ_INTERVIEW_MODEL = os.getenv("GROQ_INTERVIEW_MODEL", "llama-3.3-70b-versatile")


def is_explicit_interview_navigation(text: str) -> bool:
    """Only explicit requests to open the Interview section may navigate there."""
    raw = (text or "").strip()
    if not raw:
        return False
    normalized = re.sub(r"\s+", " ", raw).strip(" .!?").lower()
    normalized = re.sub(
        r"^(?:please\s+|can\s+you\s+|could\s+you\s+|let'?s\s+|i\s+want\s+to\s+|i'd\s+like\s+to\s+)+",
        "",
        normalized,
    )
    go_phrases = (
        r"(?:go\s+to|navigate\s+to|switch\s+to|take\s+me\s+to|open|show(?:\s+me)?)\s+"
        r"(?:the\s+)?(?:1[- ]on[- ]1\s+|1:1\s+|mock\s+)?interview"
        r"(?:\s+(?:section|studio|tab|view))?"
    )
    start_phrases = (
        r"(?:start|launch)\s+(?:the\s+)?(?:1[- ]on[- ]1\s+|1:1\s+|mock\s+)?interview"
        r"\s+(?:section|studio|tab|view)"
    )
    return bool(re.fullmatch(rf"(?:{go_phrases}|{start_phrases}|interview\s+(?:section|tab|studio))", normalized))



def run_interview_coach_agent(
    session_id: str,
    jd_text: str,
    level: int,
    user_answer: str = "",
    last_question: str = "",
    forced_cv_name: str = "",
    generate_fn: Callable[..., Any] | None = None,
) -> tuple[str, float, InterviewStepOutput]:
    from app.services.llm_router import generate_structured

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
    generator = generate_fn or generate_structured
    res = generator(system, prompt, InterviewStepOutput, GROQ_INTERVIEW_MODEL)

    res.evaluation_score = clamp_int(res.evaluation_score, 0, 10)
    res.answer_feedback = redact_secrets(res.answer_feedback)
    res.next_question = redact_secrets(res.next_question)
    res.cv_update_suggestions = [redact_secrets(s) for s in res.cv_update_suggestions]
    res.voice_summary = sanitize_voice_summary(res.voice_summary, max_words=65)

    if last_question and user_answer:
        repo.save_interview_turn(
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
