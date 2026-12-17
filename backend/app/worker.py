"""
Durable background worker for EchoTrace asynchronous media & transcript ingestion.

Can run:
1. Embedded inside the FastAPI web process via `start_embedded_worker()` (default for
   single-container Render deployments where Web + local disk/SQLite run together).
2. Standalone as a separate worker process via `python -m app.worker`.
"""

import logging
import os
import threading
import time
import uuid
from typing import Any, Dict, Optional

from app.services.job_queue_service import (
    claim_next_job,
    complete_job,
    fail_job,
    init_jobs_table,
    requeue_interrupted_jobs,
    update_job_progress,
)
from app.services.media_service import init_recordings_table, sanitize_error_message, upsert_recording_meta

logger = logging.getLogger(__name__)

_WORKER_STOP_EVENT: Optional[threading.Event] = None
_WORKER_THREAD: Optional[threading.Thread] = None
_WORKER_LOCK = threading.Lock()


def is_embedded_worker_enabled() -> bool:
    raw = os.getenv("ECHOTRACE_ENABLE_EMBEDDED_WORKER", "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def process_single_job(job: Dict[str, Any]) -> None:
    """Executes one claimed SQLite processing job cleanly and reports durable status."""
    from app.api.media import (
        handle_url_ingestion_fallback,
        run_ingestion_background,
        run_transcript_ingestion_background,
        run_url_ingestion_background,
        run_youtube_supadata_background,
    )
    from app.services.url_providers import URLSourceError, cleanup_ytdlp_staging_dir

    job_id = str(job["job_id"])
    recording_id = str(job["recording_id"])
    job_type = str(job["job_type"])
    payload = job.get("payload") or {}

    logger.info("Worker processing job '%s' (type=%s, attempt=%s/%s)...", job_id, job_type, job.get("attempts"), job.get("max_attempts"))
    if job_type == "url_ingest":
        initial_stage = "url_validated"
        initial_detail = "URL validated..."
    elif job_type == "youtube_transcript":
        initial_stage = "fetching_transcript"
        initial_detail = "Fetching transcript..."
    elif job_type == "file_ingest":
        initial_stage = "upload_completed"
        initial_detail = "Upload completed — starting background processing..."
    else:
        initial_stage = "queued"
        initial_detail = "Starting worker task..."
    update_job_progress(job_id, stage=initial_stage, stage_detail=initial_detail)

    try:
        if job_type == "url_ingest":
            run_url_ingestion_background(
                url=str(payload["url"]),
                recording_id=recording_id,
                requested_episode=payload.get("requested_episode"),
                raise_on_error=True,
            )
            cleanup_ytdlp_staging_dir(recording_id)
            complete_job(job_id)
        elif job_type == "youtube_transcript":
            run_youtube_supadata_background(
                recording_id=recording_id,
                url=str(payload["url"]),
                expected_duration_seconds=payload.get("duration_seconds"),
                supadata_job_id=payload.get("supadata_job_id"),
                job_id=job_id,
                raise_on_error=True,
            )
        elif job_type == "file_ingest":
            run_ingestion_background(
                recording_id=recording_id,
                file_path=str(payload["file_path"]),
                raise_on_error=True,
            )
            complete_job(job_id)
        elif job_type == "transcript_ingest":
            run_transcript_ingestion_background(
                recording_id=recording_id,
                parsed_transcript=payload["parsed_transcript"],
                raise_on_error=True,
            )
            complete_job(job_id)
        else:
            raise ValueError(f"Unknown job_type '{job_type}'.")
    except Exception as exc:
        from app.services.url_ingestion_service import extract_youtube_video_id
        from app.services.url_providers import (
            extract_ted_talk_slug,
            extract_vimeo_video_id,
            fetch_official_youtube_metadata,
            fetch_ted_oembed_metadata,
            fetch_vimeo_oembed_metadata,
        )

        if job_type == "url_ingest":
            raw_url = str(payload.get("url") or "")
            if handle_url_ingestion_fallback(recording_id, raw_url, exc):
                complete_job(job_id, stage_detail="Transcript Required")
                return

        retryable = bool(isinstance(exc, URLSourceError) and getattr(exc, "retryable", False))
        safe_msg = sanitize_error_message(exc) or "Processing failed."
        requeued = fail_job(job_id, safe_msg, retryable=retryable)
        if requeued:
            logger.warning("Job '%s' hit a transient failure (%s); queued for resumable retry.", job_id, exc)
            return

        if job_type in ("url_ingest", "youtube_transcript"):
            if job_type == "url_ingest":
                cleanup_ytdlp_staging_dir(recording_id)
            raw_url = str(payload.get("url") or "")
            enriched_title = None
            enriched_thumb = None
            enriched_dur = None
            detected_platform = None
            try:
                vid = extract_youtube_video_id(raw_url)
                if vid:
                    detected_platform = "youtube"
                    official = fetch_official_youtube_metadata(vid)
                    if official and official.title:
                        enriched_title = official.title
                        enriched_thumb = official.thumbnail_url
                        enriched_dur = official.duration_seconds
                elif extract_ted_talk_slug(raw_url):
                    detected_platform = "ted"
                    ted_meta = fetch_ted_oembed_metadata(raw_url)
                    if ted_meta:
                        enriched_title = ted_meta.title
                        enriched_thumb = ted_meta.thumbnail_url
                elif extract_vimeo_video_id(raw_url):
                    detected_platform = "vimeo"
                    vimeo_meta = fetch_vimeo_oembed_metadata(raw_url)
                    if vimeo_meta:
                        enriched_title = vimeo_meta.title
                        enriched_thumb = vimeo_meta.thumbnail_url
                        enriched_dur = vimeo_meta.duration_seconds
            except Exception:
                pass
            upsert_recording_meta(
                recording_id=recording_id,
                original_filename=enriched_title,
                duration_seconds=enriched_dur,
                thumbnail_url=enriched_thumb,
                source_url=raw_url or None,
                platform=detected_platform,
                status="failed",
                processing_stage="failed",
                error_message=safe_msg,
            )
        else:
            upsert_recording_meta(
                recording_id=recording_id,
                status="failed",
                processing_stage="failed",
                error_message=safe_msg,
            )


def run_worker_loop(
    stop_event: Optional[threading.Event] = None,
    poll_interval: float = 1.0,
    worker_id: Optional[str] = None,
) -> None:
    """Continuously polls SQLite processing_jobs and processes tasks sequentially."""
    active_worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    init_recordings_table()
    init_jobs_table()
    requeue_interrupted_jobs()

    logger.info("EchoTrace durable background worker started (%s).", active_worker_id)
    while stop_event is None or not stop_event.is_set():
        try:
            job = claim_next_job(active_worker_id)
            if job is not None:
                process_single_job(job)
                continue
        except Exception as loop_err:
            logger.exception("Worker loop error: %s", loop_err)

        if stop_event is not None:
            stop_event.wait(poll_interval)
        else:
            time.sleep(poll_interval)

    logger.info("EchoTrace durable background worker stopped (%s).", active_worker_id)


def start_embedded_worker() -> None:
    """Starts the embedded durable worker daemon thread inside the web service process."""
    global _WORKER_STOP_EVENT, _WORKER_THREAD
    if not is_embedded_worker_enabled():
        logger.info("Embedded background worker disabled (ECHOTRACE_ENABLE_EMBEDDED_WORKER=false).")
        return
    with _WORKER_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return
        _WORKER_STOP_EVENT = threading.Event()
        _WORKER_THREAD = threading.Thread(
            target=run_worker_loop,
            args=(_WORKER_STOP_EVENT,),
            name="echotrace-embedded-worker",
            daemon=True,
        )
        _WORKER_THREAD.start()


def stop_embedded_worker(timeout: float = 3.0) -> None:
    global _WORKER_STOP_EVENT, _WORKER_THREAD
    with _WORKER_LOCK:
        if _WORKER_STOP_EVENT is not None:
            _WORKER_STOP_EVENT.set()
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            _WORKER_THREAD.join(timeout=timeout)
        _WORKER_THREAD = None
        _WORKER_STOP_EVENT = None


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    run_worker_loop()
