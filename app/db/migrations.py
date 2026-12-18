"""Safe, idempotent SQLite migrations for the sandbox database."""

from __future__ import annotations

import logging
import sqlite3

from app.db.connection import db_session, get_conn

logger = logging.getLogger(__name__)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    if column not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        logger.info("Applied migration: added %s.%s", table, column)


def _migrate_legacy_completed_tasks(conn: sqlite3.Connection) -> None:
    """Move legacy status='completed' rows into the lossless archive table."""
    rows = conn.execute("SELECT * FROM daily_tasks WHERE status = 'completed'").fetchall()
    if not rows:
        return
    columns = _table_columns(conn, "daily_tasks")
    for row in rows:
        data = dict(row)
        already = conn.execute(
            "SELECT 1 FROM completed_tasks WHERE original_task_id = ? AND undone_at IS NULL",
            (data["id"],),
        ).fetchone()
        if not already:
            completed_at = data.get("completed_at") if "completed_at" in columns else None
            conn.execute(
                """INSERT INTO completed_tasks
                   (original_task_id, task_date, title, priority_rank, estimated_mins,
                    rationale, created_at, completed_at, undone_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                (
                    data["id"],
                    data["task_date"],
                    data["title"],
                    data["priority_rank"],
                    data.get("estimated_mins") or 45,
                    data.get("rationale") or "",
                    data["created_at"],
                    completed_at or data["created_at"],
                ),
            )
        conn.execute("DELETE FROM daily_tasks WHERE id = ?", (data["id"],))
    logger.info("Archived %d legacy completed task(s) safely.", len(rows))


def run_migrations() -> None:
    """Create missing tables and apply additive ALTER TABLE migrations."""
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS weekly_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                week_start TEXT NOT NULL,
                goal_text TEXT NOT NULL,
                target_hours REAL DEFAULT 5.0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_date TEXT NOT NULL,
                title TEXT NOT NULL,
                priority_rank INTEGER NOT NULL,
                estimated_mins INTEGER DEFAULT 45,
                rationale TEXT DEFAULT '',
                status TEXT CHECK(status IN ('pending', 'completed')) DEFAULT 'pending',
                created_at TEXT NOT NULL,
                completed_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS completed_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                original_task_id INTEGER NOT NULL,
                task_date TEXT NOT NULL,
                title TEXT NOT NULL,
                priority_rank INTEGER NOT NULL,
                estimated_mins INTEGER NOT NULL DEFAULT 45,
                rationale TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                undone_at TEXT
            );

            CREATE TABLE IF NOT EXISTS interview_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                cv_filename TEXT NOT NULL,
                jd_summary TEXT NOT NULL,
                level INTEGER NOT NULL,
                question TEXT NOT NULL,
                user_answer TEXT NOT NULL,
                score INTEGER NOT NULL,
                feedback TEXT NOT NULL,
                cv_suggestions TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS session_state (
                session_id TEXT NOT NULL,
                state_key TEXT NOT NULL,
                state_value TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (session_id, state_key)
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )

        # Additive migrations keep pre-existing databases intact.
        _ensure_column(conn, "daily_tasks", "completed_at", "TEXT")
        _ensure_column(conn, "daily_tasks", "updated_at", "TEXT")
        _ensure_column(conn, "weekly_goals", "target_hours", "REAL DEFAULT 5.0")

        _migrate_legacy_completed_tasks(conn)

        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_daily_tasks_date
                ON daily_tasks(task_date);
            CREATE INDEX IF NOT EXISTS idx_completed_tasks_date
                ON completed_tasks(task_date);
            CREATE INDEX IF NOT EXISTS idx_completed_tasks_completed_at
                ON completed_tasks(completed_at);
            CREATE INDEX IF NOT EXISTS idx_interview_logs_created_at
                ON interview_logs(created_at);
            CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created_at
                ON chat_messages(session_id, created_at, id);
            """
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    run_migrations()


def db_healthcheck() -> bool:
    try:
        with db_session() as conn:
            conn.execute("SELECT 1").fetchone()
        return True
    except Exception:
        return False
