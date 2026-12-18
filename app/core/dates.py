"""Timezone-safe date utilities shared by all backend services.

All persisted task dates use the local calendar date formatted as ``YYYY-MM-DD``.
The frontend sends its own local date via the ``X-Client-Date`` header (or an
explicit request field) so the UI, SQLite rows, plan retrieval, and analytics
always agree on the same calendar day, even when Docker runs in UTC.
"""

from __future__ import annotations

import calendar
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

WEEKDAY_MAP = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}

_MONTH_RE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_WEEKDAY_RE = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)"


def _resolve_timezone():
    tz_name = (os.getenv("APP_TIMEZONE") or "").strip()
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            pass
    # System local timezone (honours the host / container TZ setting).
    return datetime.now().astimezone().tzinfo


LOCAL_TZ = _resolve_timezone()


def refresh_timezone() -> None:
    """Re-resolve the local timezone (useful for tests or runtime env changes)."""
    global LOCAL_TZ
    LOCAL_TZ = _resolve_timezone()


def local_now(reference: datetime | None = None) -> datetime:
    if reference is not None:
        if reference.tzinfo is None:
            return reference.replace(tzinfo=LOCAL_TZ)
        return reference.astimezone(LOCAL_TZ)
    return datetime.now(LOCAL_TZ)


def local_now_iso(reference: datetime | None = None) -> str:
    return local_now(reference).isoformat(timespec="seconds")


def parse_iso_date(value: str | date | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    if ISO_DATE_RE.match(text[:10]):
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def get_local_today(reference: str | date | datetime | None = None) -> date:
    """Return the local calendar date, optionally using a validated client date."""
    parsed = parse_iso_date(reference)
    if parsed is not None:
        return parsed
    return local_now().date()


def today_iso(reference: str | date | datetime | None = None) -> str:
    return get_local_today(reference).isoformat()


def local_date_from_timestamp(timestamp: str | None) -> date | None:
    if not timestamp:
        return None
    try:
        dt = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    except ValueError:
        parsed = parse_iso_date(str(timestamp))
        return parsed
    if dt.tzinfo is None:
        return dt.date()
    return dt.astimezone(LOCAL_TZ).date()


def week_bounds(reference: str | date | None = None) -> tuple[date, date]:
    """Monday–Sunday bounds for the calendar week containing reference."""
    ref = get_local_today(reference)
    monday = ref - timedelta(days=ref.weekday())
    return monday, monday + timedelta(days=6)


def month_bounds(reference: str | date | None = None) -> tuple[date, date]:
    ref = get_local_today(reference)
    last_day = calendar.monthrange(ref.year, ref.month)[1]
    return date(ref.year, ref.month, 1), date(ref.year, ref.month, last_day)


def add_days(reference: str | date | None, days: int) -> date:
    return get_local_today(reference) + timedelta(days=days)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _infer_year(month: int, day: int, ref: date, explicit_year: int | None) -> date | None:
    if explicit_year is not None:
        if explicit_year < 100:
            explicit_year += 2000
        return _safe_date(explicit_year, month, day)
    candidate = _safe_date(ref.year, month, day)
    if candidate is None:
        return None
    # A month that has already passed belongs to next year; dates earlier in the
    # current month stay in the current year (useful for historical lookups).
    if candidate < ref and month != ref.month:
        candidate = _safe_date(ref.year + 1, month, day)
    return candidate


@dataclass(frozen=True)
class DateMention:
    start: int
    end: int
    value: date
    text: str
    kind: str
    has_prefix: bool = False


def _collect_mentions(text: str, ref: date) -> list[DateMention]:
    mentions: list[DateMention] = []

    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", text):
        d = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if d:
            mentions.append(DateMention(m.start(), m.end(), d, m.group(0), "iso"))

    for m in re.finditer(r"\b(today|tomorrow|yesterday)(?:'s)?\b", text, re.I):
        word = m.group(1).lower()
        offset = {"today": 0, "tomorrow": 1, "yesterday": -1}[word]
        mentions.append(
            DateMention(m.start(), m.end(), ref + timedelta(days=offset), m.group(0), "relative")
        )

    month_day = re.compile(
        rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(\d{{4}}))?\b", re.I
    )
    for m in month_day.finditer(text):
        month = MONTH_MAP.get(m.group(1).lower().rstrip("."))
        if not month:
            continue
        year = int(m.group(3)) if m.group(3) else None
        d = _infer_year(month, int(m.group(2)), ref, year)
        if d:
            mentions.append(DateMention(m.start(), m.end(), d, m.group(0), "month_day"))

    day_month = re.compile(
        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_RE})\.?(?:,?\s*(\d{{4}}))?\b", re.I
    )
    for m in day_month.finditer(text):
        month = MONTH_MAP.get(m.group(2).lower().rstrip("."))
        if not month:
            continue
        year = int(m.group(3)) if m.group(3) else None
        d = _infer_year(month, int(m.group(1)), ref, year)
        if d:
            mentions.append(DateMention(m.start(), m.end(), d, m.group(0), "day_month"))

    slash = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?!\d)")
    for m in slash.finditer(text):
        month, day = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else None
        d = _infer_year(month, day, ref, year)
        if d:
            mentions.append(DateMention(m.start(), m.end(), d, m.group(0), "slash"))

    weekday = re.compile(rf"\b(?:(next|this|coming)\s+)?({_WEEKDAY_RE})\b", re.I)
    for m in weekday.finditer(text):
        prefix = (m.group(1) or "").lower()
        target = WEEKDAY_MAP.get(m.group(2).lower())
        if target is None:
            continue
        if prefix == "this":
            monday = ref - timedelta(days=ref.weekday())
            d = monday + timedelta(days=target)
        elif prefix in ("next", "coming"):
            delta = (target - ref.weekday()) % 7
            if delta == 0:
                delta = 7
            d = ref + timedelta(days=delta)
        else:
            delta = (target - ref.weekday()) % 7
            d = ref + timedelta(days=delta)
        mentions.append(
            DateMention(m.start(), m.end(), d, m.group(0), "weekday", has_prefix=bool(prefix))
        )

    return _dedupe_mentions(mentions)


def _dedupe_mentions(mentions: Iterable[DateMention]) -> list[DateMention]:
    ordered = sorted(mentions, key=lambda item: (item.start, -(item.end - item.start)))
    result: list[DateMention] = []
    for item in ordered:
        if any(not (item.end <= other.start or item.start >= other.end) for other in result):
            continue
        # If an explicit/relative date is present, bare weekday words like
        # "Monday, Dec 20" should not create a second conflicting mention.
        if item.kind == "weekday" and not item.has_prefix:
            if any(other.kind in ("iso", "month_day", "day_month", "slash") for other in ordered):
                continue
        result.append(item)
    return sorted(result, key=lambda item: item.start)


def find_date_mentions(text: str, reference: str | date | None = None) -> list[DateMention]:
    ref = get_local_today(reference)
    return _collect_mentions(text or "", ref)


def parse_single_date(text: str, reference: str | date | None = None) -> date | None:
    mentions = find_date_mentions(text, reference)
    return mentions[0].value if mentions else None


def unique_mentioned_dates(text: str, reference: str | date | None = None) -> list[date]:
    seen: list[date] = []
    for mention in find_date_mentions(text, reference):
        if mention.value not in seen:
            seen.append(mention.value)
    return seen


def date_segments(text: str, reference: str | date | None = None) -> list[tuple[str, date]]:
    """Split text into clauses grouped by their associated date mention.

    Example: "Add SQL today and system design tomorrow" produces two clauses
    each associated with the date mentioned in that clause.
    """
    ref = get_local_today(reference)
    clauses = re.split(r"(?i)\s*(?:;|\band\s+then\b|\bthen\b|\band\b)\s*", text or "")
    segments: list[tuple[str, date]] = []
    for clause in clauses:
        clause_mentions = find_date_mentions(clause, ref)
        if clause_mentions:
            segments.append((clause.strip(), clause_mentions[-1].value))
    if not segments:
        mentions = find_date_mentions(text or "", ref)
        if mentions:
            segments.append((text, mentions[0].value))
    return segments


def resolve_task_date(
    explicit_value: str | date | None,
    text: str = "",
    reference: str | date | None = None,
) -> str:
    """Resolve a task's stored date deterministically using local calendar dates."""
    parsed = parse_iso_date(explicit_value)
    if parsed is not None:
        return parsed.isoformat()
    if explicit_value:
        parsed = parse_single_date(str(explicit_value), reference)
        if parsed is not None:
            return parsed.isoformat()
    parsed = parse_single_date(text or "", reference)
    if parsed is not None:
        return parsed.isoformat()
    return get_local_today(reference).isoformat()


def format_display_date(value: str | date | None) -> str:
    d = get_local_today(value)
    return d.strftime("%a, %b %d, %Y")


__all__ = [
    "DateMention",
    "LOCAL_TZ",
    "add_days",
    "date_segments",
    "find_date_mentions",
    "format_display_date",
    "get_local_today",
    "local_date_from_timestamp",
    "local_now",
    "local_now_iso",
    "month_bounds",
    "parse_iso_date",
    "parse_single_date",
    "refresh_timezone",
    "resolve_task_date",
    "today_iso",
    "unique_mentioned_dates",
    "week_bounds",
]
