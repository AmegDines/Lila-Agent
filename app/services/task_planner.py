"""Deterministic task planning, date assignment, plan retrieval, completion, and undo.

The LLM is used only to extract/prioritise tasks; all date handling, scope
filtering, completion matching, and undo behaviour is deterministic and backed
by SQLite.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, Optional, Tuple

from app.core import dates
from app.core.constants import TASK_PLAN_SCOPE_PROMPT
from app.db import repository as repo
from app.schemas.llm import DailyPlanOutput, TaskItem

PLAN_PENDING_KEY = "pending_plan_scope"


@dataclass(frozen=True)
class PlanScope:
    kind: str  # today | week | month | day
    start: date
    end: date
    day: Optional[date] = None

    @property
    def label(self) -> str:
        if self.kind == "today":
            return "today"
        if self.kind == "week":
            return "this week"
        if self.kind == "month":
            return "this month"
        return (self.day or self.start).isoformat()

    @property
    def display(self) -> str:
        if self.kind == "day" and self.day:
            return f"{self.day.isoformat()} ({self.day.strftime('%A')})"
        return self.label

    def to_dict(self) -> Dict[str, Any]:
        return {
            "range": self.kind,
            "label": self.label,
            "display": self.display,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }


def parse_scope(text: str, reference_date: str | date | None = None) -> Optional[PlanScope]:
    """Parse Today / This Week / This Month / exact day from natural language."""
    raw = (text or "").strip()
    if not raw:
        return None
    lower = raw.lower()
    ref = dates.get_local_today(reference_date)

    if re.fullmatch(r"(?:this\s+|current\s+)?week", lower.strip()):
        start, end = dates.week_bounds(ref)
        return PlanScope("week", start, end)
    if re.search(r"\bthis\s+week\b|\bcurrent\s+week\b|\bfor\s+(?:the\s+)?week\b|\bweekly\b", lower):
        start, end = dates.week_bounds(ref)
        return PlanScope("week", start, end)

    if re.fullmatch(r"(?:this\s+|current\s+)?month", lower.strip()):
        start, end = dates.month_bounds(ref)
        return PlanScope("month", start, end)
    if re.search(r"\bthis\s+month\b|\bcurrent\s+month\b|\bfor\s+(?:the\s+)?month\b|\bmonthly\b", lower):
        start, end = dates.month_bounds(ref)
        return PlanScope("month", start, end)

    if re.search(r"\btoday(?:'s)?\b", lower):
        return PlanScope("today", ref, ref, ref)

    mentions = dates.find_date_mentions(raw, ref)
    if mentions:
        day = mentions[0].value
        return PlanScope("day", day, day, day)

    return None


def is_scope_only_reply(text: str, reference_date: str | date | None = None) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    cleaned = re.sub(r"[^a-z0-9\s:\-/]", " ", raw.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned.split()) > 7:
        return False
    if re.search(r"\b(results?|performance|interview|complete|completed|undo|add|delete|remove|goal|report|score)\b", cleaned):
        return False
    return parse_scope(raw, reference_date) is not None


def is_plan_retrieval_request(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    lower = raw.lower()
    if re.match(r"^\s*(?:please\s+)?(?:add|create|schedule|plan|complete|mark|delete|remove|finish|undo|set)\b", lower):
        if not re.search(r"\b(?:show|view|retrieve|display|list|what|see)\b", lower):
            return False
    patterns = [
        r"\b(?:show|retrieve|view|display|list|get|see|pull\s+up|open|what(?:'s| is| are| do)?|which)\b.*\b(?:task\s+plan|tasks?|plan|to-?do\s+list|schedule)\b",
        r"\b(?:task\s+plan|task\s+list|my\s+tasks|my\s+plan|my\s+schedule|to-?do\s+list)\b",
        r"^\s*(?:my\s+)?tasks?\b",
    ]
    return any(re.search(pattern, lower) for pattern in patterns)


def _format_relative_range(scope: PlanScope) -> str:
    if scope.kind == "day":
        return scope.display
    return f"{scope.display} ({scope.start.isoformat()} to {scope.end.isoformat()})"


def build_plan_response(scope: PlanScope) -> Dict[str, Any]:
    tasks = repo.get_tasks_in_range(scope.start.isoformat(), scope.end.isoformat())
    payload = scope.to_dict()
    payload["tasks"] = tasks
    if not tasks:
        message = f"No tasks scheduled for {scope.label}, sir."
        payload["message"] = message
        return {
            "intent": "task_plan",
            "reply_markdown": message,
            "voice_summary": message,
            "task_plan": payload,
        }

    heading = "Today" if scope.kind == "today" else (
        "This Week" if scope.kind == "week" else ("This Month" if scope.kind == "month" else scope.display)
    )
    lines = [f"## Task Plan — {heading}", f"*Range: {_format_relative_range(scope)}*", ""]
    for task in tasks:
        lines.append(
            f"- **P{task['priority_rank']}** {task['title']} — {task['estimated_mins']}m ({task['task_date']})"
        )
    lines.append("")
    lines.append("Completed a task? Say or type **complete <task>** — then **undo** restores it.")
    reply = "\n".join(lines)
    count = len(tasks)
    voice = (
        f"You have {count} task{'s' if count != 1 else ''} scheduled for {scope.label}, sir. "
        f"Top priority: {tasks[0]['title']}."
    )
    payload["message"] = f"{count} task(s) scheduled for {scope.label}."
    return {
        "intent": "task_plan",
        "reply_markdown": reply,
        "voice_summary": voice,
        "task_plan": payload,
    }


def handle_task_plan_request(
    text: str,
    session_id: str,
    reference_date: str | date | None = None,
) -> Optional[Dict[str, Any]]:
    """Handle plan retrieval with an interactive one-step scope prompt."""
    session = session_id or "default"
    pending = repo.get_session_state(session, PLAN_PENDING_KEY)
    retrieval = is_plan_retrieval_request(text)

    if pending:
        if retrieval:
            scope = parse_scope(text, reference_date)
            if scope is None:
                repo.set_session_state(session, PLAN_PENDING_KEY, "1")
                return _scope_prompt_response()
            repo.clear_session_state(session, PLAN_PENDING_KEY)
            return build_plan_response(scope)
        if is_scope_only_reply(text, reference_date):
            scope = parse_scope(text, reference_date)
            repo.clear_session_state(session, PLAN_PENDING_KEY)
            if scope is not None:
                return build_plan_response(scope)
            return _scope_prompt_response()
        # User switched to a different request; drop the stale prompt state.
        repo.clear_session_state(session, PLAN_PENDING_KEY)
        return None

    if not retrieval:
        return None

    scope = parse_scope(text, reference_date)
    if scope is None:
        repo.set_session_state(session, PLAN_PENDING_KEY, "1")
        return _scope_prompt_response()
    return build_plan_response(scope)


def _scope_prompt_response() -> Dict[str, Any]:
    return {
        "intent": "task_plan_scope",
        "reply_markdown": TASK_PLAN_SCOPE_PROMPT,
        "voice_summary": TASK_PLAN_SCOPE_PROMPT,
        "task_plan": {"range": None, "awaiting_scope": True, "message": TASK_PLAN_SCOPE_PROMPT},
    }


# ---------------------------------------------------------------------------
# Completion & undo commands
# ---------------------------------------------------------------------------

def parse_completion_command(text: str) -> Tuple[bool, Optional[str], Optional[int]]:
    raw = (text or "").strip()
    if not raw:
        return False, None, None
    normalized = re.sub(r"\s+", " ", raw).strip(" .!?")
    lower = normalized.lower()

    if lower in {
        "complete", "completed", "done", "finished",
        "mark complete", "mark completed", "mark done", "task complete", "task completed",
    }:
        return True, None, None

    target: Optional[str] = None
    patterns = [
        r"^(?:please\s+)?(?:mark|set)\s+(?:the\s+)?(?:task\s+)?(.+?)\s+(?:as\s+)?(?:complete|completed|done|finished)$",
        r"^(?:please\s+)?(?:i\s+(?:have\s+|'ve\s+)?|i've\s+)?(?:completed|finished|complete|finish|done\s+with)\s+(.+)$",
        r"^(?:please\s+)?(?:complete|finish)\s+(.+)$",
        r"^(?:the\s+)?(?:task\s+)?(.+?)\s+(?:is\s+)?(?:complete|completed|done)$",
    ]
    for pattern in patterns:
        match = re.match(pattern, normalized, re.I)
        if match:
            target = match.group(1).strip(" '\"")
            break
    if target is None:
        return False, None, None

    if target.lower() in {"it", "that", "this", "the task", "task"}:
        return True, None, None

    lowered_target = target.lower()
    id_match = re.fullmatch(r"(?:task\s*)?#?(\d+)", lowered_target)
    if id_match:
        return True, None, int(id_match.group(1))
    task_num = re.fullmatch(r"task\s+#?(\d+)", lowered_target)
    if task_num:
        return True, None, int(task_num.group(1))
    target = re.sub(r"^(?:the\s+)?task\s+(?=[a-z])", "", target, flags=re.I).strip()
    return True, target or None, None


def handle_completion_command(
    text: str,
    reference_date: str | date | None = None,
) -> Optional[Dict[str, Any]]:
    matched, query, task_id = parse_completion_command(text)
    if not matched:
        return None
    archived = repo.complete_matching_task(query=query, task_id=task_id, reference_date=reference_date)
    if archived is None:
        message = (
            "I could not find a matching active task to complete, sir. "
            "Try 'complete <task title>' or check your task list."
        )
        return {
            "intent": "task_complete",
            "reply_markdown": message,
            "voice_summary": "I could not find a matching active task to complete, sir.",
            "completed_task": None,
        }
    title = archived["title"]
    day = archived["task_date"]
    reply = (
        f"Completed **{title}** (scheduled for {day}), sir. "
        "Say or type **undo** if you want to restore it."
    )
    voice = f"Completed {title}, sir. Say undo to restore it."
    return {
        "intent": "task_complete",
        "reply_markdown": reply,
        "voice_summary": voice,
        "completed_task": archived,
    }


def is_undo_command(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", (text or "").strip()).strip(" .!?").lower()
    if not normalized:
        return False
    return bool(re.fullmatch(
        r"(?:please\s+)?(?:undo|undo\s+(?:that|last|the\s+last)?(?:\s+task)?|"
        r"restore(?:\s+(?:the\s+)?last)?(?:\s+task)?|bring\s+(?:it|that|the\s+task)\s+back)",
        normalized,
    ))


def handle_undo_command(text: str) -> Optional[Dict[str, Any]]:
    if not is_undo_command(text):
        return None
    restored = repo.undo_last_completed()
    if restored is None:
        message = "There is no completed task to undo, sir."
        return {
            "intent": "task_undo",
            "reply_markdown": message,
            "voice_summary": message,
            "restored_task": None,
        }
    title = restored["title"]
    day = restored["task_date"]
    priority = restored["priority_rank"]
    mins = restored["estimated_mins"]
    reply = (
        f"Restored **{title}** back to your active tasks for {day} "
        f"(priority **P{priority}**, {mins}m), sir."
    )
    voice = f"Restored {title} for {day}, sir."
    return {
        "intent": "task_undo",
        "reply_markdown": reply,
        "voice_summary": voice,
        "restored_task": restored,
    }


# ---------------------------------------------------------------------------
# Daily planner date assignment
# ---------------------------------------------------------------------------

def _task_task_tokens(task: TaskItem) -> set[str]:
    words = re.findall(r"[a-z0-9]+", f"{task.title} {task.rationale}".lower())
    stop = {"the", "a", "an", "and", "for", "with", "to", "of", "on", "in", "today", "tomorrow"}
    return {w for w in words if len(w) > 2 and w not in stop}


def _match_segment_date(task: TaskItem, segments: list[tuple[str, date]]) -> Optional[date]:
    if not segments:
        return None
    tokens = _task_task_tokens(task)
    best_date: Optional[date] = None
    best_score = 0
    for segment, day in segments:
        seg_tokens = set(re.findall(r"[a-z0-9]+", segment.lower()))
        score = len(tokens & seg_tokens)
        if score > best_score:
            best_score = score
            best_date = day
    if best_date is not None and best_score > 0:
        return best_date
    return None


def assign_task_dates(
    tasks: list[TaskItem],
    user_text: str,
    reference_date: str | date | None = None,
) -> None:
    ref = dates.get_local_today(reference_date)
    mentions = dates.find_date_mentions(user_text or "", ref)
    unique = dates.unique_mentioned_dates(user_text or "", ref)
    segments = dates.date_segments(user_text or "", ref)
    for task in tasks:
        explicit = dates.parse_single_date(task.task_date, ref) if task.task_date else None
        if explicit is not None:
            task.task_date = explicit.isoformat()
            continue
        if len(unique) == 1:
            task.task_date = unique[0].isoformat()
            continue
        if len(unique) > 1:
            matched = _match_segment_date(task, segments)
            if matched is not None:
                task.task_date = matched.isoformat()
                continue
            # Deterministic fallback: preserve mention order when no lexical hint.
            task.task_date = unique[0].isoformat()
            continue
        if mentions:
            task.task_date = mentions[0].value.isoformat()
        else:
            task.task_date = ref.isoformat()


def run_daily_planner(
    user_text: str,
    reference_date: str | date | None = None,
    generate_fn: Callable[..., Any] | None = None,
    model: str = "openai/gpt-oss-20b",
    conversation_history: list[dict] | None = None,
    active_task_summary: str = "None",
) -> DailyPlanOutput:
    from app.services.llm_router import generate_structured

    ref = dates.get_local_today(reference_date)
    weekly_goals = repo.get_active_weekly_goals(ref)
    existing_tasks = repo.get_today_tasks(ref)
    system = (
        "You are Lila, an autonomous Daily Task Prioritizer Agent focused strictly on productivity, "
        "learning, projects, and career preparation. Always address the user respectfully as 'sir' in both reply_markdown and voice_summary.\n"
        "1. Parse all tasks from the user's message.\n"
        "2. Rank priority_rank (1 = highest) using Goal Alignment (45%), Urgency (35%), and Skill Impact (20%).\n"
        "3. For every task, set task_date to an exact local calendar date in YYYY-MM-DD format. "
        "Resolve relative phrases like 'today', 'tomorrow', 'next Monday' and dates like 'Dec 20' against the Reference Local Date below.\n"
        "4. Return a clean Markdown table or numbered list in reply_markdown explaining the priority order.\n"
        f"Active Tasks (ID | Title | Due Date): {active_task_summary}"
    )
    history = conversation_history or []
    history_text = "\n".join(
        f"{message['role']}: {message['content']}" for message in history
    ) or "(none)"
    prompt = (
        f"Reference Local Date (YYYY-MM-DD): {ref.isoformat()}\n"
        f"Active Weekly Goals: {weekly_goals}\n"
        f"Existing Tasks Today: {existing_tasks}\n"
        f"Recent Conversation:\n{history_text}\n"
        f"New User Input: {user_text}"
    )
    generator = generate_fn or generate_structured
    res = generator(system, prompt, DailyPlanOutput, model)

    for task in res.prioritized_tasks:
        task.priority_rank = max(1, min(20, int(task.priority_rank or 1)))
        task.estimated_mins = max(5, min(480, int(task.estimated_mins or 45)))
        task.title = task.title.strip()
        task.rationale = task.rationale.strip()
    assign_task_dates(list(res.prioritized_tasks), user_text, ref)
    repo.save_tasks(
        [
            {
                "title": t.title,
                "priority_rank": t.priority_rank,
                "estimated_mins": t.estimated_mins,
                "rationale": t.rationale,
                "task_date": t.task_date,
            }
            for t in res.prioritized_tasks
            if t.title
        ],
        reference_date=ref,
    )
    return res
