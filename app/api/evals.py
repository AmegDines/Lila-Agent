"""Evaluation telemetry endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from app.services.evals import compute_live_eval_metrics

router = APIRouter(prefix="/api", tags=["evals"])


@router.get("/evals")
async def get_evals():
    return compute_live_eval_metrics()
