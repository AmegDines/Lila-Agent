"""Repository layer: all SQLite reads and writes live here."""

from __future__ import annotations

import re
import sqlite3
import logging
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional

from app.core import dates
from app.core.constants import DEFAULT_ESTIMATED_MINS
from app.db.connection import db_session

logger = logging.getLogger(__name__)

_STOPWORDS = {
    "the", "a", "an", "to", "of", "for", "on", "in", "at", "and", "or", "my",
    "task", "tasks", "please", "finish", "complete", "completed", "done", "mark",
    "as", "with", "i", "have", "ive", "i've", "it", "this", "that",
}


def _row_to_dict(row: sqlite3.Row | None) -> Optional[Dict[str, Any]]:
    return dict(row) if row is not None else None


def _rows_to_dicts(rows: Iterable[sqlite3.Row]) -> List[Dict[str, Any]]:
    return [dict(row) for row in rows]


def _iso_range(start_date: str | date | None, end_date: str | date | None):
    start = dates.parse_iso_date(start_date)
    end = dates.parse_iso_date(end_date)
    return (start.isoformat() if start else None, end.isoformat() if end else None)


# ---------------------------------------------------------------------------
# Weekly goals
# ---------------------------------------------------------------------------

def save_weekly_goal(goal_text: str, target_hours: float = 5.0, today=None) -> int:
    week_start = dates.week_bounds(today)[0].isoformat()
    with db_session() as conn:
        cur = conn.execute(
            "INSERT INTO weekly_goals (week_start, goal_text, target_hours, created_at) VALUES (?, ?, ?, ?)",
            (week_start, goal_text, float(target_hours), dates.local_now_iso()),
        )
        return int(cur.lastrowid)


def get_active_weekly_goals(today=None) -> List[Dict[str, Any]]:
    week_start = dates.week_bounds(today)[0].isoformat()
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM weekly_goals WHERE week_start = ? ORDER BY id DESC",
            (week_start,),
        ).fetchall()
    return _rows_to_dicts(rows)


def delete_weekly_goal(goal_id: int) -> None:
    with db_session() as conn:
        conn.execute("DELETE FROM weekly_goals WHERE id = ?", (goal_id,))
        conn.commit()


# ---------------------------------------------------------------------------
# Active tasks (daily_tasks)
# ---------------------------------------------------------------------------

def save_tasks(
    tasks: List[Dict[str, Any]],
    task_date: str | date | None = None,
    reference_date=None,
) -> List[Dict[str, Any]]:
    """Insert active tasks, upserting exact normalized title + date duplicates.

    Duplicate active rows (same normalized title on the same local task date)
    reuse the existing row instead of appending another task. Everything is
    committed atomically by ``db_session`` when the block exits.
    """
    saved_ids: List[int] = []
    now_iso = dates.local_now_iso()
    with db_session() as conn:
        # Serialize duplicate checks/upserts so concurrent requests cannot both
        # insert the same normalized title + task_date.
        conn.execute("BEGIN IMMEDIATE")
        for task in tasks:
            raw_date = task.get("task_date") or task_date
            date_str = dates.resolve_task_date(raw_date, "", reference_date)
            title = str(task.get("title", "")).strip()
            if not title:
                continue
            normalized_title = _normalize(title)
            priority_rank = int(task.get("priority_rank", 5))
            estimated_mins = int(task.get("estimated_mins") or DEFAULT_ESTIMATED_MINS)
            rationale = str(task.get("rationale") or "")
            existing = None
            active_rows = conn.execute(
                "SELECT DISTINCT * FROM daily_tasks WHERE task_date = ? AND status = 'pending'",
                (date_str,),
            ).fetchall()
            for candidate in active_rows:
                if _normalize(candidate["title"]) == normalized_title:
                    existing = candidate
                    break
            if existing is not None:
                conn.execute(
                    """UPDATE daily_tasks
                       SET title = ?, priority_rank = ?, estimated_mins = ?,
                           rationale = ?, updated_at = ?
                       WHERE id = ?""",
                    (
                        title,
                        priority_rank,
                        estimated_mins,
                        rationale,
                        now_iso,
                        int(existing["id"]),
                    ),
                )
                task_id = int(existing["id"])
            else:
                cur = conn.execute(
                    """INSERT INTO daily_tasks
                       (task_date, title, priority_rank, estimated_mins, rationale, status,
                        created_at, completed_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL, ?)""",
                    (
                        date_str,
                        title,
                        priority_rank,
                        estimated_mins,
                        rationale,
                        now_iso,
                        now_iso,
                    ),
                )
                task_id = int(cur.lastrowid)
            if task_id not in saved_ids:
                saved_ids.append(task_id)
        rows = []
        for task_id in saved_ids:
            row = conn.execute("SELECT * FROM daily_tasks WHERE id = ?", (task_id,)).fetchone()
            if row:
                rows.append(dict(row))
        conn.commit()
    return rows


def get_tasks_in_range(
    start_date: str | date | None,
    end_date: str | date | None,
) -> List[Dict[str, Any]]:
    start_iso, end_iso = _iso_range(start_date, end_date)
    query = "SELECT DISTINCT * FROM daily_tasks WHERE status = 'pending'"
    params: List[Any] = []
    if start_iso:
        query += " AND task_date >= ?"
        params.append(start_iso)
    if end_iso:
        query += " AND task_date <= ?"
        params.append(end_iso)
    query += " ORDER BY task_date ASC, priority_rank ASC, id ASC"
    with db_session() as conn:
        rows = conn.execute(query, params).fetchall()
    return _dedupe_active_tasks(_rows_to_dicts(rows))


def get_tasks_for_date(task_date: str | date) -> List[Dict[str, Any]]:
    day = dates.get_local_today(task_date).isoformat()
    return get_tasks_in_range(day, day)


def get_today_tasks(today=None) -> List[Dict[str, Any]]:
    return get_tasks_for_date(dates.today_iso(today))


def get_all_active_tasks() -> List[Dict[str, Any]]:
    return get_tasks_in_range(None, None)


def get_chat_active_tasks() -> List[Dict[str, Any]]:
    """Return active tasks for chat context, including legacy pending rows."""
    with db_session() as conn:
        rows = conn.execute(
            """SELECT DISTINCT * FROM daily_tasks
               WHERE status IN ('active', 'pending')
               ORDER BY task_date ASC, priority_rank ASC, id ASC"""
        ).fetchall()
    return _dedupe_active_tasks(_rows_to_dicts(rows))


def save_chat_turn(session_id: str, user_content: str, assistant_content: str) -> None:
    """Persist both sides of a chat turn atomically."""
    created_at = dates.local_now_iso()
    with db_session() as conn:
        conn.executemany(
            """INSERT INTO chat_messages (session_id, role, content, created_at)
               VALUES (?, ?, ?, ?)""",
            (
                (session_id, "user", user_content, created_at),
                (session_id, "assistant", assistant_content, created_at),
            ),
        )


def get_chat_history(session_id: str, limit: int = 8) -> List[Dict[str, Any]]:
    """Load the most recent messages in chronological order."""
    with db_session() as conn:
        rows = conn.execute(
            """SELECT role, content, session_id, created_at
               FROM chat_messages
               WHERE session_id = ?
               ORDER BY created_at DESC, id DESC
               LIMIT ?""",
            (session_id, max(0, int(limit))),
        ).fetchall()
    return _rows_to_dicts(reversed(rows))


def get_task_by_id(task_id: int) -> Optional[Dict[str, Any]]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM daily_tasks WHERE id = ?", (task_id,)).fetchone()
    return _row_to_dict(row)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())).strip()


def _dedupe_active_tasks(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse legacy duplicate active rows by normalized title + task date.

    Rows arrive ordered by task_date, priority_rank, id, so the best-ranked
    active row is kept and later identical duplicates are hidden.
    """
    seen: set[tuple[str, str]] = set()
    unique: List[Dict[str, Any]] = []
    for row in rows:
        key = (row.get("task_date") or "", _normalize(row.get("title") or ""))
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return unique


def _tokens(text: str) -> List[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if len(w) > 1 and w not in _STOPWORDS]


def _select_task(
    tasks: List[Dict[str, Any]],
    query: str | None,
    task_id: int | None,
    reference_date=None,
) -> Optional[Dict[str, Any]]:
    if not tasks:
        return None
    if task_id is not None:
        for task in tasks:
            if int(task["id"]) == int(task_id):
                return task
        return None

    if query:
        q_norm = _normalize(query)
        numeric = re.fullmatch(r"(?:task\s*)?#?(\d+)", q_norm)
        if numeric:
            wanted = int(numeric.group(1))
            for task in tasks:
                if int(task["id"]) == wanted:
                    return task
        if not q_norm:
            return _default_active_task(tasks, reference_date)

        # Exact normalized title match first.
        for task in tasks:
            if _normalize(task["title"]) == q_norm:
                return task

        # Substring match; prefer the closest title length.
        substring_hits = [
            task for task in tasks
            if q_norm in _normalize(task["title"]) or _normalize(task["title"]) in q_norm
        ]
        if substring_hits:
            return max(substring_hits, key=lambda t: len(_normalize(t["title"])))

        # Token-overlap fuzzy match.
        q_tokens = set(_tokens(query))
        best: Optional[Dict[str, Any]] = None
        best_score = 0.0
        for task in tasks:
            t_tokens = set(_tokens(task["title"]))
            if not q_tokens or not t_tokens:
                continue
            shared = len(q_tokens & t_tokens)
            if shared == 0:
                continue
            score = shared / max(1, len(q_tokens))
            if score > best_score:
                best_score = score
                best = task
        if best is not None and best_score >= 0.34:
            return best
        return None

    return _default_active_task(tasks, reference_date)


def _default_active_task(tasks: List[Dict[str, Any]], reference_date=None) -> Dict[str, Any]:
    ref_iso = dates.today_iso(reference_date)

    def sort_key(task: Dict[str, Any]):
        return (
            0 if task.get("task_date") == ref_iso else 1,
            task.get("task_date") or "",
            int(task.get("priority_rank") or 99),
            int(task.get("id") or 0),
        )

    return sorted(tasks, key=sort_key)[0]


def complete_task(task_id: int, completed_at: str | None = None) -> Optional[Dict[str, Any]]:
    """Move an active task into completed_tasks atomically (lossless archive)."""
    completed_iso = completed_at or dates.local_now_iso()
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM daily_tasks WHERE id = ? AND status = 'pending'",
            (task_id,),
        ).fetchone()
        if row is None:
            return None
        task = dict(row)
        cur = conn.execute(
            """INSERT INTO completed_tasks
               (original_task_id, task_date, title, priority_rank, estimated_mins,
                rationale, created_at, completed_at, undone_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
            (
                task["id"],
                task["task_date"],
                task["title"],
                task["priority_rank"],
                task.get("estimated_mins") or DEFAULT_ESTIMATED_MINS,
                task.get("rationale") or "",
                task["created_at"],
                completed_iso,
            ),
        )
        archive_id = int(cur.lastrowid)
        conn.execute("DELETE FROM daily_tasks WHERE id = ?", (task_id,))
        archived = conn.execute("SELECT * FROM completed_tasks WHERE id = ?", (archive_id,)).fetchone()
        conn.commit()
    result = _row_to_dict(archived)
    # Present the original active-task identity to API consumers, keeping the
    # archive row id separately for undo bookkeeping.
    result["archive_id"] = archive_id
    result["id"] = int(task_id)
    result["original_task_id"] = int(task_id)
    return result


def complete_matching_task(
    query: str | None = None,
    task_id: int | None = None,
    reference_date=None,
) -> Optional[Dict[str, Any]]:
    tasks = get_all_active_tasks()
    selected = _select_task(tasks, query, task_id, reference_date)
    if selected is None:
        return None
    return complete_task(int(selected["id"]))


def undo_last_completed() -> Optional[Dict[str, Any]]:
    """Restore the most recently completed task with identical metadata."""
    now_iso = dates.local_now_iso()
    with db_session() as conn:
        archived = conn.execute(
            """SELECT * FROM completed_tasks
               WHERE undone_at IS NULL
               ORDER BY completed_at DESC, id DESC LIMIT 1"""
        ).fetchone()
        if archived is None:
            return None
        item = dict(archived)
        original_id = int(item["original_task_id"])
        existing = conn.execute("SELECT id FROM daily_tasks WHERE id = ?", (original_id,)).fetchone()
        if existing is None:
            conn.execute(
                """INSERT INTO daily_tasks
                   (id, task_date, title, priority_rank, estimated_mins, rationale,
                    status, created_at, completed_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, NULL, ?)""",
                (
                    original_id,
                    item["task_date"],
                    item["title"],
                    item["priority_rank"],
                    item["estimated_mins"],
                    item.get("rationale") or "",
                    item["created_at"],
                    now_iso,
                ),
            )
            restored_id = original_id
        else:
            cur = conn.execute(
                """INSERT INTO daily_tasks
                   (task_date, title, priority_rank, estimated_mins, rationale,
                    status, created_at, completed_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL, ?)""",
                (
                    item["task_date"],
                    item["title"],
                    item["priority_rank"],
                    item["estimated_mins"],
                    item.get("rationale") or "",
                    item["created_at"],
                    now_iso,
                ),
            )
            restored_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE completed_tasks SET undone_at = ? WHERE id = ?",
            (now_iso, item["id"]),
        )
        restored = conn.execute("SELECT * FROM daily_tasks WHERE id = ?", (restored_id,)).fetchone()
        conn.commit()
    result = dict(restored)
    result["archive_id"] = item["id"]
    return result


def get_completed_tasks(
    start_date: str | date | None = None,
    end_date: str | date | None = None,
    include_undone: bool = False,
) -> List[Dict[str, Any]]:
    start_iso, end_iso = _iso_range(start_date, end_date)
    query = "SELECT * FROM completed_tasks WHERE 1 = 1"
    params: List[Any] = []
    if not include_undone:
        query += " AND undone_at IS NULL"
    if start_iso:
        query += " AND task_date >= ?"
        params.append(start_iso)
    if end_iso:
        query += " AND task_date <= ?"
        params.append(end_iso)
    query += " ORDER BY completed_at DESC, id DESC"
    with db_session() as conn:
        rows = conn.execute(query, params).fetchall()
    return _rows_to_dicts(rows)


def get_last_completed() -> Optional[Dict[str, Any]]:
    rows = get_completed_tasks()
    return rows[0] if rows else None


def toggle_task_status(task_id: int, completed: bool, reference_date=None):
    if completed:
        return complete_task(task_id)
    with db_session() as conn:
        conn.execute(
            "UPDATE daily_tasks SET status = 'pending', updated_at = ? WHERE id = ?",
            (dates.local_now_iso(), task_id),
        )
        row = conn.execute("SELECT * FROM daily_tasks WHERE id = ?", (task_id,)).fetchone()
        conn.commit()
    return _row_to_dict(row)


def delete_task(task_id: int) -> int:
    with db_session() as conn:
        cursor = conn.execute("DELETE FROM daily_tasks WHERE id = ?", (task_id,))
        logger.info("SQLite DELETE task id=%d rowcount=%d", task_id, cursor.rowcount)
        conn.commit()
        return cursor.rowcount


def get_task_records(
    start_date: str | date | None = None,
    end_date: str | date | None = None,
) -> List[Dict[str, Any]]:
    """Combined active + completed (not undone) task records for analytics."""
    start_iso, end_iso = _iso_range(start_date, end_date)
    with db_session() as conn:
        active_rows = conn.execute(
            "SELECT DISTINCT * FROM daily_tasks WHERE status = 'pending'"
        ).fetchall()
        completed_rows = conn.execute(
            "SELECT * FROM completed_tasks WHERE undone_at IS NULL"
        ).fetchall()

    records: List[Dict[str, Any]] = []
    active_records: List[Dict[str, Any]] = []
    for row in active_rows:
        item = dict(row)
        if start_iso and item["task_date"] < start_iso:
            continue
        if end_iso and item["task_date"] > end_iso:
            continue
        item["status"] = "pending"
        item["completed_at"] = None
        active_records.append(item)
    active_records.sort(key=lambda t: (t.get("task_date") or "", int(t.get("priority_rank") or 99), int(t.get("id") or 0)))
    records.extend(_dedupe_active_tasks(active_records))

    for row in completed_rows:
        item = dict(row)
        if start_iso and item["task_date"] < start_iso:
            continue
        if end_iso and item["task_date"] > end_iso:
            continue
        item["archive_id"] = item["id"]
        item["id"] = item["original_task_id"]
        item["status"] = "completed"
        records.append(item)

    records.sort(key=lambda t: (t.get("task_date") or "", int(t.get("priority_rank") or 99), int(t.get("id") or 0)))
    return records


# ---------------------------------------------------------------------------
# Interview logs
# ---------------------------------------------------------------------------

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
) -> int:
    with db_session() as conn:
        cur = conn.execute(
            """INSERT INTO interview_logs
               (session_id, cv_filename, jd_summary, level, question, user_answer,
                score, feedback, cv_suggestions, created_at)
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
                dates.local_now_iso(),
            ),
        )
        return int(cur.lastrowid)


def get_interview_logs() -> List[Dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM interview_logs ORDER BY created_at ASC, id ASC").fetchall()
    return _rows_to_dicts(rows)


def get_7day_analytics(reference_date=None) -> Dict[str, Any]:
    ref = dates.get_local_today(reference_date)
    cutoff = ref - timedelta(days=6)
    tasks = get_task_records(cutoff, ref)
    logs = []
    for item in get_interview_logs():
        log_date = dates.local_date_from_timestamp(item.get("created_at"))
        if log_date is not None and cutoff <= log_date <= ref:
            logs.append(item)
    return {"tasks": tasks, "interviews": logs, "reference_date": ref.isoformat()}


# ---------------------------------------------------------------------------
# Session state (pending plan prompt etc.)
# ---------------------------------------------------------------------------

def get_session_state(session_id: str, key: str) -> Optional[str]:
    with db_session() as conn:
        row = conn.execute(
            "SELECT state_value FROM session_state WHERE session_id = ? AND state_key = ?",
            (session_id, key),
        ).fetchone()
    return row["state_value"] if row else None


def set_session_state(session_id: str, key: str, value: str) -> None:
    with db_session() as conn:
        conn.execute(
            """INSERT INTO session_state (session_id, state_key, state_value, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(session_id, state_key)
               DO UPDATE SET state_value = excluded.state_value, updated_at = excluded.updated_at""",
            (session_id, key, value, dates.local_now_iso()),
        )


def clear_session_state(session_id: str, key: str) -> None:
    with db_session() as conn:
        conn.execute(
            "DELETE FROM session_state WHERE session_id = ? AND state_key = ?",
            (session_id, key),
        )
