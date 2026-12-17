import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.dependencies.auth import get_current_user, get_optional_current_user, require_owned_recording
from app.services.auth_service import create_stream_token, verify_stream_token
from app.services.job_queue_service import (
    complete_job,
    compute_stage_progress,
    enqueue_job,
    fail_job,
    get_job,
    update_job_payload,
    update_job_progress,
)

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
    job_id: Optional[str] = None
    recording_id: str
    original_filename: str
    saved_filename: str
    file_size: int
    media_type: str
    status: Optional[str] = "processing"
    processing_stage: Optional[str] = "upload_completed"
    stage_detail: Optional[str] = None
    progress_percent: Optional[int] = None
    stream_token: Optional[str] = None


class RecordingStatusResponse(BaseModel):
    recording_id: str
    job_id: Optional[str] = None
    original_filename: str
    saved_filename: str
    media_type: str
    file_size: int
    status: str
    duration_seconds: Optional[float] = None
    chunk_count: int = 0
    error_message: Optional[str] = None
    processing_stage: Optional[str] = None
    stage_detail: Optional[str] = None
    progress_percent: Optional[int] = None
    retryable: bool = True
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
    youtube_oauth_token: Optional[str] = None
    embed_only: bool = False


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
    embed_url: Optional[str] = None
    playable: bool = False
    state_label: Optional[str] = None
    reason: Optional[str] = None


_STAGE_PROGRESS_PERCENT = {
    "uploading": 5,
    "upload_completed": 18,
    "queued": 5,
    "url_validated": 12,
    "validating_url": 12,
    "metadata_retrieved": 22,
    "video_playable": 30,
    "requires_user_transcript": 30,
    "fetching_metadata": 22,
    "fetching_video": 22,
    "fetching_transcript": 18,
    "processing_transcript": 55,
    "transcript_available": 55,
    "waiting_for_transcript": 30,
    "downloading_media": 28,
    "downloading": 28,
    "normalizing_media": 50,
    "extracting_audio": 58,
    "transcribing": 72,
    "chunking_transcript": 85,
    "generating_results": 86,
    "generating_transcript": 86,
    "indexing_transcript": 92,
    "generating_embeddings": 86,
    "indexing": 92,
    "ready": 100,
    "completed": 100,
}


def _compute_job_progress(status_val: Optional[str], processing_stage: Optional[str], explicit_pct: Optional[int] = None) -> Optional[int]:
    return compute_stage_progress(status_val, processing_stage, explicit_pct)


def _merge_job_fields(meta: Dict[str, Any]) -> Dict[str, Any]:
    """Enriches recordings_meta row with live job queue progress/detail when available."""
    rec_id = meta.get("recording_id")
    job_info: Optional[Dict[str, Any]] = None
    if rec_id:
        try:
            job_info = get_job(rec_id)
        except Exception:
            job_info = None

    effective_stage = meta.get("processing_stage")
    stage_detail = None
    explicit_pct = None
    if job_info and meta.get("status") == "processing":
        if float(job_info.get("updated_at") or 0.0) >= float(meta.get("updated_at") or 0.0):
            effective_stage = job_info.get("stage") or effective_stage
            stage_detail = job_info.get("stage_detail")
            explicit_pct = job_info.get("progress_percent")

    return {
        "job_id": rec_id,
        "effective_stage": effective_stage,
        "stage_detail": stage_detail,
        "progress_percent": _compute_job_progress(meta.get("status"), effective_stage, explicit_pct),
    }


def _is_recording_retryable(meta: Dict[str, Any]) -> bool:
    if meta.get("status") != "failed":
        return False
    has_source_url = bool(
        meta.get("source_url")
        or (isinstance(meta.get("original_filename"), str) and meta["original_filename"].startswith(("http://", "https://")))
    )
    if not has_source_url:
        return False
    err_low = str(meta.get("error_message") or "").lower()
    non_retryable_terms = (
        "blocked server access",
        "restricts automated",
        "blocked automated",
        "confirm you're not a bot",
        "private or unavailable",
        "private, restricted",
        "private, age/region-restricted",
        "requires account authorization",
        "cookie check",
        "could not be found or is unavailable",
        "drm-protected",
        "unsupported url",
        "not a supported",
        "exceeds the maximum allowed limit",
        "youtube downloading is restricted",
        "licensing terms",
        "licensing or host",
        "credits or plan limits are exhausted",
        "monthly free quota",
        "credit budget",
        "api authentication failed",
        "no native youtube captions",
    )
    return not any(term in err_low for term in non_retryable_terms)


def run_transcript_ingestion_background(
    recording_id: str,
    parsed_transcript: Dict[str, Any],
    raise_on_error: bool = False,
) -> None:
    """Indexes a parsed user-supplied or authorized transcript in the background."""
    try:
        logger.info("Executing background transcript ingestion for recording '%s'...", recording_id)
        outcome = ingest_recording(
            recording_id=recording_id,
            existing_transcript=parsed_transcript,
            progress_callback=_make_stage_updater(recording_id),
            detail_callback=_make_detail_updater(recording_id),
            result_stage="indexing_transcript",
        )
        upsert_recording_meta(
            recording_id=recording_id,
            status="ready",
            processing_stage="ready",
            duration_seconds=outcome.get("duration_seconds"),
            chunk_count=outcome.get("chunk_count", 0),
            clear_error=True,
        )
        logger.info("Background transcript ingestion succeeded for recording '%s'.", recording_id)
    except Exception as exc:
        logger.error("Background transcript ingestion failed for recording '%s': %s", recording_id, exc, exc_info=True)
        if raise_on_error:
            raise
        safe_msg = sanitize_error_message(exc)
        upsert_recording_meta(
            recording_id=recording_id,
            status="failed",
            processing_stage="failed",
            error_message=safe_msg,
        )


# ---------------------------------------------------------
# Background Worker Function
# ---------------------------------------------------------
def _make_stage_updater(recording_id: str):
    def _update_stage(stage_name: str) -> None:
        upsert_recording_meta(
            recording_id=recording_id,
            processing_stage=stage_name,
        )
        try:
            update_job_progress(
                recording_id,
                stage=stage_name,
                progress_percent=_compute_job_progress("processing", stage_name),
            )
        except Exception:
            pass
    return _update_stage


def _make_detail_updater(recording_id: str):
    def _update_detail(stage_name: str, pct: Optional[int], detail_msg: Optional[str]) -> None:
        try:
            update_job_progress(
                recording_id,
                stage=stage_name,
                progress_percent=pct,
                stage_detail=detail_msg,
            )
        except Exception:
            pass
    return _update_detail


def run_ingestion_background(
    recording_id: str,
    file_path: Union[str, Path],
    raise_on_error: bool = False,
) -> None:
    """
    Executes the ingestion pipeline in a background worker without blocking the FastAPI event loop.
    Normalizes non-core uploaded formats to streamable .mp4/.m4a first, then updates recording metadata.
    """
    path_obj = Path(file_path).resolve()
    detail_cb = _make_detail_updater(recording_id)
    try:
        logger.info("Executing background ingestion for recording '%s'...", recording_id)
        if path_obj.suffix.lower() not in {".mp4", ".mp3", ".wav", ".m4a"} and path_obj.is_file():
            upsert_recording_meta(recording_id=recording_id, processing_stage="normalizing_media")
            detail_cb("extracting_audio", 48, "Optimizing uploaded media format...")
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
            detail_callback=detail_cb,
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
        if raise_on_error:
            raise
        safe_msg = sanitize_error_message(exc)
        upsert_recording_meta(
            recording_id=recording_id,
            status="failed",
            processing_stage="failed",
            error_message=safe_msg,
        )


def run_youtube_supadata_background(
    recording_id: str,
    url: str,
    expected_duration_seconds: Optional[float] = None,
    supadata_job_id: Optional[str] = None,
    job_id: Optional[str] = None,
    raise_on_error: bool = False,
) -> None:
    """
    Retrieves a YouTube transcript cleanly through Supadata (`mode=native` + async `jobId` polling),
    reuses the EchoTrace chunking/embedding/ChromaDB pipeline, and handles fallback cleanly.
    """
    from app.services.supadata_service import retrieve_supadata_youtube_transcript
    from app.services.url_providers import (
        AVAILABILITY_ACCESS_RESTRICTED,
        AVAILABILITY_TEMPORARILY_UNAVAILABLE,
        AVAILABILITY_UNSUPPORTED,
        URLSourceError,
    )

    detail_cb = _make_detail_updater(recording_id)
    stage_cb = _make_stage_updater(recording_id)

    def _on_job_created(sid: str) -> None:
        if job_id:
            update_job_payload(job_id, {"supadata_job_id": sid})
            update_job_progress(
                job_id,
                stage="fetching_transcript",
                progress_percent=22,
                stage_detail=f"Fetching transcript from Supadata (job {sid[:8]}...)...",
            )

    def _on_poll_tick(sid: str, attempt: int) -> None:
        if job_id:
            pct = min(48, 22 + attempt * 2)
            update_job_progress(
                job_id,
                stage="fetching_transcript",
                progress_percent=pct,
                stage_detail=f"Waiting for Supadata transcript ({sid[:8]}, check #{attempt})...",
            )

    try:
        stage_cb("fetching_transcript")
        detail_cb("fetching_transcript", 18, "Fetching transcript via Supadata...")
        res = retrieve_supadata_youtube_transcript(
            url=url,
            expected_duration_seconds=expected_duration_seconds,
            existing_job_id=supadata_job_id,
            on_job_created=_on_job_created,
            on_poll_tick=_on_poll_tick,
        )
        status_code = res.get("status")

        if status_code == "completed" and res.get("transcript"):
            parsed_tr = res["transcript"]
            stage_cb("processing_transcript")
            detail_cb("processing_transcript", 55, "Processing transcript segments...")
            segments = parsed_tr.get("segments") or []
            derived_dur = round(max((float(s["end"]) for s in segments), default=0.0), 2)

            outcome = ingest_recording(
                recording_id=recording_id,
                existing_transcript=parsed_tr,
                progress_callback=stage_cb,
                detail_callback=detail_cb,
                result_stage="indexing_transcript",
            )
            upsert_recording_meta(
                recording_id=recording_id,
                saved_filename=f"{recording_id}.transcript",
                media_type="transcript",
                file_size=len((parsed_tr.get("text") or "").encode("utf-8", errors="ignore")),
                status="ready",
                processing_stage="ready",
                duration_seconds=outcome.get("duration_seconds") or derived_dur or expected_duration_seconds,
                chunk_count=outcome.get("chunk_count", 0),
                platform="youtube",
                clear_error=True,
            )
            if job_id:
                complete_job(job_id)
            logger.info("Supadata YouTube transcript ingestion completed cleanly for '%s'.", recording_id)
            return

        if status_code in ("no_captions", "insufficient_credits", "not_configured"):
            msg = str(res.get("reason") or "Captions are unavailable for this video.")
            upsert_recording_meta(
                recording_id=recording_id,
                media_type="youtube",
                platform="youtube",
                status="waiting_for_transcript",
                processing_stage="waiting_for_transcript",
                error_message=msg,
            )
            if job_id:
                complete_job(job_id, stage_detail="Waiting for transcript")
            return

        if status_code in ("access_restricted", "unavailable"):
            err = URLSourceError(
                str(res.get("reason") or "This video is private or unavailable."),
                availability=AVAILABILITY_ACCESS_RESTRICTED,
                retryable=False,
            )
            if raise_on_error:
                raise err
            upsert_recording_meta(
                recording_id=recording_id,
                status="failed",
                processing_stage="failed",
                error_message=sanitize_error_message(err),
            )
            return

        err = URLSourceError(
            str(res.get("reason") or "Supadata transcript request failed."),
            availability=AVAILABILITY_TEMPORARILY_UNAVAILABLE if res.get("retryable") else AVAILABILITY_UNSUPPORTED,
            retryable=bool(res.get("retryable", False)),
        )
        if raise_on_error:
            raise err
        upsert_recording_meta(
            recording_id=recording_id,
            status="failed",
            processing_stage="failed",
            error_message=sanitize_error_message(err),
        )
    except Exception as exc:
        logger.error("Supadata transcript job failed for recording '%s': %s", recording_id, exc, exc_info=True)
        if raise_on_error:
            raise
        upsert_recording_meta(
            recording_id=recording_id,
            status="failed",
            processing_stage="failed",
            error_message=sanitize_error_message(exc),
        )


def handle_blocked_youtube_ingestion(recording_id: str, url: str) -> bool:
    """
    Handles YouTube bot/cloud-IP blocks on server-side media downloads without retrying blocked requests.
    Checks official YouTube metadata and optional compliant transcript providers (SUPADATA_API_KEY),
    or transitions the recording cleanly into 'waiting_for_transcript' with embedded YouTube playback.
    """
    from app.services.url_ingestion_service import extract_youtube_video_id
    from app.services.url_providers import (
        AVAILABILITY_ACCESS_RESTRICTED,
        URLSourceError,
        cleanup_ytdlp_staging_dir,
        fetch_official_youtube_metadata,
        fetch_supadata_transcript,
    )

    vid = extract_youtube_video_id(url)
    if not vid:
        return False

    cleanup_ytdlp_staging_dir(recording_id)
    enriched_title = None
    enriched_thumb = None
    enriched_dur = None
    try:
        official = fetch_official_youtube_metadata(vid)
        if official:
            if official.availability == AVAILABILITY_ACCESS_RESTRICTED:
                upsert_recording_meta(
                    recording_id=recording_id,
                    status="failed",
                    processing_stage="failed",
                    error_message=official.reason or "This video is private or unavailable.",
                )
                return True
            enriched_title = official.title or None
            enriched_thumb = official.thumbnail_url
            enriched_dur = official.duration_seconds
    except Exception:
        pass

    try:
        supadata_parsed = fetch_supadata_transcript(url)
    except URLSourceError as src_err:
        upsert_recording_meta(
            recording_id=recording_id,
            original_filename=enriched_title,
            thumbnail_url=enriched_thumb,
            status="failed",
            processing_stage="failed",
            error_message=sanitize_error_message(src_err) or str(src_err),
        )
        return True
    except Exception:
        supadata_parsed = None

    if supadata_parsed:
        segments = supadata_parsed.get("segments") or []
        derived_dur = round(max((float(s["end"]) for s in segments), default=0.0), 2)
        upsert_recording_meta(
            recording_id=recording_id,
            original_filename=enriched_title,
            saved_filename=f"{recording_id}.transcript",
            media_type="transcript",
            file_size=len((supadata_parsed.get("text") or "").encode("utf-8", errors="ignore")),
            status="processing",
            processing_stage="transcript_available",
            duration_seconds=derived_dur or enriched_dur,
            thumbnail_url=enriched_thumb,
            source_url=url,
            platform="youtube",
            clear_error=True,
        )
        run_transcript_ingestion_background(
            recording_id=recording_id,
            parsed_transcript=supadata_parsed,
            raise_on_error=True,
        )
        return True

    upsert_recording_meta(
        recording_id=recording_id,
        original_filename=enriched_title,
        media_type="youtube",
        duration_seconds=enriched_dur,
        thumbnail_url=enriched_thumb,
        source_url=url,
        platform="youtube",
        status="waiting_for_transcript",
        processing_stage="waiting_for_transcript",
        error_message=(
            "YouTube restricts automated server downloads from this cloud host. "
            "You can still use the embedded player and import a transcript file or upload the video directly."
        ),
    )
    return True


def handle_url_ingestion_fallback(recording_id: str, url: str, exc: Exception) -> bool:
    """
    Preserves URL recording metadata and embedded playback when automatic media downloading fails
    or is restricted (YouTube, TED, Vimeo), transitioning playable sources into 'waiting_for_transcript'
    instead of leaving them unusable or wrongly failing them.
    """
    from app.services.url_ingestion_service import extract_youtube_video_id
    from app.services.url_providers import (
        AVAILABILITY_ACCESS_RESTRICTED,
        AccessRestrictedError,
        DownloadFailedError,
        ServerBlockedError,
        extract_ted_talk_slug,
        extract_vimeo_video_id,
        fetch_official_youtube_metadata,
        fetch_ted_oembed_metadata,
        fetch_vimeo_oembed_metadata,
    )

    if extract_youtube_video_id(url):
        if isinstance(exc, ServerBlockedError):
            if handle_blocked_youtube_ingestion(recording_id, url):
                return True
        if isinstance(exc, (AccessRestrictedError, DownloadFailedError)):
            vid = extract_youtube_video_id(url)
            try:
                official = fetch_official_youtube_metadata(vid) if vid else None
            except Exception:
                official = None
            if official is not None and official.availability != AVAILABILITY_ACCESS_RESTRICTED:
                upsert_recording_meta(
                    recording_id=recording_id,
                    original_filename=official.title or None,
                    thumbnail_url=official.thumbnail_url,
                    duration_seconds=official.duration_seconds,
                    media_type="youtube",
                    platform="youtube",
                    source_url=url,
                    status="waiting_for_transcript",
                    processing_stage="requires_user_transcript",
                    error_message=(
                        "Automatic download from YouTube was restricted or blocked for this video, "
                        "but embedded playback is preserved. Import a transcript (.srt, .vtt, or pasted text) "
                        "or upload the video file directly to enable Ask AI, Search & Study Mode."
                    ),
                )
                return True

    if extract_ted_talk_slug(url) and isinstance(exc, (ServerBlockedError, AccessRestrictedError, DownloadFailedError)):
        ted_meta = fetch_ted_oembed_metadata(url)
        if ted_meta is not None and not ted_meta.playable:
            return False
        upsert_recording_meta(
            recording_id=recording_id,
            original_filename=ted_meta.title if ted_meta and ted_meta.title else None,
            thumbnail_url=ted_meta.thumbnail_url if ted_meta else None,
            media_type="ted",
            platform="ted",
            source_url=url,
            status="waiting_for_transcript",
            processing_stage="requires_user_transcript",
            error_message=sanitize_error_message(exc),
        )
        return True

    if extract_vimeo_video_id(url) and isinstance(exc, (ServerBlockedError, AccessRestrictedError, DownloadFailedError)):
        vimeo_meta = fetch_vimeo_oembed_metadata(url)
        if vimeo_meta is not None and not vimeo_meta.playable:
            return False
        upsert_recording_meta(
            recording_id=recording_id,
            original_filename=vimeo_meta.title if vimeo_meta and vimeo_meta.title else None,
            thumbnail_url=vimeo_meta.thumbnail_url if vimeo_meta else None,
            duration_seconds=vimeo_meta.duration_seconds if vimeo_meta else None,
            media_type="vimeo",
            platform="vimeo",
            source_url=url,
            status="waiting_for_transcript",
            processing_stage="requires_user_transcript",
            error_message=sanitize_error_message(exc),
        )
        return True

    return False


def run_url_ingestion_background(
    url: str,
    recording_id: str,
    requested_episode: Optional[str] = None,
    raise_on_error: bool = False,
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
            detail_callback=_make_detail_updater(recording_id),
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
        if raise_on_error:
            raise
        if handle_url_ingestion_fallback(recording_id, url, exc):
            return

        from app.services.url_providers import (
            extract_ted_talk_slug,
            extract_vimeo_video_id,
            fetch_official_youtube_metadata,
            fetch_ted_oembed_metadata,
            fetch_vimeo_oembed_metadata,
        )
        from app.services.url_ingestion_service import extract_youtube_video_id

        safe_msg = sanitize_error_message(exc)
        enriched_title = None
        enriched_thumb = None
        enriched_dur = None
        detected_platform = None
        try:
            vid = extract_youtube_video_id(url)
            if vid:
                detected_platform = "youtube"
                official = fetch_official_youtube_metadata(vid)
                if official and official.title:
                    enriched_title = official.title
                    enriched_thumb = official.thumbnail_url
                    enriched_dur = official.duration_seconds
            elif extract_ted_talk_slug(url):
                detected_platform = "ted"
                ted_meta = fetch_ted_oembed_metadata(url)
                if ted_meta:
                    enriched_title = ted_meta.title
                    enriched_thumb = ted_meta.thumbnail_url
            elif extract_vimeo_video_id(url):
                detected_platform = "vimeo"
                vimeo_meta = fetch_vimeo_oembed_metadata(url)
                if vimeo_meta:
                    enriched_title = vimeo_meta.title
                    enriched_thumb = vimeo_meta.thumbnail_url
                    enriched_dur = vimeo_meta.duration_seconds
        except Exception:
            pass

        upsert_recording_meta(
            recording_id=recording_id,
            original_filename=enriched_title,
            thumbnail_url=enriched_thumb,
            duration_seconds=enriched_dur,
            source_url=url,
            platform=detected_platform,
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
        processing_stage="upload_completed",
        owner_user_id=current_user["id"],
    )

    # 3. Trigger ingestion (async via persistent job queue, or offload synchronous work to threadpool)
    if async_process:
        enqueue_job(
            recording_id=recording_id,
            job_type="file_ingest",
            payload={"file_path": str(saved_media["file_path"])},
            user_id=current_user["id"],
            stage="upload_completed",
            progress_percent=15,
            stage_detail="Upload completed — starting audio extraction & transcription in background...",
            max_attempts=1,
        )
    else:
        await run_in_threadpool(run_ingestion_background, recording_id, saved_media["file_path"])

    meta = get_recording_meta(recording_id)
    current_status = meta.get("status", "processing") if meta else "processing"
    current_stage = meta.get("processing_stage", "upload_completed") if meta else "upload_completed"

    return MediaUploadResponse(
        success=True,
        message="Upload completed; processing continues in the background.",
        job_id=recording_id,
        recording_id=recording_id,
        original_filename=saved_media["original_filename"],
        saved_filename=saved_media["saved_filename"],
        file_size=saved_media["file_size"],
        media_type=saved_media["media_type"],
        status=current_status,
        processing_stage=current_stage,
        stage_detail="Upload completed — starting audio extraction & transcription in background...",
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
        processing_stage="upload_completed",
        owner_user_id=current_user["id"],
    )

    if async_process:
        enqueue_job(
            recording_id=recording_id,
            job_type="file_ingest",
            payload={"file_path": str(saved_media["file_path"])},
            user_id=current_user["id"],
            stage="upload_completed",
            progress_percent=15,
            stage_detail="Upload completed — starting audio extraction & transcription in background...",
            max_attempts=1,
        )
    else:
        await run_in_threadpool(run_ingestion_background, recording_id, saved_media["file_path"])

    meta = get_recording_meta(recording_id)
    current_status = meta.get("status", "processing") if meta else "processing"
    current_stage = meta.get("processing_stage", "upload_completed") if meta else "upload_completed"

    return MediaUploadResponse(
        success=True,
        message="Upload completed; processing continues in the background.",
        job_id=recording_id,
        recording_id=recording_id,
        original_filename=saved_media["original_filename"],
        saved_filename=saved_media["saved_filename"],
        file_size=saved_media["file_size"],
        media_type=saved_media["media_type"],
        status=current_status,
        processing_stage=current_stage,
        stage_detail="Upload completed — starting audio extraction & transcription in background...",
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
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue asynchronous media ingestion from URL",
)
async def ingest_url_endpoint(
    payload: UrlIngestRequest,
    background_tasks: BackgroundTasks,
    async_process: bool = Query(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Validates a URL quickly, creates a recording + durable SQLite processing job,
    and returns HTTP 202 Accepted immediately with job_id / recording_id.
    """
    import uuid
    from app.services.url_ingestion_service import extract_youtube_video_id, validate_url_security
    from app.services.url_providers import (
        AVAILABILITY_ACCESS_RESTRICTED,
        URLSourceError,
        fetch_authorized_youtube_captions_detailed,
        fetch_official_youtube_metadata,
        fetch_supadata_transcript,
        is_youtube_cloud_download_disabled,
    )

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

    explicit_oauth_token = (payload.youtube_oauth_token or "").strip() or None

    # Duplicate ingestion guard strictly scoped to the same user
    if not payload.force and not payload.recording_id and not explicit_oauth_token:
        dedupe_statuses = (
            ("processing", "ready", "waiting_for_transcript")
            if payload.embed_only
            else ("processing", "ready")
        )
        existing = find_recording_by_source_url(
            safe_url,
            statuses=dedupe_statuses,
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

    vid = extract_youtube_video_id(safe_url)
    if vid:
        official = None
        try:
            official = await run_in_threadpool(fetch_official_youtube_metadata, vid)
        except URLSourceError as src_err:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=sanitize_error_message(src_err) or str(src_err),
            )
        except Exception:
            official = None

        if official and official.availability == AVAILABILITY_ACCESS_RESTRICTED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=official.reason or "This video is private or unavailable.",
            )

        captions_res = await run_in_threadpool(
            fetch_authorized_youtube_captions_detailed,
            vid,
            explicit_oauth_token,
            current_user["id"],
        )
        parsed_captions = captions_res.get("transcript") if captions_res.get("status") == "ok" else None
        if captions_res.get("status") == "unavailable":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=captions_res.get("reason") or "This video is private or unavailable.",
            )

        if parsed_captions:
            segments = parsed_captions.get("segments") or []
            derived_dur = round(max((float(s["end"]) for s in segments), default=0.0), 2)
            resolved_title = (official.title if official and official.title else None) or safe_url
            upsert_recording_meta(
                recording_id=rec_id,
                original_filename=resolved_title,
                saved_filename=f"{rec_id}.transcript",
                media_type="transcript",
                file_size=len((parsed_captions.get("text") or "").encode("utf-8", errors="ignore")),
                status="processing",
                processing_stage="transcript_available",
                duration_seconds=derived_dur or (official.duration_seconds if official else None),
                chunk_count=0,
                source_url=safe_url,
                thumbnail_url=official.thumbnail_url if official else None,
                platform="youtube",
                owner_user_id=current_user["id"],
                clear_error=True,
            )
            if async_process:
                enqueue_job(
                    recording_id=rec_id,
                    job_type="transcript_ingest",
                    payload={"parsed_transcript": parsed_captions},
                    user_id=current_user["id"],
                    stage="transcript_available",
                    progress_percent=45,
                    stage_detail="Authorized YouTube captions retrieved; indexing transcript...",
                    max_attempts=1,
                )
            else:
                await run_in_threadpool(run_transcript_ingestion_background, rec_id, parsed_captions)

            meta = get_recording_meta(rec_id)
            merged = _merge_job_fields(
                meta or {"recording_id": rec_id, "status": "processing", "processing_stage": "transcript_available"}
            )
            cur_status = meta.get("status", "processing") if meta else "processing"
            cur_stage = merged["effective_stage"] or "transcript_available"
            return {
                "success": True,
                "job_id": rec_id,
                "recording_id": rec_id,
                "media_type": "transcript",
                "message": "Authorized YouTube captions retrieved; indexing transcript.",
                "status": cur_status,
                "processing_stage": cur_stage,
                "stage_detail": merged["stage_detail"],
                "progress_percent": merged["progress_percent"],
                "deduplicated": False,
            }

        cloud_blocked = await run_in_threadpool(is_youtube_cloud_download_disabled)
        supadata_configured = bool(os.getenv("SUPADATA_API_KEY", "").strip())

        if supadata_configured and not payload.embed_only:
            resolved_title = (official.title if official and official.title else None) or safe_url
            upsert_recording_meta(
                recording_id=rec_id,
                original_filename=resolved_title,
                saved_filename=f"{rec_id}.transcript",
                media_type="transcript",
                file_size=0,
                status="processing",
                processing_stage="fetching_transcript",
                duration_seconds=official.duration_seconds if official else None,
                chunk_count=0,
                source_url=safe_url,
                thumbnail_url=official.thumbnail_url if official else None,
                platform="youtube",
                owner_user_id=current_user["id"],
                clear_error=True,
            )
            if async_process:
                enqueue_job(
                    recording_id=rec_id,
                    job_type="youtube_transcript",
                    payload={
                        "url": safe_url,
                        "video_id": vid,
                        "duration_seconds": official.duration_seconds if official else None,
                        "supadata_job_id": None,
                    },
                    user_id=current_user["id"],
                    stage="fetching_transcript",
                    progress_percent=18,
                    stage_detail="Fetching transcript via Supadata...",
                    max_attempts=2,
                )
            else:
                await run_in_threadpool(
                    run_youtube_supadata_background,
                    rec_id,
                    safe_url,
                    official.duration_seconds if official else None,
                )

            meta = get_recording_meta(rec_id)
            merged = _merge_job_fields(
                meta or {"recording_id": rec_id, "status": "processing", "processing_stage": "fetching_transcript"}
            )
            cur_status = meta.get("status", "processing") if meta else "processing"
            cur_stage = merged["effective_stage"] or "fetching_transcript"
            return {
                "success": True,
                "job_id": rec_id,
                "recording_id": rec_id,
                "media_type": meta.get("media_type", "transcript") if meta else "transcript",
                "message": "Fetching YouTube transcript via Supadata.",
                "status": cur_status,
                "processing_stage": cur_stage,
                "stage_detail": merged["stage_detail"],
                "progress_percent": merged["progress_percent"],
                "deduplicated": False,
            }

        if payload.embed_only or cloud_blocked:
            resolved_title = (official.title if official and official.title else None) or safe_url
            waiting_msg = (
                captions_res.get("reason")
                if captions_res.get("status") in ("insufficient_permissions", "no_captions", "auth_expired")
                else (
                    "YouTube restricts automated server downloads from this cloud host. Playback uses the embedded "
                    "YouTube player; connect Google OAuth captions for videos you manage, or use Import Transcript "
                    "(.srt, .vtt, or pasted text) or Upload Video File."
                )
            )
            upsert_recording_meta(
                recording_id=rec_id,
                original_filename=resolved_title,
                saved_filename=f"{rec_id}.youtube",
                media_type="youtube",
                file_size=0,
                status="waiting_for_transcript",
                processing_stage="requires_user_transcript",
                duration_seconds=official.duration_seconds if official else None,
                chunk_count=0,
                source_url=safe_url,
                thumbnail_url=official.thumbnail_url if official else None,
                platform="youtube",
                owner_user_id=current_user["id"],
                error_message=waiting_msg,
            )
            return {
                "success": True,
                "job_id": rec_id,
                "recording_id": rec_id,
                "media_type": "youtube",
                "message": "YouTube workspace created with embedded player; requires user-provided transcript.",
                "status": "waiting_for_transcript",
                "processing_stage": "requires_user_transcript",
                "stage_detail": "Video playable — requires user-provided transcript or authorized captions.",
                "progress_percent": 30,
                "deduplicated": False,
            }

    from app.services.url_providers import extract_ted_talk_slug, fetch_ted_oembed_metadata

    ted_slug = extract_ted_talk_slug(safe_url)
    if ted_slug and payload.embed_only:
        ted_meta = await run_in_threadpool(fetch_ted_oembed_metadata, safe_url)
        if ted_meta and ted_meta.availability == AVAILABILITY_ACCESS_RESTRICTED and not ted_meta.playable:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ted_meta.reason or "This TED talk is unavailable.",
            )
        resolved_ted_title = (ted_meta.title if ted_meta and ted_meta.title else None) or safe_url
        waiting_ted_msg = (
            "TED Talk automated download is restricted by licensing or host access terms. Playback uses the official "
            "TED embedded player where permitted — import an authorized transcript (.srt, .vtt, or pasted text) "
            "or upload authorized media/notes directly."
        )
        upsert_recording_meta(
            recording_id=rec_id,
            original_filename=resolved_ted_title,
            saved_filename=f"{rec_id}.ted",
            media_type="ted",
            file_size=0,
            status="waiting_for_transcript",
            processing_stage="requires_user_transcript",
            duration_seconds=None,
            chunk_count=0,
            source_url=safe_url,
            thumbnail_url=ted_meta.thumbnail_url if ted_meta else None,
            platform="ted",
            owner_user_id=current_user["id"],
            error_message=waiting_ted_msg,
        )
        return {
            "success": True,
            "job_id": rec_id,
            "recording_id": rec_id,
            "media_type": "ted",
            "message": "TED Talk workspace created with embedded player; requires user-provided transcript.",
            "status": "waiting_for_transcript",
            "processing_stage": "requires_user_transcript",
            "stage_detail": "Video playable — requires user-provided transcript or authorized study material.",
            "progress_percent": 30,
            "deduplicated": False,
        }

    from app.services.url_providers import extract_vimeo_video_id, fetch_vimeo_oembed_metadata

    vimeo_vid = extract_vimeo_video_id(safe_url)
    if vimeo_vid and payload.embed_only:
        vimeo_meta = await run_in_threadpool(fetch_vimeo_oembed_metadata, safe_url)
        if vimeo_meta and vimeo_meta.availability == AVAILABILITY_ACCESS_RESTRICTED and not vimeo_meta.playable:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=vimeo_meta.reason or "This Vimeo video is unavailable.",
            )
        resolved_vimeo_title = (vimeo_meta.title if vimeo_meta and vimeo_meta.title else None) or safe_url
        waiting_vimeo_msg = (
            "Vimeo automated download was restricted by the host. Playback uses the embedded Vimeo player "
            "where permitted — import an authorized transcript (.srt, .vtt, or pasted text) or upload the video directly."
        )
        upsert_recording_meta(
            recording_id=rec_id,
            original_filename=resolved_vimeo_title,
            saved_filename=f"{rec_id}.vimeo",
            media_type="vimeo",
            file_size=0,
            status="waiting_for_transcript",
            processing_stage="requires_user_transcript",
            duration_seconds=vimeo_meta.duration_seconds if vimeo_meta else None,
            chunk_count=0,
            source_url=safe_url,
            thumbnail_url=vimeo_meta.thumbnail_url if vimeo_meta else None,
            platform="vimeo",
            owner_user_id=current_user["id"],
            error_message=waiting_vimeo_msg,
        )
        return {
            "success": True,
            "job_id": rec_id,
            "recording_id": rec_id,
            "media_type": "vimeo",
            "message": "Vimeo workspace created with embedded player; requires user-provided transcript.",
            "status": "waiting_for_transcript",
            "processing_stage": "requires_user_transcript",
            "stage_detail": "Video playable — requires user-provided transcript.",
            "progress_percent": 30,
            "deduplicated": False,
        }

    initial_media_type = "video" if safe_url.lower().endswith((".mp4", ".webm")) else "audio"
    initial_saved_fn = f"{rec_id}.mp4" if initial_media_type == "video" else f"{rec_id}.media"
    initial_platform = "youtube" if vid else ("ted" if ted_slug else ("vimeo" if vimeo_vid else None))

    upsert_recording_meta(
        recording_id=rec_id,
        original_filename=safe_url,
        saved_filename=initial_saved_fn,
        media_type=initial_media_type,
        file_size=0,
        status="processing",
        processing_stage="url_validated",
        source_url=safe_url,
        platform=initial_platform,
        owner_user_id=current_user["id"],
        clear_error=True,
    )

    if async_process:
        enqueue_job(
            recording_id=rec_id,
            job_type="url_ingest",
            payload={
                "url": safe_url,
                "requested_episode": payload.requested_episode,
            },
            user_id=current_user["id"],
            stage="url_validated",
            progress_percent=12,
            stage_detail="URL validated — queued for metadata & media processing...",
            max_attempts=2,
        )
    else:
        await run_in_threadpool(
            run_url_ingestion_background,
            safe_url,
            rec_id,
            payload.requested_episode,
        )

    meta = get_recording_meta(rec_id)
    merged = _merge_job_fields(meta or {"recording_id": rec_id, "status": "processing", "processing_stage": "queued"})
    cur_status = meta.get("status", "processing") if meta else "processing"
    cur_stage = merged["effective_stage"] or "queued"
    return {
        "success": True,
        "job_id": rec_id,
        "recording_id": rec_id,
        "message": f"URL ingestion queued (job '{rec_id}').",
        "status": cur_status,
        "processing_stage": cur_stage,
        "stage_detail": merged["stage_detail"],
        "progress_percent": merged["progress_percent"],
        "deduplicated": False,
    }


@router.post(
    "/transcript",
    status_code=status.HTTP_201_CREATED,
    summary="Import a timestamped or plain transcript (optionally linked to a YouTube video URL)",
)
async def import_transcript_endpoint(
    background_tasks: BackgroundTasks,
    transcript_text: Optional[str] = Form(default=None),
    title: Optional[str] = Form(default=None),
    source_url: Optional[str] = Form(default=None),
    duration_seconds: Optional[float] = Form(default=None),
    recording_id: Optional[str] = Form(default=None),
    file: Optional[UploadFile] = File(default=None),
    async_process: bool = Query(True),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Creates or updates a searchable, timestamp-indexed EchoTrace recording directly from a pasted
    transcript or uploaded .srt, .vtt, .txt, or .json transcript file.
    Ideal when cloud server IPs are blocked from downloading media from third-party hosts.
    """
    import uuid
    from app.services.transcript_import_service import MAX_TRANSCRIPT_BYTES, parse_imported_transcript
    from app.services.url_ingestion_service import extract_youtube_video_id, validate_url_security
    from app.services.url_providers import (
        AVAILABILITY_ACCESS_RESTRICTED,
        URLSourceError,
        extract_ted_talk_slug,
        fetch_official_youtube_metadata,
        fetch_ted_oembed_metadata,
    )

    existing_meta: Optional[Dict[str, Any]] = None
    target_rec_id: Optional[str] = None
    if recording_id is not None and recording_id.strip():
        existing_meta = require_owned_recording(recording_id.strip(), current_user["id"])
        if existing_meta.get("status") == "processing":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot overwrite a recording while it is actively processing.",
            )
        target_rec_id = existing_meta["recording_id"]

    upload_filename: Optional[str] = None
    raw_text = (transcript_text or "").strip()
    if file is not None:
        upload_filename = file.filename
        raw_bytes = await file.read(MAX_TRANSCRIPT_BYTES + 1)
        if len(raw_bytes) > MAX_TRANSCRIPT_BYTES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Transcript file exceeds the maximum allowed text limit of 10 MB.",
            )
        raw_text = raw_bytes.decode("utf-8", errors="replace").strip()

    safe_url: Optional[str] = existing_meta.get("source_url") if existing_meta else None
    official_title: Optional[str] = None
    official_thumb: Optional[str] = existing_meta.get("thumbnail_url") if existing_meta else None
    resolved_platform = (existing_meta.get("platform") if existing_meta else None) or "transcript"
    duration_hint = duration_seconds if duration_seconds is not None else (
        existing_meta.get("duration_seconds") if existing_meta else None
    )

    effective_source_url = source_url.strip() if source_url and source_url.strip() else safe_url
    if effective_source_url:
        try:
            safe_url = await run_in_threadpool(validate_url_security, effective_source_url)
        except (ValueError, TypeError) as sec_err:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=sanitize_error_message(sec_err) or "Invalid source URL.",
            )
        vid = extract_youtube_video_id(safe_url)
        if vid:
            resolved_platform = "youtube"
            try:
                official = await run_in_threadpool(fetch_official_youtube_metadata, vid)
                if official is not None:
                    if official.availability == AVAILABILITY_ACCESS_RESTRICTED:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail=official.reason or "This video is private or unavailable.",
                        )
                    official_title = official.title
                    official_thumb = official.thumbnail_url or official_thumb
                    if duration_hint is None and official.duration_seconds is not None:
                        duration_hint = official.duration_seconds
            except URLSourceError as src_err:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=sanitize_error_message(src_err) or str(src_err),
                )
        elif extract_ted_talk_slug(safe_url):
            resolved_platform = "ted"
            ted_meta = await run_in_threadpool(fetch_ted_oembed_metadata, safe_url)
            if ted_meta is not None:
                official_title = ted_meta.title or official_title
                official_thumb = ted_meta.thumbnail_url or official_thumb
        else:
            from app.services.url_providers import extract_vimeo_video_id, fetch_vimeo_oembed_metadata
            if extract_vimeo_video_id(safe_url):
                resolved_platform = "vimeo"
                vimeo_meta = await run_in_threadpool(fetch_vimeo_oembed_metadata, safe_url)
                if vimeo_meta is not None:
                    official_title = vimeo_meta.title or official_title
                    official_thumb = vimeo_meta.thumbnail_url or official_thumb
                    if duration_hint is None and vimeo_meta.duration_seconds is not None:
                        duration_hint = vimeo_meta.duration_seconds

    if target_rec_id is None and safe_url:
        failed_existing = find_recording_by_source_url(
            safe_url,
            statuses=("failed", "waiting_for_transcript"),
            owner_user_id=current_user["id"],
        )
        if failed_existing is not None:
            existing_meta = failed_existing
            target_rec_id = failed_existing["recording_id"]
            if official_title is None and isinstance(existing_meta.get("original_filename"), str):
                if not existing_meta["original_filename"].startswith(("http://", "https://")):
                    official_title = existing_meta["original_filename"]
            official_thumb = official_thumb or existing_meta.get("thumbnail_url")
            if duration_hint is None and existing_meta.get("duration_seconds") is not None:
                duration_hint = existing_meta.get("duration_seconds")

    try:
        parsed_transcript = parse_imported_transcript(
            raw_text,
            filename=upload_filename,
            duration_hint_seconds=duration_hint,
        )
    except (ValueError, TypeError) as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=sanitize_error_message(val_err) or str(val_err),
        )

    rec_id = target_rec_id or str(uuid.uuid4())
    segments = parsed_transcript.get("segments") or []
    derived_dur = round(max((float(s["end"]) for s in segments), default=0.0), 2)
    existing_title = (
        existing_meta.get("original_filename")
        if existing_meta
        and isinstance(existing_meta.get("original_filename"), str)
        and not existing_meta["original_filename"].startswith(("http://", "https://"))
        else None
    )
    clean_title = (
        (title or "").strip()
        or official_title
        or existing_title
        or upload_filename
        or safe_url
        or "Imported Transcript"
    )

    upsert_recording_meta(
        recording_id=rec_id,
        original_filename=clean_title,
        saved_filename=f"{rec_id}.transcript",
        media_type="transcript",
        file_size=len(raw_text.encode("utf-8", errors="ignore")),
        status="processing",
        processing_stage="queued",
        duration_seconds=derived_dur,
        chunk_count=0,
        source_url=safe_url,
        thumbnail_url=official_thumb,
        platform=resolved_platform,
        owner_user_id=current_user["id"],
        clear_error=True,
    )

    if async_process:
        enqueue_job(
            recording_id=rec_id,
            job_type="transcript_ingest",
            payload={"parsed_transcript": parsed_transcript},
            user_id=current_user["id"],
            stage="queued",
            progress_percent=5,
            stage_detail="Queued for searchable transcript indexing...",
            max_attempts=1,
        )
    else:
        await run_in_threadpool(run_transcript_ingestion_background, rec_id, parsed_transcript)

    meta = get_recording_meta(rec_id)
    cur_status = meta.get("status", "processing") if meta else "processing"
    cur_stage = meta.get("processing_stage", "queued") if meta else "queued"
    return {
        "success": True,
        "job_id": rec_id,
        "recording_id": rec_id,
        "media_type": "transcript",
        "message": "Transcript received; indexing started.",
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
    if meta.get("status") == "waiting_for_transcript":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="YouTube restricts automated downloads from this server. Import a transcript or upload the file directly.",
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

    if not _is_recording_retryable(meta):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This URL import cannot be retried automatically because the remote server blocked access "
                "or the media violates format/duration restrictions. Use Import Transcript or upload the file directly."
            ),
        )

    from app.services.url_ingestion_service import extract_youtube_video_id

    yt_vid = extract_youtube_video_id(retry_url)
    supadata_configured = bool(os.getenv("SUPADATA_API_KEY", "").strip())

    if yt_vid and supadata_configured:
        prev_job = get_job(clean_id)
        prev_supa_job_id = (prev_job.get("payload") or {}).get("supadata_job_id") if prev_job else None
        upsert_recording_meta(
            recording_id=clean_id,
            status="processing",
            processing_stage="fetching_transcript",
            source_url=retry_url,
            clear_error=True,
        )
        if async_process:
            enqueue_job(
                recording_id=clean_id,
                job_type="youtube_transcript",
                payload={
                    "url": retry_url,
                    "video_id": yt_vid,
                    "duration_seconds": meta.get("duration_seconds"),
                    "supadata_job_id": prev_supa_job_id,
                },
                user_id=current_user["id"],
                stage="fetching_transcript",
                progress_percent=18,
                stage_detail="Retrying YouTube transcript retrieval via Supadata...",
                max_attempts=2,
            )
        else:
            await run_in_threadpool(
                run_youtube_supadata_background,
                clean_id,
                retry_url,
                meta.get("duration_seconds"),
                prev_supa_job_id,
            )
        return {
            "success": True,
            "recording_id": clean_id,
            "status": "processing",
            "processing_stage": "fetching_transcript",
            "message": f"YouTube transcript retrieval restarted for recording '{clean_id}'.",
        }

    upsert_recording_meta(
        recording_id=clean_id,
        status="processing",
        processing_stage="queued",
        source_url=retry_url,
        clear_error=True,
    )

    if async_process:
        enqueue_job(
            recording_id=clean_id,
            job_type="url_ingest",
            payload={"url": retry_url, "requested_episode": None},
            user_id=current_user["id"],
            stage="queued",
            progress_percent=5,
            stage_detail="Queued for retry...",
            max_attempts=2,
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
    responses: List[RecordingStatusResponse] = []
    for r in records:
        merged = _merge_job_fields(r)
        payload = {**r, "processing_stage": merged["effective_stage"]}
        responses.append(
            RecordingStatusResponse(
                **payload,
                job_id=merged["job_id"],
                stage_detail=merged["stage_detail"],
                progress_percent=merged["progress_percent"],
                retryable=_is_recording_retryable(r),
                stream_token=create_stream_token(current_user["id"], r["recording_id"]),
            )
        )
    return responses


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
@router.get(
    "/jobs/{recording_id}",
    response_model=RecordingStatusResponse,
    summary="Get background job status by job_id / recording_id",
)
async def get_status(
    recording_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> RecordingStatusResponse:
    """
    Returns the processing status, live worker stage & progress, duration, chunk count, and error message.
    """
    meta = require_owned_recording(recording_id, current_user["id"])
    merged = _merge_job_fields(meta)
    payload = {**meta, "processing_stage": merged["effective_stage"]}
    return RecordingStatusResponse(
        **payload,
        job_id=merged["job_id"],
        stage_detail=merged["stage_detail"],
        progress_percent=merged["progress_percent"],
        retryable=_is_recording_retryable(meta),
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
