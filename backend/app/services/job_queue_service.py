import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional, Union

from app.services.registry_service import get_db_connection

logger = logging.getLogger(__name__)

DEFAULT_LEASE_SECONDS = 300.0

STAGE_PROGRESS_MAP = {
    "uploading": 5,
    "upload_completed": 18,
    "queued": 5,
    "validating_url": 10,
    "url_validated": 12,
    "fetching_metadata": 16,
    "fetching_video": 16,
    "fetching_transcript": 18,
    "metadata_retrieved": 22,
    "video_playable": 30,
    "requires_user_transcript": 30,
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
    "generating_embeddings": 86,
    "indexing": 92,
    "indexing_transcript": 92,
    "ready": 100,
    "completed": 100,
    "failed": 0,
}


def compute_stage_progress(status_val: Optional[str], stage: Optional[str], explicit_progress: Optional[int] = None) -> Optional[int]:
    if status_val == "ready" or stage in ("ready", "completed"):
        return 100
    if status_val == "failed" or stage == "failed":
        return None
    if status_val == "waiting_for_transcript":
        return 30
    if isinstance(explicit_progress, int) and not isinstance(explicit_progress, bool) and 0 <= explicit_progress <= 100:
        if stage in ("queued", "validating_url") and explicit_progress == 0:
            return STAGE_PROGRESS_MAP.get(stage or "queued", 5)
        return max(STAGE_PROGRESS_MAP.get(stage or "", 0), explicit_progress)
    if stage and stage in STAGE_PROGRESS_MAP:
        return STAGE_PROGRESS_MAP[stage]
    if status_val == "processing":
        return 15
    if status_val == "uploaded":
        return 5
    return None


def init_jobs_table(db_path: Optional[Union[str, Path]] = None) -> None:
    """Idempotently creates the persistent SQLite processing_jobs table and indexes."""
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS processing_jobs (
                    job_id TEXT PRIMARY KEY,
                    recording_id TEXT NOT NULL,
                    user_id TEXT,
                    job_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    progress_percent INTEGER NOT NULL DEFAULT 5,
                    stage_detail TEXT,
                    error_message TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 2,
                    lease_expires_at REAL,
                    worker_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON processing_jobs (status, created_at ASC);"
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def enqueue_job(
    recording_id: str,
    job_type: str,
    payload: Dict[str, Any],
    user_id: Optional[str] = None,
    stage: str = "queued",
    progress_percent: int = 5,
    stage_detail: Optional[str] = None,
    max_attempts: int = 2,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Inserts or resets a durable background job into processing_jobs."""
    init_jobs_table(db_path)
    now = time.time()
    clean_id = recording_id.strip()
    payload_str = json.dumps(payload or {}, ensure_ascii=False)

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO processing_jobs (
                    job_id, recording_id, user_id, job_type, payload_json,
                    status, stage, progress_percent, stage_detail, error_message,
                    attempts, max_attempts, lease_expires_at, worker_id,
                    created_at, updated_at, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, NULL, 0, ?, NULL, NULL, ?, ?, NULL, NULL)
                ON CONFLICT(job_id) DO UPDATE SET
                    job_type = excluded.job_type,
                    payload_json = excluded.payload_json,
                    status = 'queued',
                    stage = excluded.stage,
                    progress_percent = excluded.progress_percent,
                    stage_detail = excluded.stage_detail,
                    error_message = NULL,
                    attempts = 0,
                    max_attempts = excluded.max_attempts,
                    lease_expires_at = NULL,
                    worker_id = NULL,
                    updated_at = excluded.updated_at,
                    started_at = NULL,
                    finished_at = NULL;
                """,
                (
                    clean_id,
                    clean_id,
                    user_id,
                    job_type,
                    payload_str,
                    stage,
                    int(progress_percent),
                    stage_detail,
                    max(1, int(max_attempts)),
                    now,
                    now,
                ),
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    return get_job(clean_id, db_path=db_path) or {"job_id": clean_id, "recording_id": clean_id, "status": "queued", "stage": stage}


def get_job(job_id: str, db_path: Optional[Union[str, Path]] = None) -> Optional[Dict[str, Any]]:
    init_jobs_table(db_path)
    with get_db_connection(db_path) as conn:
        cursor = conn.execute("SELECT * FROM processing_jobs WHERE job_id = ?;", (job_id.strip(),))
        row = cursor.fetchone()
        if row is None:
            return None
        data = dict(row)
        try:
            data["payload"] = json.loads(data.get("payload_json") or "{}")
        except Exception:
            data["payload"] = {}
        return data


def requeue_interrupted_jobs(db_path: Optional[Union[str, Path]] = None) -> int:
    """Recovers running jobs left unfinished after a sudden process crash or restart."""
    init_jobs_table(db_path)
    now = time.time()
    recovered = 0
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            res = conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'queued',
                    stage = 'queued',
                    stage_detail = 'Resuming after server restart...',
                    lease_expires_at = NULL,
                    worker_id = NULL,
                    updated_at = ?
                WHERE status = 'running' AND attempts < max_attempts;
                """,
                (now,),
            )
            recovered = res.rowcount or 0
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
    if recovered:
        logger.info("Recovered %d interrupted background job(s) back to queue.", recovered)
    return recovered


def claim_next_job(
    worker_id: str,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    db_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically claims the next eligible queued or lease-expired job for execution."""
    init_jobs_table(db_path)
    now = time.time()
    lease_until = now + max(30.0, float(lease_seconds))
    claimed_id: Optional[str] = None

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            # Fail jobs whose lease expired and attempts are already exhausted
            expired_Exhausted = conn.execute(
                """
                SELECT job_id, recording_id FROM processing_jobs
                WHERE status = 'running' AND lease_expires_at IS NOT NULL
                  AND lease_expires_at < ? AND attempts >= max_attempts;
                """,
                (now,),
            ).fetchall()
            for row in expired_Exhausted:
                fail_msg = "Background job timed out or was interrupted after reaching maximum retry attempts."
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'failed', stage = 'failed', error_message = ?, updated_at = ?, finished_at = ?
                    WHERE job_id = ?;
                    """,
                    (fail_msg, now, now, row["job_id"]),
                )
                conn.execute(
                    """
                    UPDATE recordings_meta
                    SET status = 'failed', processing_stage = 'failed', error_message = ?, updated_at = ?
                    WHERE recording_id = ? AND status = 'processing';
                    """,
                    (fail_msg, now, row["recording_id"]),
                )

            candidate = conn.execute(
                """
                SELECT job_id FROM processing_jobs
                WHERE status = 'queued'
                   OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < ? AND attempts < max_attempts)
                ORDER BY created_at ASC
                LIMIT 1;
                """,
                (now,),
            ).fetchone()

            if candidate is not None:
                claimed_id = str(candidate["job_id"])
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'running',
                        attempts = attempts + 1,
                        worker_id = ?,
                        lease_expires_at = ?,
                        started_at = COALESCE(started_at, ?),
                        updated_at = ?
                    WHERE job_id = ?;
                    """,
                    (worker_id, lease_until, now, now, claimed_id),
                )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    return get_job(claimed_id, db_path=db_path) if claimed_id else None


def update_job_payload(
    job_id: str,
    payload_patch: Dict[str, Any],
    db_path: Optional[Union[str, Path]] = None,
) -> None:
    """Safely merges fields into payload_json (e.g., supadata_job_id) so restarts resume cleanly."""
    init_jobs_table(db_path)
    now = time.time()
    clean_id = job_id.strip()
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT payload_json FROM processing_jobs WHERE job_id = ?;",
                (clean_id,),
            ).fetchone()
            existing_payload: Dict[str, Any] = {}
            if row is not None:
                try:
                    loaded = json.loads(row["payload_json"] or "{}")
                    if isinstance(loaded, dict):
                        existing_payload = loaded
                except Exception:
                    existing_payload = {}
            merged = {**existing_payload, **(payload_patch or {})}
            conn.execute(
                "UPDATE processing_jobs SET payload_json = ?, updated_at = ? WHERE job_id = ?;",
                (json.dumps(merged, ensure_ascii=False), now, clean_id),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def update_job_progress(
    job_id: str,
    stage: Optional[str] = None,
    progress_percent: Optional[int] = None,
    stage_detail: Optional[str] = None,
    extend_lease_seconds: float = DEFAULT_LEASE_SECONDS,
    db_path: Optional[Union[str, Path]] = None,
) -> None:
    """Extends the worker lease and persists current stage + percentage across job and recording metadata."""
    init_jobs_table(db_path)
    now = time.time()
    lease_until = now + max(30.0, float(extend_lease_seconds))
    clean_id = job_id.strip()

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            updates = ["updated_at = ?", "lease_expires_at = ?"]
            params = [now, lease_until]
            if stage is not None:
                updates.append("stage = ?")
                params.append(stage)
            if progress_percent is not None:
                clamped = max(0, min(100, int(progress_percent)))
                updates.append("progress_percent = ?")
                params.append(clamped)
            if stage_detail is not None:
                updates.append("stage_detail = ?")
                params.append(stage_detail)
            params.append(clean_id)
            conn.execute(
                f"UPDATE processing_jobs SET {', '.join(updates)} WHERE job_id = ?;",
                tuple(params),
            )

            if stage is not None:
                conn.execute(
                    "UPDATE recordings_meta SET processing_stage = ?, updated_at = ? WHERE recording_id = ?;",
                    (stage, now, clean_id),
                )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def complete_job(
    job_id: str,
    stage_detail: Optional[str] = "Completed",
    db_path: Optional[Union[str, Path]] = None,
) -> None:
    init_jobs_table(db_path)
    now = time.time()
    clean_id = job_id.strip()
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'completed',
                    stage = 'completed',
                    progress_percent = 100,
                    stage_detail = ?,
                    error_message = NULL,
                    lease_expires_at = NULL,
                    updated_at = ?,
                    finished_at = ?
                WHERE job_id = ?;
                """,
                (stage_detail, now, now, clean_id),
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def fail_job(
    job_id: str,
    error_message: str,
    retryable: bool = False,
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    """
    Marks a job failed or requeues it cleanly if retryable and attempts remain.
    Returns True if requeued for automatic resume, False if permanently failed.
    """
    now = time.time()
    clean_id = job_id.strip()
    requeued = False
    init_jobs_table(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT attempts, max_attempts FROM processing_jobs WHERE job_id = ?;",
                (clean_id,),
            ).fetchone()
            attempts = int(row["attempts"]) if row else 1
            max_attempts = int(row["max_attempts"]) if row else 1

            if retryable and attempts < max_attempts:
                requeued = True
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'queued',
                        stage = 'queued',
                        stage_detail = ?,
                        error_message = ?,
                        lease_expires_at = NULL,
                        worker_id = NULL,
                        updated_at = ?
                    WHERE job_id = ?;
                    """,
                    (
                        f"Temporary interruption — resuming automatically (attempt {attempts + 1}/{max_attempts})...",
                        error_message,
                        now,
                        clean_id,
                    ),
                )
                conn.execute(
                    "UPDATE recordings_meta SET status = 'processing', processing_stage = 'queued', updated_at = ? WHERE recording_id = ?;",
                    (now, clean_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'failed',
                        stage = 'failed',
                        error_message = ?,
                        lease_expires_at = NULL,
                        updated_at = ?,
                        finished_at = ?
                    WHERE job_id = ?;
                    """,
                    (error_message, now, now, clean_id),
                )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    return requeued
