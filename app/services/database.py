"""Compatibility facade for the repository layer.

All SQL lives in :mod:`app.db.repository`; this module keeps the historic
``app.services.database`` import path working for existing callers/tests.
"""

from app.db.connection import db_session, get_conn
from app.db.migrations import init_db, run_migrations
from app.db.repository import (  # noqa: F401
    clear_session_state,
    complete_matching_task,
    complete_task,
    delete_task,
    delete_weekly_goal,
    get_7day_analytics,
    get_active_weekly_goals,
    get_all_active_tasks,
    get_completed_tasks,
    get_interview_logs,
    get_last_completed,
    get_session_state,
    get_task_by_id,
    get_task_records,
    get_tasks_for_date,
    get_tasks_in_range,
    get_today_tasks,
    save_interview_turn,
    save_tasks,
    save_weekly_goal,
    set_session_state,
    toggle_task_status,
    undo_last_completed,
)

__all__ = [
    "clear_session_state",
    "complete_matching_task",
    "complete_task",
    "db_session",
    "delete_task",
    "delete_weekly_goal",
    "get_7day_analytics",
    "get_active_weekly_goals",
    "get_all_active_tasks",
    "get_completed_tasks",
    "get_conn",
    "get_interview_logs",
    "get_last_completed",
    "get_session_state",
    "get_task_by_id",
    "get_task_records",
    "get_tasks_for_date",
    "get_tasks_in_range",
    "get_today_tasks",
    "init_db",
    "run_migrations",
    "save_interview_turn",
    "save_tasks",
    "save_weekly_goal",
    "set_session_state",
    "toggle_task_status",
    "undo_last_completed",
]
