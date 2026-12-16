import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from app.core.config import DB_PATH


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def get_conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db():
    conn = get_conn()
    conn.executescript("""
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
            rationale TEXT,
            status TEXT CHECK(status IN ('pending', 'completed')) DEFAULT 'pending',
            created_at TEXT NOT NULL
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
    """)
    conn.commit()
    conn.close()


def save_weekly_goal(goal_text: str, target_hours: float = 5.0):
    conn = get_conn()
    now = _utc_now()
    today = now.date()
    week_start = (today - timedelta(days=today.weekday())).isoformat()
    conn.execute(
        "INSERT INTO weekly_goals (week_start, goal_text, target_hours, created_at) VALUES (?, ?, ?, ?)",
        (week_start, goal_text, target_hours, now.isoformat()),
    )
    conn.commit()
    conn.close()


def get_active_weekly_goals() -> List[Dict[str, Any]]:
    conn = get_conn()
    today = _utc_now().date()
    week_start = (today - timedelta(days=today.weekday())).isoformat()
    rows = conn.execute(
        "SELECT * FROM weekly_goals WHERE week_start = ? ORDER BY id DESC", (week_start,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_weekly_goal(goal_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM weekly_goals WHERE id = ?", (goal_id,))
    conn.commit()
    conn.close()


def save_tasks(tasks: List[Dict[str, Any]]):
    conn = get_conn()
    now = _utc_now()
    today_str = now.date().isoformat()
    now_str = now.isoformat()
    for t in tasks:
        conn.execute(
            """INSERT INTO daily_tasks
               (task_date, title, priority_rank, estimated_mins, rationale, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (
                today_str,
                t["title"],
                int(t["priority_rank"]),
                int(t.get("estimated_mins", 45)),
                t.get("rationale", ""),
                now_str,
            ),
        )
    conn.commit()
    conn.close()


def get_today_tasks() -> List[Dict[str, Any]]:
    conn = get_conn()
    today_str = _utc_now().date().isoformat()
    rows = conn.execute(
        "SELECT * FROM daily_tasks WHERE task_date = ? ORDER BY priority_rank ASC, id ASC",
        (today_str,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def toggle_task_status(task_id: int, completed: bool):
    conn = get_conn()
    status = "completed" if completed else "pending"
    conn.execute("UPDATE daily_tasks SET status = ? WHERE id = ?", (status, task_id))
    conn.commit()
    conn.close()


def delete_task(task_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM daily_tasks WHERE id = ?", (task_id,))
    conn.commit()
    conn.close()


def save_interview_turn(
    session_id: str,
    cv_filename: str,
    jd_summary: str,
    level: int,
    question: str,
    user_answer: str,
    score: int,
    feedback: str,
    cv_suggestions: str,
):
    conn = get_conn()
    conn.execute(
        """INSERT INTO interview_logs
           (session_id, cv_filename, jd_summary, level, question, user_answer, score, feedback, cv_suggestions, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            session_id,
            cv_filename,
            jd_summary,
            level,
            question,
            user_answer,
            score,
            feedback,
            cv_suggestions,
            _utc_now().isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def get_7day_analytics() -> Dict[str, Any]:
    conn = get_conn()
    cutoff = (_utc_now().date() - timedelta(days=7)).isoformat()
    tasks = conn.execute("SELECT * FROM daily_tasks WHERE task_date >= ?", (cutoff,)).fetchall()
    interviews = conn.execute("SELECT * FROM interview_logs WHERE created_at >= ?", (cutoff,)).fetchall()
    conn.close()
    return {"tasks": [dict(t) for t in tasks], "interviews": [dict(i) for i in interviews]}
