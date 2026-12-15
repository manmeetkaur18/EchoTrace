import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator

from app.dependencies.auth import get_current_user, require_owned_recording
from app.services.media_service import get_recording_transcript_chunks, list_recordings_meta, validate_recording_id
from app.services.qa_history_service import (
    clear_recording_qa_history,
    delete_qa_entry,
    get_grounded_evidence_for_recording,
    get_latest_qa_entry,
    get_qa_history,
    save_qa_entry,
    validate_history_id,
)
from app.services.rag_service import (
    answer_query,
    build_missing_context_clarification,
    classify_query_intent_and_style,
    format_timestamp_range,
)
from app.services.retrieval_service import search_transcript_chunks

# Configure module logger for server-side diagnostics
logger = logging.getLogger(__name__)

# ---------------------------------------------------------
# APIRouter Configuration
# ---------------------------------------------------------
# Prefix: /api/rag -> Endpoints in this router start with /api/rag
# Tag: RAG -> Groups endpoints under "RAG" in OpenAPI/Swagger documentation
router = APIRouter(prefix="/api/rag", tags=["RAG"])


# ---------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------
class RAGQueryRequest(BaseModel):
    """
    Request payload schema for asking evidence-grounded questions over transcripts.
    """

    query: str = Field(
        ...,
        description="Natural language question to answer from transcript evidence.",
        examples=["What was discussed about the quarterly budget?"],
    )
    recording_id: Optional[str] = Field(
        default=None,
        description="Optional recording ID to scope retrieval to a specific media file.",
        examples=["5aa51179-2c02-4def-ab08-015caf455998"],
    )
    top_k: int = Field(
        default=5,
        gt=0,
        description="Number of candidate transcript chunks to retrieve for evidence grounding.",
        examples=[5],
    )

    @field_validator("query", mode="before")
    @classmethod
    def validate_query(cls, v: Any) -> str:
        if isinstance(v, bool) or not isinstance(v, str):
            raise ValueError("query must be a string.")
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("query must not be empty or whitespace-only.")
        return cleaned

    @field_validator("recording_id", mode="before")
    @classmethod
    def validate_recording_id(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, str):
            raise ValueError("recording_id must be a string or None.")
        cleaned = v.strip()
        if not cleaned:
            raise ValueError(
                "recording_id must not be empty or whitespace-only if provided."
            )
        return cleaned

    @field_validator("top_k", mode="before")
    @classmethod
    def validate_top_k(cls, v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("top_k must be an integer, not a boolean or float.")
        if v <= 0:
            raise ValueError("top_k must be a positive integer greater than 0.")
        return v


# ---------------------------------------------------------
# Response Schemas
# ---------------------------------------------------------
class RAGSourceItem(BaseModel):
    """
    Schema representing a verified transcript evidence source chunk cited in the RAG response.
    """

    chunk_id: str = Field(
        description="Unique identifier of the transcript chunk in vector storage.",
    )
    recording_id: str = Field(
        description="Identifier of the recording to which this chunk belongs.",
    )
    chunk_index: int = Field(
        description="Sequential index of the chunk within the parent recording.",
    )
    start: float = Field(
        description="Start time of the chunk in seconds.",
    )
    end: float = Field(
        description="End time of the chunk in seconds.",
    )
    timestamp_range: str = Field(
        description="Formatted time range string (e.g., '00:00–00:11').",
    )
    text: str = Field(
        description="Transcript excerpt text supporting the answer.",
    )
    distance: float = Field(
        description="Vector similarity distance score (lower values represent higher similarity).",
    )


class RAGQueryResponse(BaseModel):
    """
    Response schema returned by the RAG query endpoint.
    """

    query: str = Field(
        description="The sanitized user query that was executed.",
    )
    answer: str = Field(
        description="Evidence-grounded answer or fixed fallback response.",
    )
    has_evidence: bool = Field(
        description="True if verified supporting evidence was found and cited; False otherwise.",
    )
    sources: List[RAGSourceItem] = Field(
        default_factory=list,
        description="List of verified transcript source chunks supporting the generated answer.",
    )
    history_id: Optional[str] = Field(
        default=None,
        description="Persisted Q&A history entry ID when scoped to a recording.",
    )
    created_at: Optional[float] = Field(
        default=None,
        description="Unix timestamp when the Q&A entry was persisted.",
    )
    history_saved: bool = Field(
        default=False,
        description="True if the Q&A turn was persisted to SQLite history.",
    )
    history_error: Optional[str] = Field(
        default=None,
        description="Non-fatal warning if answer generation succeeded but history persistence failed.",
    )


class RAGSearchRequest(RAGQueryRequest):
    """Request schema for exact phrase + semantic transcript search."""

    top_k: int = Field(
        default=10,
        gt=0,
        description="Maximum number of matching transcript sections to return.",
        examples=[10],
    )


class RAGSearchResultItem(BaseModel):
    """Single matched transcript section returned by transcript search."""

    chunk_id: str
    recording_id: str
    recording_title: Optional[str] = None
    media_type: Optional[str] = None
    chunk_index: int
    start: float
    end: float
    timestamp_range: str
    text: str
    match_type: str = "semantic"
    distance: float = 0.0


class RAGSearchResponse(BaseModel):
    """Response payload containing matched transcript sections."""

    query: str
    total: int
    results: List[RAGSearchResultItem] = Field(default_factory=list)


class QAHistoryEntry(BaseModel):
    """Schema for a single persisted Q&A turn."""

    id: str
    recording_id: str
    question: str
    answer: str
    evidence: List[RAGSourceItem] = Field(default_factory=list)
    has_evidence: bool = True
    created_at: float
    updated_at: float


class QAHistoryListResponse(BaseModel):
    """Paginated chronological Q&A history for a recording."""

    recording_id: str
    items: List[QAHistoryEntry] = Field(default_factory=list)
    total: int
    limit: int
    offset: int


class DeleteQAHistoryItemResponse(BaseModel):
    """Confirmation payload after deleting a single Q&A entry."""

    deleted: bool
    id: str
    recording_id: str


class ClearQAHistoryResponse(BaseModel):
    """Confirmation payload after clearing Q&A history for a recording."""

    cleared: bool
    recording_id: str
    deleted_count: int


# ---------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------
@router.post(
    "/ask",
    response_model=RAGQueryResponse,
    status_code=status.HTTP_200_OK,
    summary="Query recording transcripts via RAG",
    description="Retrieves relevant transcript chunks scoped to the authenticated user and generates an evidence-grounded answer.",
)
def ask_question(
    request: RAGQueryRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> RAGQueryResponse:
    """
    Processes a natural language query against the authenticated user's recording
    transcripts and persists successful recording-scoped turns to SQLite Q&A history.
    """
    allowed_recording_ids: Optional[List[str]] = None
    scoped_recording_id = request.recording_id

    if scoped_recording_id is not None:
        meta = require_owned_recording(scoped_recording_id, current_user["id"])
        scoped_recording_id = meta["recording_id"]
    else:
        user_recordings = list_recordings_meta(owner_user_id=current_user["id"])
        allowed_recording_ids = [r["recording_id"] for r in user_recordings]

    try:
        style_info = classify_query_intent_and_style(request.query)
        if style_info["is_followup"]:
            if scoped_recording_id is None:
                result = {
                    "query": request.query.strip(),
                    "answer": build_missing_context_clarification(style_info),
                    "has_evidence": False,
                    "sources": [],
                }
            else:
                latest_turn = get_latest_qa_entry(
                    scoped_recording_id,
                    owner_user_id=current_user["id"],
                )
                if latest_turn is None or not latest_turn.get("has_evidence"):
                    result = {
                        "query": request.query.strip(),
                        "answer": build_missing_context_clarification(style_info),
                        "has_evidence": False,
                        "sources": [],
                    }
                else:
                    context_evidence = (
                        get_grounded_evidence_for_recording(
                            scoped_recording_id,
                            owner_user_id=current_user["id"],
                        )
                        if (
                            style_info.get("length_mode") == "detailed"
                            or style_info.get("wants_examples")
                            or not latest_turn.get("evidence")
                        )
                        else latest_turn.get("evidence")
                    )
                    result = answer_query(
                        query=request.query,
                        recording_id=scoped_recording_id,
                        top_k=request.top_k,
                        previous_turn=latest_turn,
                        context_evidence=context_evidence,
                    )
        else:
            answer_kwargs: Dict[str, Any] = {
                "query": request.query,
                "recording_id": scoped_recording_id,
                "top_k": request.top_k,
            }
            if allowed_recording_ids is not None:
                answer_kwargs["allowed_recording_ids"] = allowed_recording_ids

            result = answer_query(**answer_kwargs)
    except (ValueError, TypeError) as val_err:
        logger.warning("RAG input validation failure: %s", val_err)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(val_err),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "Unexpected error in RAG answer generation endpoint: %s",
            type(exc).__name__,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while processing the RAG query. Please try again later.",
        )

    history_id: Optional[str] = None
    created_at: Optional[float] = None
    history_saved = False
    history_error: Optional[str] = None

    if scoped_recording_id:
        try:
            saved_entry = save_qa_entry(
                recording_id=scoped_recording_id,
                question=result.get("query") or request.query,
                answer=result["answer"],
                evidence=result.get("sources") or [],
                has_evidence=bool(result.get("has_evidence", True)),
                owner_user_id=current_user["id"],
            )
            history_id = saved_entry["id"]
            created_at = saved_entry["created_at"]
            history_saved = True
        except Exception as persist_err:
            logger.error(
                "Failed to persist Q&A history for recording_id=%s: %s",
                scoped_recording_id,
                persist_err,
                exc_info=True,
            )
            history_saved = False
            history_error = "Answer generated, but failed to save to persistent Q&A history."

    return RAGQueryResponse(
        **result,
        history_id=history_id,
        created_at=created_at,
        history_saved=history_saved,
        history_error=history_error,
    )


@router.post(
    "/search",
    response_model=RAGSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Search transcript sections by phrase and semantic similarity",
    description="Searches ready transcripts owned by the user using exact phrase matching and semantic vector retrieval.",
)
def search_transcripts_endpoint(
    request: RAGSearchRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> RAGSearchResponse:
    """
    Returns matching timestamped transcript sections for either one recording or all
    ready recordings owned by the authenticated user.
    """
    clean_query = request.query.strip()
    scoped_recording_id = request.recording_id

    if scoped_recording_id is not None:
        meta = require_owned_recording(scoped_recording_id, current_user["id"])
        scoped_recording_id = meta["recording_id"]
        ready_metas = {scoped_recording_id: meta} if meta.get("status") == "ready" else {}
    else:
        user_recordings = list_recordings_meta(owner_user_id=current_user["id"])
        ready_metas = {
            r["recording_id"]: r for r in user_recordings if r.get("status") == "ready"
        }

    if not ready_metas:
        return RAGSearchResponse(query=clean_query, total=0, results=[])

    phrase_lower = clean_query.lower()
    phrase_matches: List[RAGSearchResultItem] = []
    seen_chunk_ids = set()

    for rid, meta in ready_metas.items():
        chunks = get_recording_transcript_chunks(rid)
        for ch in chunks:
            text_val = str(ch.get("text") or "")
            if phrase_lower in text_val.lower():
                cid = str(ch["chunk_id"])
                seen_chunk_ids.add(cid)
                start_f = float(ch["start"])
                end_f = float(ch["end"])
                phrase_matches.append(
                    RAGSearchResultItem(
                        chunk_id=cid,
                        recording_id=rid,
                        recording_title=meta.get("original_filename"),
                        media_type=meta.get("media_type"),
                        chunk_index=int(ch["chunk_index"]),
                        start=start_f,
                        end=end_f,
                        timestamp_range=ch.get("timestamp_range") or format_timestamp_range(start_f, end_f),
                        text=text_val,
                        match_type="phrase",
                        distance=0.0,
                    )
                )

    combined: List[RAGSearchResultItem] = phrase_matches[: request.top_k]

    if len(combined) < request.top_k:
        try:
            semantic_hits = search_transcript_chunks(
                query=clean_query,
                recording_id=scoped_recording_id,
                top_k=request.top_k,
                allowed_recording_ids=list(ready_metas.keys()),
            )
        except Exception as exc:
            logger.warning("Semantic vector search failed (%s); returning phrase matches only.", type(exc).__name__)
            semantic_hits = []

        for hit in semantic_hits:
            cid = str(hit["chunk_id"])
            if cid in seen_chunk_ids:
                continue
            seen_chunk_ids.add(cid)
            rid = str(hit["recording_id"])
            meta = ready_metas.get(rid, {})
            start_f = float(hit["start"])
            end_f = float(hit["end"])
            combined.append(
                RAGSearchResultItem(
                    chunk_id=cid,
                    recording_id=rid,
                    recording_title=meta.get("original_filename"),
                    media_type=meta.get("media_type"),
                    chunk_index=int(hit["chunk_index"]),
                    start=start_f,
                    end=end_f,
                    timestamp_range=format_timestamp_range(start_f, end_f),
                    text=str(hit["text"]),
                    match_type="semantic",
                    distance=float(hit.get("distance", 0.0)),
                )
            )
            if len(combined) >= request.top_k:
                break

    return RAGSearchResponse(query=clean_query, total=len(combined), results=combined)


@router.get(
    "/history/{recording_id}",
    response_model=QAHistoryListResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Q&A history for a recording",
    description="Returns persistent chronological Q&A history for an owned recording_id.",
)
def get_recording_qa_history_endpoint(
    recording_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> QAHistoryListResponse:
    meta = require_owned_recording(recording_id, current_user["id"])
    clean_id = meta["recording_id"]

    history = get_qa_history(
        clean_id,
        limit=limit,
        offset=offset,
        owner_user_id=current_user["id"],
    )
    return QAHistoryListResponse(**history)


@router.delete(
    "/history/recording/{recording_id}",
    response_model=ClearQAHistoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Clear Q&A history for a recording",
    description="Deletes all persisted Q&A turns for an owned recording without altering transcripts or vectors.",
)
def clear_recording_qa_history_endpoint(
    recording_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> ClearQAHistoryResponse:
    meta = require_owned_recording(recording_id, current_user["id"])
    clean_id = meta["recording_id"]

    result = clear_recording_qa_history(clean_id, owner_user_id=current_user["id"])
    return ClearQAHistoryResponse(**result)


@router.delete(
    "/history/{history_id}",
    response_model=DeleteQAHistoryItemResponse,
    status_code=status.HTTP_200_OK,
    summary="Delete a single Q&A history item",
    description="Deletes a single persisted Q&A turn owned by the current user.",
)
def delete_qa_history_item_endpoint(
    history_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> DeleteQAHistoryItemResponse:
    try:
        clean_id = validate_history_id(history_id)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err))

    try:
        result = delete_qa_entry(clean_id, owner_user_id=current_user["id"])
    except KeyError as err:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(err))
    except PermissionError as perm_err:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(perm_err))

    return DeleteQAHistoryItemResponse(**result)
