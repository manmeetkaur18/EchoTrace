import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.dependencies.auth import get_current_user, get_optional_current_user, require_owned_recording
from app.services.auth_service import create_stream_token, verify_stream_token

from app.services.media_service import (
    ALLOWED_EXTENSIONS,
    abort_chunked_upload,
    delete_recording_data,
    finalize_chunked_upload,
    find_recording_by_source_url,
    get_media_file_path,
    get_recording_meta,
    get_recording_transcript_chunks,
    init_chunked_upload,
    list_recordings_meta,
    normalize_uploaded_media,
    sanitize_error_message,
    save_upload_chunk,
    save_uploaded_media,
    upsert_recording_meta,
    validate_recording_id,
)
from app.services.pipeline_service import ingest_recording

logger = logging.getLogger(__name__)

# ---------------------------------------------------------
# APIRouter Configuration
# ---------------------------------------------------------
router = APIRouter(prefix="/media", tags=["Media"])

MIME_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".m4v": "video/x-m4v",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}


# ---------------------------------------------------------
# Schemas
# ---------------------------------------------------------
class MediaUploadResponse(BaseModel):
    success: bool
    message: str
    recording_id: str
    original_filename: str
    saved_filename: str
    file_size: int
    media_type: str
    status: Optional[str] = "processing"
    progress_percent: Optional[int] = None
    stream_token: Optional[str] = None


class RecordingStatusResponse(BaseModel):
    recording_id: str
    original_filename: str
    saved_filename: str
    media_type: str
    file_size: int
    status: str
    duration_seconds: Optional[float] = None
    chunk_count: int = 0
    error_message: Optional[str] = None
    processing_stage: Optional[str] = None
    progress_percent: Optional[int] = None
    source_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    platform: Optional[str] = None
    created_at: Optional[float] = None
    updated_at: Optional[float] = None
    stream_token: Optional[str] = None


class TranscriptChunkItem(BaseModel):
    chunk_id: str
    recording_id: str
    chunk_index: int
    start: float
    end: float
    timestamp_range: str
    text: str
    segment_count: int = 1


class RecordingTranscriptResponse(BaseModel):
    recording_id: str
    chunk_count: int
    chunks: List[TranscriptChunkItem]


class UrlIngestRequest(BaseModel):
    url: str
    recording_id: Optional[str] = None
    requested_episode: Optional[str] = None
    force: bool = False


class UrlPreviewRequest(BaseModel):
    url: str
    requested_episode: Optional[str] = None


class ChunkedUploadInitRequest(BaseModel):
    filename: str
    file_size: int = Field(..., ge=0)
    chunk_size: Optional[int] = Field(default=None, ge=262144)


class ChunkedUploadCompleteRequest(BaseModel):
    upload_id: str


class UrlPreviewResponse(BaseModel):
    url: str
    supported: bool
    availability: str
    provider: str
    platform: str
    title: Optional[str] = None
    thumbnail_url: Optional[str] = None
    uploader: Optional[str] = None
    duration_seconds: Optional[float] = None
    media_type: str = "video"
    is_live: bool = False
    reason: Optional[str] = None


_STAGE_PROGRESS_PERCENT = {
    "queued": 5,
    "validating_url": 12,
    "fetching_metadata": 22,
    "downloading_media": 38,
    "normalizing_media": 48,
    "extracting_audio": 58,
    "transcribing": 75,
    "chunking_transcript": 86,
    "generating_embeddings": 93,
    "ready": 100,
    "completed": 100,
}


def _compute_job_progress(status_val: Optional[str], processing_stage: Optional[str]) -> Optional[int]:
    if status_val == "ready":
        return 100
    if status_val == "failed":
        return None
    if processing_stage and processing_stage in _STAGE_PROGRESS_PERCENT:
        return _STAGE_PROGRESS_PERCENT[processing_stage]
    if status_val == "processing":
        return 15
    if status_val == "uploaded":
        return 5
    return None


# ---------------------------------------------------------
# Background Worker Function
# ---------------------------------------------------------
def _make_stage_updater(recording_id: str):
    def _update_stage(stage_name: str) -> None:
        upsert_recording_meta(
            recording_id=recording_id,
            processing_stage=stage_name,
        )
    return _update_stage


def run_ingestion_background(recording_id: str, file_path: Union[str, Path]) -> None:
    """
    Executes the ingestion pipeline in a background thread without blocking the FastAPI event loop.
    Normalizes non-core uploaded formats to streamable .mp4/.m4a first, then updates recording metadata.
    """
    path_obj = Path(file_path).resolve()
    try:
        logger.info("Executing background ingestion for recording '%s'...", recording_id)
        if path_obj.suffix.lower() not in {".mp4", ".mp3", ".wav", ".m4a"} and path_obj.is_file():
            upsert_recording_meta(recording_id=recording_id, processing_stage="normalizing_media")
            normalized_path = normalize_uploaded_media(recording_id, path_obj)
            if normalized_path != path_obj and normalized_path.is_file():
                upsert_recording_meta(
                    recording_id=recording_id,
                    saved_filename=normalized_path.name,
                    file_size=normalized_path.stat().st_size,
                )
            path_obj = normalized_path

        outcome = ingest_recording(
            recording_id=recording_id,
            media_path=path_obj,
            progress_callback=_make_stage_updater(recording_id),
        )
        upsert_recording_meta(
            recording_id=recording_id,
            status="ready",
            processing_stage="ready",
            duration_seconds=outcome.get("duration_seconds"),
            chunk_count=outcome.get("chunk_count", 0),
        )
        logger.info("Background ingestion succeeded for recording '%s'.", recording_id)
    except Exception as exc:
        logger.error("Background ingestion failed for recording '%s': %s", recording_id, exc, exc_info=True)
        safe_msg = sanitize_error_message(exc)
        upsert_recording_meta(
            recording_id=recording_id,
            status="failed",
            processing_stage="failed",
            error_message=safe_msg,
        )


def run_url_ingestion_background(
    url: str,
    recording_id: str,
    requested_episode: Optional[str] = None,
) -> None:
    """
    Executes the URL ingestion pipeline in a background worker thread.
    """
    from app.services.url_ingestion_service import ingest_from_url

    try:
        logger.info("Executing URL ingestion for '%s' (recording_id='%s')...", url, recording_id)
        outcome = ingest_from_url(
            url=url,
            recording_id=recording_id,
            requested_episode=requested_episode,
            progress_callback=_make_stage_updater(recording_id),
        )

        # Determine media type accurately from downloaded media & pipeline outcome
        detected_media_type = outcome.get("media_type")
        final_file = get_media_file_path(recording_id)
        saved_fn = final_file.name if final_file else f"{recording_id}.media"
        file_sz = final_file.stat().st_size if final_file and final_file.is_file() else 0

        if not detected_media_type or detected_media_type not in ("video", "audio"):
            detected_media_type = "video" if saved_fn.lower().endswith(".mp4") else "audio"

        resolved_title = outcome.get("title") or outcome.get("episode_title")
        upsert_recording_meta(
            recording_id=recording_id,
            original_filename=resolved_title if resolved_title else None,
            saved_filename=saved_fn,
            media_type=detected_media_type,
            file_size=file_sz,
            status="ready",
            processing_stage="ready",
            duration_seconds=outcome.get("duration_seconds"),
            chunk_count=outcome.get("chunk_count", 0),
            thumbnail_url=outcome.get("thumbnail_url"),
            platform=outcome.get("platform") or outcome.get("source_category"),
        )
        logger.info("URL ingestion succeeded for recording '%s' (media_type=%s).", recording_id, detected_media_type)
    except Exception as exc:
        logger.error("URL ingestion failed for recording '%s': %s", recording_id, exc, exc_info=True)
        safe_msg = sanitize_error_message(exc)
        upsert_recording_meta(
            recording_id=recording_id,
            status="failed",
            processing_stage="failed",
            error_message=safe_msg,
        )


# ---------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------
@router.post(
    "/upload",
    response_model=MediaUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload audio or video media and trigger ingestion",
    description="Uploads media file, saves it securely, and starts ingestion pipeline.",
)
async def upload_media(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    async_process: bool = Query(True, description="Process ingestion asynchronously in background."),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> MediaUploadResponse:
    """
    Receives an uploaded audio or video file, streams it to disk, stores metadata
    bound to the authenticated user, and triggers the transcription and ChromaDB pipeline.
    """
    # 1. Stream file securely to disk
    saved_media = await save_uploaded_media(file)
    recording_id = Path(saved_media["saved_filename"]).stem

    # 2. Record initial metadata owned by the authenticated user
    upsert_recording_meta(
        recording_id=recording_id,
        original_filename=saved_media["original_filename"],
        saved_filename=saved_media["saved_filename"],
        media_type=saved_media["media_type"],
        file_size=saved_media["file_size"],
        status="processing",
        processing_stage="queued",
        owner_user_id=current_user["id"],
    )

    # 3. Trigger ingestion (async via BackgroundTasks, or offload synchronous work to threadpool)
    if async_process:
        background_tasks.add_task(run_ingestion_background, recording_id, saved_media["file_path"])
    else:
        await run_in_threadpool(run_ingestion_background, recording_id, saved_media["file_path"])

    meta = get_recording_meta(recording_id)
    current_status = meta.get("status", "processing") if meta else "processing"
    current_stage = meta.get("processing_stage", "queued") if meta else "queued"

    return MediaUploadResponse(
        success=True,
        message="File uploaded successfully; processing started.",
        recording_id=recording_id,
        original_filename=saved_media["original_filename"],
        saved_filename=saved_media["saved_filename"],
        file_size=saved_media["file_size"],
        media_type=saved_media["media_type"],
        status=current_status,
        progress_percent=_compute_job_progress(current_status, current_stage),
        stream_token=create_stream_token(current_user["id"], recording_id),
    )


@router.post(
    "/upload/init",
    status_code=status.HTTP_200_OK,
    summary="Initialize a multi-part chunked media upload session",
)
async def init_chunked_upload_endpoint(
    payload: ChunkedUploadInitRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return init_chunked_upload(
        user_id=current_user["id"],
        filename=payload.filename,
        file_size=payload.file_size,
        chunk_size=payload.chunk_size,
    )


@router.post(
    "/upload/chunk",
    status_code=status.HTTP_200_OK,
    summary="Upload a single chunk of a chunked media upload",
)
async def upload_chunk_endpoint(
    upload_id: str = Form(...),
    chunk_index: int = Form(...),
    file: UploadFile = File(...),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return await save_upload_chunk(
        user_id=current_user["id"],
        upload_id=upload_id,
        chunk_index=chunk_index,
        chunk_file=file,
    )


@router.post(
    "/upload/complete",
    response_model=MediaUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assemble chunked media upload and trigger ingestion pipeline",
)
async def complete_chunked_upload_endpoint(
    payload: ChunkedUploadCompleteRequest,
    background_tasks: BackgroundTasks,
    async_process: bool = Query(True, description="Process ingestion asynchronously in background."),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> MediaUploadResponse:
    saved_media = await run_in_threadpool(finalize_chunked_upload, current_user["id"], payload.upload_id)
    recording_id = Path(saved_media["saved_filename"]).stem

    upsert_recording_meta(
        recording_id=recording_id,
        original_filename=saved_media["original_filename"],
        saved_filename=saved_media["saved_filename"],
        media_type=saved_media["media_type"],
        file_size=saved_media["file_size"],
        status="processing",
        processing_stage="queued",
        owner_user_id=current_user["id"],
    )

    if async_process:
        background_tasks.add_task(run_ingestion_background, recording_id, saved_media["file_path"])
    else:
        await run_in_threadpool(run_ingestion_background, recording_id, saved_media["file_path"])

    meta = get_recording_meta(recording_id)
    current_status = meta.get("status", "processing") if meta else "processing"
    current_stage = meta.get("processing_stage", "queued") if meta else "queued"

    return MediaUploadResponse(
        success=True,
        message="File uploaded successfully; processing started.",
        recording_id=recording_id,
        original_filename=saved_media["original_filename"],
        saved_filename=saved_media["saved_filename"],
        file_size=saved_media["file_size"],
        media_type=saved_media["media_type"],
        status=current_status,
        progress_percent=_compute_job_progress(current_status, current_stage),
        stream_token=create_stream_token(current_user["id"], recording_id),
    )


@router.delete(
    "/upload/{upload_id}",
    status_code=status.HTTP_200_OK,
    summary="Abort and clean up an in-progress chunked upload",
)
async def abort_chunked_upload_endpoint(
    upload_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    abort_chunked_upload(current_user["id"], upload_id)
    return {"success": True, "upload_id": upload_id}


@router.post(
    "/url/preview",
    response_model=UrlPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Inspect a URL and retrieve source metadata preview",
)
async def preview_url_endpoint(
    payload: UrlPreviewRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> UrlPreviewResponse:
    """
    Validates URL security and resolves source metadata (title, thumbnail, platform,
    duration, and download availability) without downloading media.
    """
    from app.services.url_ingestion_service import inspect_url_source

    clean_url = payload.url.strip()
    if not clean_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="URL must not be empty.")

    try:
        preview = await run_in_threadpool(
            inspect_url_source,
            clean_url,
            payload.requested_episode,
        )
        return UrlPreviewResponse(**preview)
    except (ValueError, TypeError) as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=sanitize_error_message(val_err) or "Invalid URL.",
        )
    except Exception as exc:
        logger.warning("URL preview inspection failed for '%s': %s", clean_url, exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=sanitize_error_message(exc) or "Could not inspect URL.",
        )


@router.post(
    "/url",
    status_code=status.HTTP_201_CREATED,
    summary="Ingest media or podcast from URL",
)
async def ingest_url_endpoint(
    payload: UrlIngestRequest,
    background_tasks: BackgroundTasks,
    async_process: bool = Query(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Ingests media from a secure URL (direct media, podcast RSS, or compatible video source)
    owned by the authenticated user.
    """
    import uuid
    from app.services.url_ingestion_service import validate_url_security

    clean_url = payload.url.strip()
    if not clean_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="URL must not be empty.")

    try:
        safe_url = await run_in_threadpool(validate_url_security, clean_url)
    except (ValueError, TypeError) as sec_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=sanitize_error_message(sec_err) or "Invalid or restricted URL.",
        )

    # Duplicate ingestion guard strictly scoped to the same user
    if not payload.force and not payload.recording_id:
        existing = find_recording_by_source_url(
            safe_url,
            statuses=("processing", "ready"),
            owner_user_id=current_user["id"],
        )
        if existing:
            return {
                "success": True,
                "job_id": existing["recording_id"],
                "recording_id": existing["recording_id"],
                "message": "This URL is already imported or currently processing.",
                "status": existing["status"],
                "processing_stage": existing.get("processing_stage"),
                "progress_percent": _compute_job_progress(existing.get("status"), existing.get("processing_stage")),
                "deduplicated": True,
            }

    if payload.recording_id:
        try:
            rec_id = validate_recording_id(payload.recording_id)
        except ValueError as val_err:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))
        existing_by_id = get_recording_meta(rec_id)
        if existing_by_id and existing_by_id.get("owner_user_id") != current_user["id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to overwrite this recording.",
            )
    else:
        rec_id = str(uuid.uuid4())

    initial_media_type = "video" if safe_url.lower().endswith((".mp4", ".webm")) else "audio"
    initial_saved_fn = f"{rec_id}.mp4" if initial_media_type == "video" else f"{rec_id}.media"

    upsert_recording_meta(
        recording_id=rec_id,
        original_filename=safe_url,
        saved_filename=initial_saved_fn,
        media_type=initial_media_type,
        file_size=0,
        status="processing",
        processing_stage="validating_url",
        source_url=safe_url,
        owner_user_id=current_user["id"],
        clear_error=True,
    )

    if async_process:
        background_tasks.add_task(
            run_url_ingestion_background,
            safe_url,
            rec_id,
            payload.requested_episode,
        )
    else:
        await run_in_threadpool(
            run_url_ingestion_background,
            safe_url,
            rec_id,
            payload.requested_episode,
        )

    meta = get_recording_meta(rec_id)
    cur_status = meta.get("status", "processing") if meta else "processing"
    cur_stage = meta.get("processing_stage", "validating_url") if meta else "validating_url"
    return {
        "success": True,
        "job_id": rec_id,
        "recording_id": rec_id,
        "message": f"URL ingestion initiated for recording '{rec_id}'.",
        "status": cur_status,
        "processing_stage": cur_stage,
        "progress_percent": _compute_job_progress(cur_status, cur_stage),
        "deduplicated": False,
    }


@router.post(
    "/{recording_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retry a failed URL recording ingestion",
)
async def retry_recording_endpoint(
    recording_id: str,
    background_tasks: BackgroundTasks,
    async_process: bool = Query(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Safely retries a failed URL-based ingestion in place without creating duplicate records.
    """
    meta = require_owned_recording(recording_id, current_user["id"])
    clean_id = meta["recording_id"]

    if meta.get("status") == "processing":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Recording '{clean_id}' is already processing.",
        )
    if meta.get("status") == "ready":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Recording '{clean_id}' is already ready.",
        )

    retry_url = meta.get("source_url")
    if not retry_url:
        orig = str(meta.get("original_filename") or "")
        if orig.startswith(("http://", "https://")):
            retry_url = orig

    if not retry_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only failed URL imports can be retried automatically.",
        )

    upsert_recording_meta(
        recording_id=clean_id,
        status="processing",
        processing_stage="validating_url",
        source_url=retry_url,
        clear_error=True,
    )

    if async_process:
        background_tasks.add_task(
            run_url_ingestion_background,
            retry_url,
            clean_id,
            None,
        )
    else:
        await run_in_threadpool(
            run_url_ingestion_background,
            retry_url,
            clean_id,
            None,
        )

    return {
        "success": True,
        "recording_id": clean_id,
        "status": "processing",
        "message": f"Retry initiated for recording '{clean_id}'.",
    }


@router.get(
    "/recordings",
    response_model=List[RecordingStatusResponse],
    summary="List authenticated user's recordings and their processing statuses",
)
async def list_recordings(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> List[RecordingStatusResponse]:
    """
    Returns recordings owned by the authenticated user.
    """
    records = list_recordings_meta(owner_user_id=current_user["id"])
    return [
        RecordingStatusResponse(
            **r,
            progress_percent=_compute_job_progress(r.get("status"), r.get("processing_stage")),
            stream_token=create_stream_token(current_user["id"], r["recording_id"]),
        )
        for r in records
    ]


@router.get(
    "/{recording_id}/status",
    response_model=RecordingStatusResponse,
    summary="Get recording processing status",
)
@router.get(
    "/status/{recording_id}",
    response_model=RecordingStatusResponse,
    include_in_schema=False,
)
async def get_status(
    recording_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> RecordingStatusResponse:
    """
    Returns the processing status, duration, chunk count, and any error message for an owned recording.
    """
    meta = require_owned_recording(recording_id, current_user["id"])
    return RecordingStatusResponse(
        **meta,
        progress_percent=_compute_job_progress(meta.get("status"), meta.get("processing_stage")),
        stream_token=create_stream_token(current_user["id"], meta["recording_id"]),
    )


@router.get(
    "/{recording_id}/transcript",
    response_model=RecordingTranscriptResponse,
    summary="Get timestamped transcript chunks for a recording",
)
async def get_transcript(
    recording_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> RecordingTranscriptResponse:
    """
    Retrieves all indexed transcript chunks for an owned recording from ChromaDB.
    """
    meta = require_owned_recording(recording_id, current_user["id"])
    clean_id = meta["recording_id"]
    chunks = get_recording_transcript_chunks(clean_id)

    return RecordingTranscriptResponse(
        recording_id=clean_id,
        chunk_count=len(chunks),
        chunks=chunks,
    )


@router.get(
    "/stream/{recording_id}",
    summary="Stream recording audio or video with HTTP Range support",
)
@router.get(
    "/{recording_id}",
    summary="Stream recording media file",
    include_in_schema=False,
)
async def stream_media(
    recording_id: str,
    request: Request,
    st: Optional[str] = Query(default=None, description="Optional scoped stream token for cross-origin media elements"),
) -> FileResponse:
    """
    Serves the audio or video file for an owned recording supporting HTTP Range requests.
    Supports standard Bearer/Cookie auth as well as scoped stream tokens for cross-origin playback.
    """
    current_user = get_optional_current_user(request)
    if current_user is None and get_current_user in request.app.dependency_overrides:
        current_user = request.app.dependency_overrides[get_current_user]()

    if current_user is not None:
        meta = require_owned_recording(recording_id, current_user["id"])
        clean_id = meta["recording_id"]
    elif st:
        try:
            clean_id = validate_recording_id(recording_id)
        except ValueError as val_err:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))
        meta = get_recording_meta(clean_id)
        if meta is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Recording '{clean_id}' not found.",
            )
        owner_id = meta.get("owner_user_id")
        if not owner_id or not verify_stream_token(st, owner_id, clean_id):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required. Sign in to continue.",
                headers={"WWW-Authenticate": "Bearer"},
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    file_path = get_media_file_path(clean_id)

    if not file_path or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media file not found for recording '{clean_id}'.",
        )

    media_type = MIME_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
    return FileResponse(
        path=str(file_path),
        media_type=media_type,
        filename=file_path.name,
    )


@router.delete(
    "/{recording_id}",
    summary="Delete a recording, its metadata, media files, and vector chunks",
)
async def delete_recording_endpoint(
    recording_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Deletes an owned recording, removing its metadata from SQLite,
    pruning its vectors from ChromaDB, and unlinking associated media files from disk.
    Rejects deletion if recording is actively processing.
    """
    meta = require_owned_recording(recording_id, current_user["id"])
    clean_id = meta["recording_id"]

    if meta.get("status") == "processing":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete recording '{clean_id}' while it is actively processing.",
        )

    try:
        result = delete_recording_data(clean_id)
        return result
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(val_err),
        )
    except KeyError as key_err:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(key_err),
        )
    except Exception as exc:
        logger.error("Failed to delete recording '%s': %s", clean_id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete recording '{clean_id}'.",
        )
