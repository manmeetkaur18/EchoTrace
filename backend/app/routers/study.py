"""
FastAPI router for EchoTrace Student Study Mode.

Endpoints (all scoped strictly to the authenticated user):
- POST   /api/study/ask                   Ask an academic question or follow-up
- GET    /api/study/history               Load persisted Study Mode conversation
- DELETE /api/study/history               Clear Study Mode conversation history
- DELETE /api/study/history/{message_id}  Delete a single Study Mode message
- GET    /api/study/sources               List uploaded PDFs, text docs & pasted notes
- POST   /api/study/sources/upload        Upload a PDF, TXT, or Markdown study file
- POST   /api/study/sources/note          Save pasted study notes
- DELETE /api/study/sources/{source_id}   Delete an owned study source
"""

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, field_validator

from app.dependencies.auth import get_current_user
from app.services.study_service import (
    StudyAssistantError,
    ask_study_assistant,
    clear_study_history,
    delete_study_message,
    get_study_history,
)
from app.services.study_sources_service import (
    MAX_STUDY_FILE_BYTES,
    attach_session_source,
    delete_study_source,
    detach_session_source,
    ingest_pasted_study_note,
    ingest_study_file,
    list_session_sources,
    list_study_sources,
    replace_session_source,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/study", tags=["Study Mode"])


class StudyAskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=6000)
    subject: str = Field(default="auto")
    source_ids: List[str] = Field(default_factory=list)
    recording_ids: List[str] = Field(default_factory=list)
    source_mode: str = Field(default="auto")
    include_references: Optional[bool] = Field(default=None)
    session_id: str = Field(default="default")

    @field_validator("query", mode="before")
    @classmethod
    def _clean_query(cls, v: Any) -> str:
        if isinstance(v, bool) or not isinstance(v, str):
            raise ValueError("query must be a string.")
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("query must not be empty.")
        return cleaned


class StudyNoteCreateRequest(BaseModel):
    title: str = Field(default="Pasted Study Notes", max_length=160)
    content: str = Field(..., min_length=1)

    @field_validator("content", mode="before")
    @classmethod
    def _clean_content(cls, v: Any) -> str:
        if isinstance(v, bool) or not isinstance(v, str):
            raise ValueError("content must be a string.")
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Study note content cannot be empty.")
        return cleaned


@router.post("/ask", status_code=status.HTTP_200_OK)
def study_ask_endpoint(
    payload: StudyAskRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return ask_study_assistant(
            owner_user_id=current_user["id"],
            query=payload.query,
            subject=payload.subject,
            source_ids=payload.source_ids,
            recording_ids=payload.recording_ids,
            source_mode=payload.source_mode,
            include_references=payload.include_references,
            session_id=payload.session_id,
        )
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))
    except HTTPException:
        raise
    except StudyAssistantError as study_err:
        headers = {}
        if study_err.http_status == 429 and study_err.retry_after_seconds is not None:
            headers["Retry-After"] = str(max(1, int(round(study_err.retry_after_seconds))))
        raise HTTPException(
            status_code=study_err.http_status,
            detail=study_err.user_message,
            headers=headers or None,
        ) from study_err
    except Exception as exc:
        logger.exception("Study Mode ask failed: %s", type(exc).__name__)
        if str(exc).startswith("RATE_LIMIT:"):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(exc).replace("RATE_LIMIT:", "").strip(),
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Study assistant failed to generate an answer right now. Please try again.",
        ) from exc


@router.get("/history", status_code=status.HTTP_200_OK)
def study_history_endpoint(
    session_id: str = Query(default="default"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return get_study_history(
        owner_user_id=current_user["id"],
        session_id=session_id,
        limit=limit,
        offset=offset,
    )


@router.delete("/history", status_code=status.HTTP_200_OK)
def study_clear_history_endpoint(
    session_id: str = Query(default="default"),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    deleted_count = clear_study_history(owner_user_id=current_user["id"], session_id=session_id)
    return {"cleared": True, "session_id": session_id, "deleted_count": deleted_count}


@router.delete("/history/{message_id}", status_code=status.HTTP_200_OK)
def study_delete_message_endpoint(
    message_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    deleted = delete_study_message(message_id=message_id, owner_user_id=current_user["id"])
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study message not found.")
    return {"deleted": True, "id": message_id}


class StudySessionAttachRequest(BaseModel):
    session_id: str = Field(default="default")
    source_kind: str = Field(..., description="'study_source' or 'recording'")
    ref_id: str = Field(..., min_length=1)


class StudySessionReplaceRequest(BaseModel):
    session_id: str = Field(default="default")
    old_kind: str
    old_ref_id: str
    new_kind: str
    new_ref_id: str


@router.get("/session/sources", status_code=status.HTTP_200_OK)
def get_study_session_sources_endpoint(
    session_id: str = Query(default="default"),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return list_session_sources(owner_user_id=current_user["id"], session_id=session_id)


@router.post("/session/sources", status_code=status.HTTP_201_CREATED)
def attach_study_session_source_endpoint(
    payload: StudySessionAttachRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return attach_session_source(
            owner_user_id=current_user["id"],
            source_kind=payload.source_kind,
            ref_id=payload.ref_id,
            session_id=payload.session_id,
        )
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))


@router.put("/session/sources/replace", status_code=status.HTTP_200_OK)
def replace_study_session_source_endpoint(
    payload: StudySessionReplaceRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return replace_session_source(
            owner_user_id=current_user["id"],
            old_kind=payload.old_kind,
            old_ref_id=payload.old_ref_id,
            new_kind=payload.new_kind,
            new_ref_id=payload.new_ref_id,
            session_id=payload.session_id,
        )
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))


@router.delete("/session/sources/{source_kind}/{ref_id}", status_code=status.HTTP_200_OK)
def detach_study_session_source_endpoint(
    source_kind: str,
    ref_id: str,
    session_id: str = Query(default="default"),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    removed = detach_session_source(
        owner_user_id=current_user["id"],
        source_kind=source_kind,
        ref_id=ref_id,
        session_id=session_id,
    )
    return {"detached": removed, "source_kind": source_kind, "ref_id": ref_id}


@router.get("/sources", status_code=status.HTTP_200_OK)
def list_study_sources_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    items = list_study_sources(owner_user_id=current_user["id"])
    return {"items": items, "total": len(items)}


@router.post("/sources/upload", status_code=status.HTTP_201_CREATED)
async def upload_study_source_endpoint(
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    filename = file.filename or "study_notes.pdf"
    chunks: List[bytes] = []
    total_bytes = 0
    while True:
        buf = await file.read(1024 * 512)
        if not buf:
            break
        total_bytes += len(buf)
        if total_bytes > MAX_STUDY_FILE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Study material exceeds the 25 MB file limit.",
            )
        chunks.append(buf)
    await file.close()

    try:
        return ingest_study_file(
            owner_user_id=current_user["id"],
            filename=filename,
            raw_bytes=b"".join(chunks),
            title=title,
        )
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))
    except Exception as exc:
        logger.exception("Failed to process uploaded study material: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process uploaded study file.",
        ) from exc


@router.post("/sources/note", status_code=status.HTTP_201_CREATED)
def create_pasted_study_note_endpoint(
    payload: StudyNoteCreateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return ingest_pasted_study_note(
            owner_user_id=current_user["id"],
            title=payload.title,
            content=payload.content,
        )
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))


@router.delete("/sources/{source_id}", status_code=status.HTTP_200_OK)
def delete_study_source_endpoint(
    source_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    deleted = delete_study_source(source_id=source_id, owner_user_id=current_user["id"])
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study material not found.")
    return {"deleted": True, "source_id": source_id}
