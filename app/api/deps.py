"""Shared API dependencies."""

from __future__ import annotations

from datetime import date

from fastapi import Request

from app.core import dates


def reference_date_from_request(request: Request, explicit: str | None = None) -> date:
    """Resolve the reference local date from explicit body value or client header."""
    if explicit:
        parsed = dates.parse_iso_date(explicit)
        if parsed is not None:
            return parsed
    header = (
        request.headers.get("X-Client-Date")
        or request.headers.get("X-Local-Date")
        or ""
    )
    return dates.get_local_today(header)
