"""CV vault endpoints."""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from app.services.cv_vault import delete_cv, list_stored_cvs, match_best_cv_for_jd, store_cv
from app.services.guardrails import redact_secrets

router = APIRouter(prefix="/api/cv", tags=["cv-vault"])


@router.post("/upload")
async def api_upload_cv(file: UploadFile = File(...)):
    try:
        if not file.filename:
            raise ValueError("The uploaded file needs a filename.")
        content = await file.read()
        store_cv(file.filename, content)
        return {"ok": True, "filename": file.filename, "cvs": list_stored_cvs()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=redact_secrets(str(exc)))


@router.post("/match")
async def api_match_cv(jd_text: str = Form("")):
    name, _, score = match_best_cv_for_jd(jd_text)
    return {"matched_cv": name, "match_score": score}


@router.delete("/{filename}")
async def api_delete_cv(filename: str):
    try:
        delete_cv(filename)
        return {"ok": True, "cvs": list_stored_cvs()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=redact_secrets(str(exc)))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=redact_secrets(str(exc)))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=redact_secrets(str(exc)))
