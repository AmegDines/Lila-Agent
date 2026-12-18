"""Time-aware English startup greeting for Lila ("wish and speak" on open)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional


def greeting_salutation(hour: int) -> str:
    """Return an English time-of-day salutation for a local 24-hour clock hour."""
    hour = int(hour) % 24
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


def time_of_day(hour: int) -> str:
    """Return the coarse time-of-day label for a local 24-hour clock hour."""
    hour = int(hour) % 24
    if hour < 12:
        return "morning"
    if hour < 17:
        return "afternoon"
    return "evening"


def build_startup_greeting(
    active_task_count: int = 0,
    now: Optional[datetime] = None,
    hour: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the startup greeting text and metadata.

    ``hour`` (the browser's local system hour) takes precedence when supplied;
    otherwise the server's local system clock is used. The active task count is
    mentioned cleanly without dumping analytics or performance reports.
    """
    resolved_hour = int(hour) % 24 if hour is not None else (now or datetime.now()).hour
    salutation = greeting_salutation(resolved_hour)
    count = max(0, int(active_task_count or 0))

    if count == 1:
        task_note = "You have 1 active task for today. "
    elif count > 1:
        task_note = f"You have {count} active tasks for today. "
    else:
        task_note = ""

    greeting = f"{salutation}! I'm ready. {task_note}What would you like to work on today?"
    return {
        "salutation": salutation,
        "time_of_day": time_of_day(resolved_hour),
        "greeting": greeting,
        "spoken_text": greeting,
        "active_task_count": count,
    }
