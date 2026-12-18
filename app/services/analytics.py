"""Analytics aggregator for the on-demand Analyze view and explicit performance requests."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Dict, List

from app.core import dates
from app.core.constants import INTERVIEW_LEVEL_LABELS
from app.db import repository as repo


def _pct(numerator: float, denominator: float) -> float:
    if not denominator:
        return 0.0
    return round((numerator / denominator) * 100.0, 1)


def build_interview_analysis() -> Dict[str, Any]:
    logs = repo.get_interview_logs()
    total_turns = len(logs)
    if total_turns == 0:
        return {
            "has_data": False,
            "total_turns": 0,
            "sessions_count": 0,
            "average_score": 0.0,
            "average_score_pct": 0.0,
            "best_score": 0.0,
            "latest_score": 0.0,
            "trend": [],
            "section_scores": [],
            "sessions": [],
            "gaps": [],
            "gap_note": "No interview turns recorded yet. Complete an interview session to see score trends and gaps.",
        }

    scores = [int(log.get("score") or 0) for log in logs]
    average_score = round(sum(scores) / len(scores), 2)
    best_score = float(max(scores))
    latest_score = float(scores[-1])

    trend_buckets: Dict[str, List[int]] = defaultdict(list)
    session_buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    level_buckets: Dict[int, List[int]] = defaultdict(list)
    for log in logs:
        log_date = dates.local_date_from_timestamp(log.get("created_at"))
        if log_date is None:
            continue
        day_iso = log_date.isoformat()
        score = int(log.get("score") or 0)
        trend_buckets[day_iso].append(score)
        level = int(log.get("level") or 1)
        level_buckets[level].append(score)
        session_buckets[str(log.get("session_id") or "session")].append(log)

    trend: List[Dict[str, Any]] = []
    for day_iso in sorted(trend_buckets):
        day_scores = trend_buckets[day_iso]
        day = date.fromisoformat(day_iso)
        trend.append(
            {
                "date": day_iso,
                "label": day.strftime("%b %d"),
                "average_score": round(sum(day_scores) / len(day_scores), 2),
                "average_score_pct": round((sum(day_scores) / len(day_scores)) * 10.0, 1),
                "turns": len(day_scores),
            }
        )

    section_scores: List[Dict[str, Any]] = []
    for level in sorted(level_buckets):
        lvl_scores = level_buckets[level]
        avg = round(sum(lvl_scores) / len(lvl_scores), 2)
        section_scores.append(
            {
                "level": level,
                "section": INTERVIEW_LEVEL_LABELS.get(level, f"Level {level}"),
                "average_score": avg,
                "average_score_pct": round(avg * 10.0, 1),
                "turns": len(lvl_scores),
            }
        )

    sessions: List[Dict[str, Any]] = []
    for session_id, items in session_buckets.items():
        s_scores = [int(i.get("score") or 0) for i in items]
        last_timestamp = items[-1].get("created_at") or ""
        last_date = dates.local_date_from_timestamp(last_timestamp)
        sessions.append(
            {
                "session_id": session_id,
                "turns": len(items),
                "average_score": round(sum(s_scores) / len(s_scores), 2),
                "last_date": last_date.isoformat() if last_date else "",
            }
        )
    sessions.sort(key=lambda item: (item["last_date"], item["session_id"]), reverse=True)

    gaps: List[Dict[str, Any]] = []
    low_turns = sorted(
        [log for log in logs if int(log.get("score") or 0) <= 6],
        key=lambda log: (int(log.get("score") or 0), log.get("created_at") or ""),
    )
    for log in low_turns[:3]:
        feedback = str(log.get("feedback") or "").strip()
        suggestions = [
            line.strip(" -•\t")
            for line in str(log.get("cv_suggestions") or "").splitlines()
            if line.strip(" -•\t")
        ]
        is_communication = bool(
            re.search(
                r"communicat|concise|clarity|structur|rambl|vague|pace|delivery|confidence|articulat",
                feedback,
                re.I,
            )
        )
        gap_type = "communication" if is_communication else "skill"
        area = "Communication & structure" if is_communication else "Technical depth"
        recommendation = (
            suggestions[0][:240]
            if suggestions
            else (
                "Practice concise STAR-style answers with a clear conclusion first."
                if is_communication
                else "Review core concepts and support answers with concrete examples and metrics."
            )
        )
        log_date = dates.local_date_from_timestamp(log.get("created_at"))
        gaps.append(
            {
                "type": gap_type,
                "area": area,
                "turn_score": int(log.get("score") or 0),
                "level": int(log.get("level") or 1),
                "date": log_date.isoformat() if log_date else "",
                "evidence": feedback[:240] or "Low-scoring answer needs more depth.",
                "recommendation": recommendation,
            }
        )

    return {
        "has_data": True,
        "total_turns": total_turns,
        "sessions_count": len(session_buckets),
        "average_score": average_score,
        "average_score_pct": round(average_score * 10.0, 1),
        "best_score": best_score,
        "latest_score": latest_score,
        "trend": trend,
        "section_scores": section_scores,
        "sessions": sessions[:10],
        "gaps": gaps,
        "gap_note": (
            "No low-scoring turns (6/10 or below) identified yet."
            if not gaps
            else f"{len(gaps)} gap(s) identified from recent low-scoring answers."
        ),
    }


def build_task_analysis(reference_date: str | date | None = None) -> Dict[str, Any]:
    ref = dates.get_local_today(reference_date)
    records = repo.get_task_records()
    total_tasks = len(records)
    if total_tasks == 0:
        return {
            "has_data": False,
            "total_tasks": 0,
            "completed_tasks": 0,
            "pending_tasks": 0,
            "today_pending": 0,
            "overdue_count": 0,
            "completion_rate_pct": 0.0,
            "daily_consistency_pct": 0.0,
            "current_streak_days": 0,
            "daily_completion": [],
            "weekly_consistency": [],
            "overdue_tasks": [],
            "productivity_gaps": [],
            "gap_note": "No task data yet. Add tasks and complete them to see completion trends and productivity gaps.",
        }

    completed = [r for r in records if r.get("status") == "completed"]
    pending = [r for r in records if r.get("status") != "completed"]
    completion_rate = _pct(len(completed), total_tasks)

    ref_iso = ref.isoformat()
    today_pending = sum(1 for t in pending if t.get("task_date") == ref_iso)
    overdue = [
        t for t in pending
        if t.get("task_date") and str(t["task_date"]) < ref_iso
    ]
    overdue.sort(key=lambda t: (t.get("task_date") or "", int(t.get("priority_rank") or 99)))
    overdue_tasks: List[Dict[str, Any]] = []
    for task in overdue[:20]:
        task_day = dates.parse_iso_date(task.get("task_date"))
        days_overdue = (ref - task_day).days if task_day else 0
        overdue_tasks.append(
            {
                "id": task.get("id"),
                "title": task.get("title", ""),
                "task_date": task.get("task_date", ""),
                "priority_rank": task.get("priority_rank", 5),
                "estimated_mins": task.get("estimated_mins", 45),
                "days_overdue": days_overdue,
            }
        )

    # Daily completion chart (last 14 local calendar days, zero-filled).
    daily_rows: List[Dict[str, Any]] = []
    for offset in range(13, -1, -1):
        day = ref - timedelta(days=offset)
        day_iso = day.isoformat()
        day_records = [r for r in records if r.get("task_date") == day_iso]
        day_completed = sum(1 for r in day_records if r.get("status") == "completed")
        day_pending = len(day_records) - day_completed
        daily_rows.append(
            {
                "date": day_iso,
                "label": day.strftime("%b %d"),
                "completed": day_completed,
                "pending": day_pending,
                "total": len(day_records),
                "completion_rate_pct": _pct(day_completed, len(day_records)),
            }
        )

    # Weekly consistency (last 8 Monday–Sunday calendar weeks).
    weekly_rows: List[Dict[str, Any]] = []
    current_monday = dates.week_bounds(ref)[0]
    for week_offset in range(7, -1, -1):
        week_monday = current_monday - timedelta(days=7 * week_offset)
        week_sunday = week_monday + timedelta(days=6)
        week_records = [
            r for r in records
            if r.get("task_date") and week_monday.isoformat() <= str(r["task_date"]) <= week_sunday.isoformat()
        ]
        week_completed = sum(1 for r in week_records if r.get("status") == "completed")
        weekly_rows.append(
            {
                "week_start": week_monday.isoformat(),
                "week_end": week_sunday.isoformat(),
                "label": week_monday.strftime("%b %d"),
                "completed": week_completed,
                "pending": len(week_records) - week_completed,
                "total": len(week_records),
                "completion_rate_pct": _pct(week_completed, len(week_records)),
            }
        )

    completed_by_day = {row["date"]: row["completed"] for row in daily_rows}
    last_7_dates = [(ref - timedelta(days=offset)).isoformat() for offset in range(7)]
    active_days_last_7 = sum(1 for d in last_7_dates if completed_by_day.get(d, 0) > 0)
    daily_consistency = round((active_days_last_7 / 7.0) * 100.0, 1)

    streak = 0
    cursor = ref
    while True:
        ds = cursor.isoformat()
        if completed_by_day.get(ds, 0) <= 0:
            # Allow looking at all records beyond the 14-day window for streak start.
            any_completed = any(
                r.get("status") == "completed" and r.get("task_date") == ds for r in records
            )
            if not any_completed:
                break
        streak += 1
        cursor = cursor - timedelta(days=1)
        if streak > 365:
            break

    gaps: List[Dict[str, Any]] = []
    if overdue_tasks:
        gaps.append(
            {
                "area": "Overdue tasks",
                "severity": "high" if len(overdue_tasks) >= 3 else "medium",
                "detail": f"{len(overdue_tasks)} pending task(s) are past their scheduled date. Reschedule or complete them.",
            }
        )
    if completion_rate < 50.0 and total_tasks > 0:
        gaps.append(
            {
                "area": "Completion rate",
                "severity": "high" if completion_rate < 25.0 else "medium",
                "detail": f"Only {completion_rate}% of recorded tasks are completed.",
            }
        )
    if daily_consistency < 50.0:
        gaps.append(
            {
                "area": "Daily consistency",
                "severity": "medium",
                "detail": f"You completed tasks on {active_days_last_7} of the last 7 days ({daily_consistency}%).",
            }
        )
    if not completed:
        gaps.append(
            {
                "area": "Task follow-through",
                "severity": "high",
                "detail": "No tasks have been completed yet. Mark a task done in chat to start tracking momentum.",
            }
        )
    if today_pending >= 6:
        gaps.append(
            {
                "area": "Daily workload",
                "severity": "medium",
                "detail": f"{today_pending} pending tasks are scheduled for today. Consider prioritising the top 3.",
            }
        )

    return {
        "has_data": True,
        "total_tasks": total_tasks,
        "completed_tasks": len(completed),
        "pending_tasks": len(pending),
        "today_pending": today_pending,
        "overdue_count": len(overdue_tasks),
        "completion_rate_pct": completion_rate,
        "daily_consistency_pct": daily_consistency,
        "current_streak_days": streak,
        "daily_completion": daily_rows,
        "weekly_consistency": weekly_rows,
        "overdue_tasks": overdue_tasks,
        "productivity_gaps": gaps,
        "gap_note": (
            "No major productivity gaps detected from current task data."
            if not gaps
            else f"{len(gaps)} productivity gap(s) detected from your task history."
        ),
    }


def aggregate_analysis(reference_date: str | date | None = None) -> Dict[str, Any]:
    ref = dates.get_local_today(reference_date)
    return {
        "reference_date": ref.isoformat(),
        "interview": build_interview_analysis(),
        "task": build_task_analysis(ref),
    }


_PERFORMANCE_VERBS = r"(?:show|give|display|view|get|see|send|pull\s+up|check)"


def is_performance_request(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    lower = raw.lower()
    if re.match(r"^\s*(?:please\s+)?(?:add|create|schedule|plan|complete|mark|delete|remove|finish|undo|set|go|open)\b", lower):
        return False
    patterns = [
        rf"\b{_PERFORMANCE_VERBS}\b.*\b(?:results?|performance|scores?|feedback|reports?|analytics|metrics|evaluation|progress)\b",
        r"\bhow\s+(?:did|am|have)\s+i\b.*\b(?:do|doing|done|performed|perform|progress|been\s+doing)\b",
        r"\bhow(?:'s|\s+is)\s+my\s+(?:performance|progress|week|results?)\b",
        r"\bmy\s+(?:performance|results?|scores?|feedback|progress|report|weekly\s+report|weekly\s+progress|analytics|metrics)\b",
        r"\b(?:weekly|performance|progress|task|interview)\s+(?:\w+\s+){0,2}(?:report|audit|summary|review|analysis|results?|scores?|feedback|analytics|metrics)\b",
        r"\b(?:report|audit|summary|analysis)\b.*\b(?:my|weekly|performance|progress|tasks?|interview)\b",
        r"\banaly[sz]e\b.*\b(?:my|performance|progress|tasks?|interview|week|results?)\b",
    ]
    return any(re.search(pattern, lower) for pattern in patterns)


def build_performance_chat_response(reference_date: str | date | None = None) -> Dict[str, Any]:
    analysis = aggregate_analysis(reference_date)
    ref = dates.get_local_today(reference_date)
    task = analysis["task"]
    interview = analysis["interview"]

    if not task["has_data"] and not interview["has_data"]:
        message = (
            "No performance data yet, sir. Add and complete tasks or run an interview, "
            "then ask me to show your results."
        )
        return {
            "intent": "weekly_report",
            "reply_markdown": message,
            "voice_summary": "No performance data yet, sir.",
            "performance": analysis,
        }

    lines = [f"## Performance Snapshot — {dates.format_display_date(ref)}", ""]
    lines.append("### Task Analysis")
    if task["has_data"]:
        lines.extend(
            [
                f"- **Completion rate:** {task['completion_rate_pct']}% ({task['completed_tasks']}/{task['total_tasks']} tasks)",
                f"- **Pending today:** {task['today_pending']} | **Overdue:** {task['overdue_count']}",
                f"- **7-day consistency:** {task['daily_consistency_pct']}% ({task['current_streak_days']}-day streak)",
            ]
        )
    else:
        lines.append("- No task data yet.")

    lines.append("")
    lines.append("### Interview Analysis")
    if interview["has_data"]:
        lines.extend(
            [
                f"- **Average score:** {interview['average_score']}/10 across {interview['total_turns']} turn(s)",
                f"- **Sessions:** {interview['sessions_count']} | **Latest score:** {interview['latest_score']}/10",
            ]
        )
    else:
        lines.append("- No interview data yet.")

    gaps = task.get("productivity_gaps", []) + interview.get("gaps", [])
    if gaps:
        lines.append("")
        lines.append("### Focus Areas")
        for gap in gaps[:4]:
            detail = gap.get("detail") or gap.get("evidence") or ""
            label = gap.get("area") or gap.get("type") or "Gap"
            lines.append(f"- **{label}:** {detail}")

    reply = "\n".join(lines)
    task_part = (
        f"Task completion is {task['completion_rate_pct']} percent"
        if task["has_data"]
        else "No task data yet"
    )
    interview_part = (
        f"your average interview score is {interview['average_score']} out of 10"
        if interview["has_data"]
        else "no interview data yet"
    )
    voice = f"{task_part}, and {interview_part}, sir."
    return {
        "intent": "weekly_report",
        "reply_markdown": reply,
        "voice_summary": voice,
        "performance": analysis,
    }
