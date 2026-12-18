"""On-demand Analyze endpoints (separate Interview and Task analysis)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.deps import reference_date_from_request
from app.db import repository as repo
from app.schemas.analyze import AnalyzeResponse
from app.services import analytics

router = APIRouter(prefix="/api", tags=["analyze"])


@router.get("/analyze")
async def get_analyze(request: Request):
    ref = reference_date_from_request(request)
    data = analytics.aggregate_analysis(ref)
    return AnalyzeResponse.model_validate(data).model_dump()


@router.get("/analyze/interview")
async def get_analyze_interview():
    return {"interview": analytics.build_interview_analysis()}


@router.get("/analyze/tasks")
async def get_analyze_tasks(request: Request):
    ref = reference_date_from_request(request)
    return {"task": analytics.build_task_analysis(ref)}


@router.get("/analytics")
async def get_analytics_legacy(request: Request):
    """Legacy raw 7-day feed; never called on page load."""
    ref = reference_date_from_request(request)
    return repo.get_7day_analytics(ref)
