import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
from fastapi import HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.services.registry_service import resolve_data_dir

# Configure module logger for server-side error diagnostics
logger = logging.getLogger(__name__)

# ---------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------
VIDEO_UPLOAD_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
AUDIO_UPLOAD_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}
CORE_PIPELINE_EXTENSIONS = {".mp4", ".mp3", ".wav", ".m4a"}

# Allow common user-uploaded video and audio formats (non-core formats normalize safely via FFmpeg)
ALLOWED_EXTENSIONS = VIDEO_UPLOAD_EXTENSIONS | AUDIO_UPLOAD_EXTENSIONS

# Configurable upload limit (default 1024 MB = 1 GB to handle multi-hour HD recordings)
DEFAULT_MAX_UPLOAD_SIZE_MB = 1024
_INITIAL_MAX_FILE_SIZE_BYTES = DEFAULT_MAX_UPLOAD_SIZE_MB * 1024 * 1024
MAX_FILE_SIZE_BYTES = _INITIAL_MAX_FILE_SIZE_BYTES


def get_max_upload_size_mb() -> int:
    """Resolve configured maximum local upload size in MB from MAX_UPLOAD_SIZE_MB env var."""
    if MAX_FILE_SIZE_BYTES != _INITIAL_MAX_FILE_SIZE_BYTES:
        return max(1, int(MAX_FILE_SIZE_BYTES // (1024 * 1024)))
    raw = os.getenv("MAX_UPLOAD_SIZE_MB", "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed >= 1:
                return parsed
        except ValueError:
            logger.warning("Invalid MAX_UPLOAD_SIZE_MB=%r; using default %d MB.", raw, DEFAULT_MAX_UPLOAD_SIZE_MB)
    return DEFAULT_MAX_UPLOAD_SIZE_MB


def get_max_upload_size_bytes() -> int:
    """Resolve configured maximum local upload size in bytes."""
    if MAX_FILE_SIZE_BYTES != _INITIAL_MAX_FILE_SIZE_BYTES:
        return int(MAX_FILE_SIZE_BYTES)
    return get_max_upload_size_mb() * 1024 * 1024

# Chunk size for streaming file writes (4 Megabytes at a time keeps RAM tiny and cuts syscalls 4x)
CHUNK_SIZE_BYTES = 4 * 1024 * 1024  # 4 MB

# Default chunk size for browser multi-part chunked upload requests (16 MB reduces round trips while staying well under Cloudflare's 100 MB limit)
CHUNKED_UPLOAD_CHUNK_BYTES = 16 * 1024 * 1024  # 16 MB

# Base directory resolution:
# __file__ gives us the path to this file: backend/app/services/media_service.py
# .parent -> services/
# .parent.parent -> app/
# .parent.parent.parent -> backend/
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

# Destination directories under ECHOTRACE_DATA_DIR (defaults to backend/data/)
UPLOAD_DIR = resolve_data_dir() / "uploads"
PROCESSED_DIR = resolve_data_dir() / "processed"
_INITIAL_UPLOAD_DIR = UPLOAD_DIR
_INITIAL_PROCESSED_DIR = PROCESSED_DIR


def get_upload_dir() -> Path:
    """Resolve the uploads directory (honoring test patches and ECHOTRACE_DATA_DIR)."""
    if UPLOAD_DIR != _INITIAL_UPLOAD_DIR:
        return Path(UPLOAD_DIR)
    return resolve_data_dir() / "uploads"


def get_processed_dir() -> Path:
    """Resolve the processed media directory (honoring test patches and ECHOTRACE_DATA_DIR)."""
    if PROCESSED_DIR != _INITIAL_PROCESSED_DIR:
        return Path(PROCESSED_DIR)
    return resolve_data_dir() / "processed"

# Regex for safe recording ID: alphanumeric, dash, underscore, 1..64 chars
SAFE_RECORDING_ID_REGEX = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def sanitize_error_message(error: Union[Exception, str, None]) -> Optional[str]:
    """
    Sanitizes raw backend exceptions or error strings before returning them to clients or storing
    them in user-facing metadata.

    Protects against leaking:
    - API keys and tokens (e.g. gsk_*, sk-*, AIzaSy*, etc.)
    - Local filesystem paths (e.g. D:\\..., C:\\..., /home/..., /tmp/...)
    - Internal database connection strings or passwords (e.g. DATABASE_PASSWORD=...)
    - Stack traces, Python exception classes, and provider internal server codes

    Preserves actionable, user-understandable diagnostic categories.
    """
    if error is None:
        return None

    raw = str(error).strip()
    if not raw:
        return "An unknown error occurred during recording processing."

    raw_lower = raw.lower()

    # 1. YouTube platform policy / server access block / unavailability
    if "youtube restricts automated access from this server" in raw_lower:
        return (
            "YouTube restricts automated access from this server. "
            "You can still use the embedded player and import a transcript file or upload the video directly."
        )
    if "youtube" in raw_lower and ("youtube downloading is restricted" in raw_lower or "unauthorized scraping" in raw_lower):
        return "YouTube downloading is restricted. Please save the audio/video file locally and upload it directly."
    if (
        "youtube blocked server access" in raw_lower
        or "youtube restricts automated server downloads" in raw_lower
        or "confirm you're not a bot" in raw_lower
        or "sign in to confirm you're not a bot" in raw_lower
        or "sign in to confirm you’re not a bot" in raw_lower
        or "blocked automated access" in raw_lower
    ):
        return (
            "YouTube restricts automated server downloads from this cloud host. Playback uses the embedded "
            "YouTube player; authorized captions work for videos you manage via Google OAuth, and other videos "
            "use Import Transcript (.srt, .vtt, or pasted text) or Upload Video File."
        )
    if (
        "was not found or is no longer available" in raw_lower
        or "is private or unavailable" in raw_lower
    ):
        return "This video is private or unavailable."

    if (
        "supadata" in raw_lower
        or "no native youtube captions" in raw_lower
        or "native captions are unavailable" in raw_lower
    ):
        clean_supa = re.sub(r"\b(sd_|gsk_|sk-|AIzaSy)[a-zA-Z0-9_\-]{8,}\b", "[REDACTED_API_KEY]", raw)
        clean_supa = re.sub(r"(?i)(password|secret|token|api_key|x-api-key)\s*[:=]\s*[^\s;,]+", r"\1=[REDACTED]", clean_supa)
        return clean_supa[:280]

    # 2. TED Talk platform restriction (word-boundary match so words like 'restricted' or 'automated' never match)
    if re.search(r"\bted\b|ted\.com|ted talk", raw_lower) and (
        "restricted" in raw_lower or "licensing" in raw_lower or "terms" in raw_lower or "embed" in raw_lower
    ):
        return (
            "TED Talk ingestion is restricted by licensing or host access terms. Playback uses the official TED "
            "embedded player where permitted — import an authorized transcript (.srt, .vtt, or pasted text) "
            "or upload an authorized audio/video file directly."
        )

    # 3. SSRF / Private network blocking
    if "restricted" in raw_lower and ("ip address" in raw_lower or "private" in raw_lower or "internal" in raw_lower or "ssrf" in raw_lower):
        return "The provided URL resolves to a restricted or private network address and cannot be accessed."

    # 4. File size, duration limits, disk space, live streams, and timeouts
    if "no space left" in raw_lower or "disk space" in raw_lower:
        return "Insufficient temporary disk space on server while processing this recording."
    if "maximum duration" in raw_lower or ("duration" in raw_lower and "exceeds" in raw_lower):
        return "Media duration exceeds the maximum allowed limit of 3 hours (10,800 seconds)."
    if "exceed" in raw_lower and ("size" in raw_lower or "limit" in raw_lower or "mb" in raw_lower or "bytes" in raw_lower):
        return "The media file exceeds the maximum allowed file size limit."
    if "live stream" in raw_lower or "livestream" in raw_lower:
        return "Live streams are not supported for URL ingestion."
    if "timed out" in raw_lower or "timeout" in raw_lower:
        return "The download or processing operation timed out. Please try again."

    # 4b. DRM / Auth / Access restrictions
    if "drm" in raw_lower or "encrypted" in raw_lower:
        return "This media is DRM-protected and cannot be downloaded."
    if any(
        term in raw_lower
        for term in (
            "is private, restricted",
            "private video",
            "login required",
            "paywall",
            "members-only",
            "authentication required",
            "age-restricted",
            "geo-restricted",
            "unavailable in your country",
        )
    ):
        return "This video is private, restricted, or unavailable."
    if "temporarily unavailable" in raw_lower or "rate limit" in raw_lower or "429" in raw_lower:
        return "The remote source is temporarily unavailable or rate-limited. Please try again later."

    # 5. Empty media
    if "empty (0 bytes)" in raw_lower or "is empty" in raw_lower or "empty file" in raw_lower:
        return "The provided media file is empty (0 bytes)."

    # 6. Unsupported / corrupted media format
    if "unsupported" in raw_lower or "signature is invalid" in raw_lower or "magic bytes" in raw_lower or "mismatched media" in raw_lower:
        return "The media file format is unsupported or corrupted. Supported formats include MP4, MOV, MKV, WebM, AVI, M4V, MP3, WAV, M4A, OGG, FLAC, and AAC."

    # 7. Audio processing / segmentation / duration
    if "duration" in raw_lower and ("zero" in raw_lower or "negative" in raw_lower or "non-finite" in raw_lower or "invalid" in raw_lower):
        return "The media file contains invalid or unreadable audio duration."
    if "segmentation" in raw_lower or "ffmpeg" in raw_lower or "ffprobe" in raw_lower or "audio extraction" in raw_lower:
        return "Audio extraction or segmentation failed. The media file may be corrupted or unreadable."

    # 8. Transcription service failures
    if "whisper" in raw_lower or "groq" in raw_lower or "transcription" in raw_lower:
        return "Speech transcription failed. Please check your transcription service or try again later."

    # 9. Embedding / ChromaDB / Vector Store
    if "daily quota exceeded" in raw_lower or ("gemini" in raw_lower and "quota" in raw_lower):
        return "Gemini embedding quota exceeded. Please try again after the quota resets or check your Gemini API plan."
    if "chroma" in raw_lower or "embedding" in raw_lower or "gemini" in raw_lower or "vector" in raw_lower:
        return "Failed to generate embeddings or index recording into the vector database."

    # 10. General sanitized fallback: strip sensitive patterns
    sanitized = raw

    # Strip API keys
    sanitized = re.sub(r"\b(sd_|gsk_|sk-|AIzaSy)[a-zA-Z0-9_\-]{8,}\b", "[REDACTED_API_KEY]", sanitized)
    # Strip database credentials / passwords
    sanitized = re.sub(r"(?i)(password|secret|token|api_key)\s*=\s*[^\s;,]+", r"\1=[REDACTED]", sanitized)
    # Strip Windows & Unix filesystem paths
    sanitized = re.sub(r"[A-Za-z]:\\[a-zA-Z0-9_\-\.\\]+", "[PATH]", sanitized)
    sanitized = re.sub(r"(?:/[a-zA-Z0-9_\-\.]+){2,}", "[PATH]", sanitized)

    # If the message still looks like an unhandled traceback or internal exception
    if any(term in sanitized.lower() for term in ["traceback", "syntaxerror", "connection refused", "internal-db"]):
        return "An unexpected server error occurred during processing."

    if len(sanitized) > 200:
        sanitized = sanitized[:197] + "..."

    return sanitized


def validate_recording_id(recording_id: str) -> str:
    """
    Validates that a recording ID consists strictly of alphanumeric characters,
    hyphens, or underscores, defending against path traversal attacks.
    """
    if isinstance(recording_id, bool) or not isinstance(recording_id, str):
        raise ValueError("recording_id must be a string.")
    clean = recording_id.strip()
    if not clean or not SAFE_RECORDING_ID_REGEX.match(clean):
        raise ValueError(f"Invalid recording_id '{recording_id}'. Must be 1-64 alphanumeric/dash/underscore characters.")
    return clean


def get_media_file_path(recording_id: str) -> Optional[Path]:
    """
    Safely locates the media file on disk for a given recording_id.
    Inspects uploads (and processed as fallback).
    Prevents path traversal by strictly validating the recording_id.
    """
    clean_id = validate_recording_id(recording_id)
    upload_dir = get_upload_dir()
    processed_dir = get_processed_dir()

    # 1. Search uploads directory for matching allowed media extensions
    if upload_dir.is_dir():
        upload_root = upload_dir.resolve()
        for ext in sorted(ALLOWED_EXTENSIONS):
            candidate = (upload_dir / f"{clean_id}{ext}").resolve()
            # Guard against path traversal escaping upload directory
            if candidate.is_file() and upload_root in candidate.parents:
                return candidate

    # 2. Search processed directory fallback (e.g. for extracted WAVs)
    if processed_dir.is_dir():
        processed_root = processed_dir.resolve()
        candidate_wav = (processed_dir / f"{clean_id}.wav").resolve()
        if candidate_wav.is_file() and processed_root in candidate_wav.parents:
            return candidate_wav

    return None


def init_recordings_table(db_path: Optional[Union[str, Path]] = None) -> None:
    """
    Initializes the recordings_meta table in the registry database if not already present.
    """
    from app.services.registry_service import get_db_connection

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS recordings_meta (
                    recording_id TEXT PRIMARY KEY,
                    original_filename TEXT NOT NULL,
                    saved_filename TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    duration_seconds REAL,
                    chunk_count INTEGER DEFAULT 0,
                    error_message TEXT,
                    processing_stage TEXT,
                    source_url TEXT,
                    thumbnail_url TEXT,
                    platform TEXT,
                    owner_user_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            # Idempotently migrate existing tables missing new metadata columns
            col_cursor = conn.execute("PRAGMA table_info(recordings_meta);")
            existing_cols = {row["name"] for row in col_cursor.fetchall()}
            for col_name, col_type in (
                ("processing_stage", "TEXT"),
                ("source_url", "TEXT"),
                ("thumbnail_url", "TEXT"),
                ("platform", "TEXT"),
                ("owner_user_id", "TEXT"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE recordings_meta ADD COLUMN {col_name} {col_type};")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_recordings_meta_owner "
                "ON recordings_meta (owner_user_id, created_at DESC);"
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def upsert_recording_meta(
    recording_id: str,
    original_filename: Optional[str] = None,
    saved_filename: Optional[str] = None,
    media_type: Optional[str] = None,
    file_size: Optional[int] = None,
    status: Optional[str] = None,
    duration_seconds: Optional[float] = None,
    chunk_count: Optional[int] = None,
    error_message: Optional[str] = None,
    processing_stage: Optional[str] = None,
    source_url: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
    platform: Optional[str] = None,
    owner_user_id: Optional[str] = None,
    clear_error: bool = False,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Inserts or updates metadata for a recording in the SQLite recordings_meta table.
    """
    from app.services.registry_service import get_db_connection

    clean_id = validate_recording_id(recording_id)
    init_recordings_table(db_path)
    now = time.time()
    clean_err = sanitize_error_message(error_message) if error_message is not None else None

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cursor = conn.execute(
                "SELECT * FROM recordings_meta WHERE recording_id = ?;",
                (clean_id,),
            )
            existing = cursor.fetchone()

            if existing is None:
                orig_fn = original_filename or f"{clean_id}.mp4"
                saved_fn = saved_filename or orig_fn
                m_type = media_type or ("video" if saved_fn.endswith(".mp4") else "audio")
                f_size = file_size or 0
                st = status or "processing"

                conn.execute(
                    """
                    INSERT INTO recordings_meta (
                        recording_id, original_filename, saved_filename, media_type,
                        file_size, status, duration_seconds, chunk_count, error_message,
                        processing_stage, source_url, thumbnail_url, platform, owner_user_id,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        clean_id,
                        orig_fn,
                        saved_fn,
                        m_type,
                        f_size,
                        st,
                        duration_seconds,
                        chunk_count or 0,
                        clean_err,
                        processing_stage,
                        source_url,
                        thumbnail_url,
                        platform,
                        owner_user_id,
                        now,
                        now,
                    ),
                )
            else:
                updates = ["updated_at = ?"]
                params: List[Any] = [now]

                if original_filename is not None:
                    updates.append("original_filename = ?")
                    params.append(original_filename)
                if saved_filename is not None:
                    updates.append("saved_filename = ?")
                    params.append(saved_filename)
                if media_type is not None:
                    updates.append("media_type = ?")
                    params.append(media_type)
                if file_size is not None:
                    updates.append("file_size = ?")
                    params.append(file_size)
                if status is not None:
                    updates.append("status = ?")
                    params.append(status)
                if duration_seconds is not None:
                    updates.append("duration_seconds = ?")
                    params.append(duration_seconds)
                if chunk_count is not None:
                    updates.append("chunk_count = ?")
                    params.append(chunk_count)
                if clear_error:
                    updates.append("error_message = NULL")
                elif error_message is not None:
                    updates.append("error_message = ?")
                    params.append(clean_err)
                if processing_stage is not None:
                    updates.append("processing_stage = ?")
                    params.append(processing_stage)
                if source_url is not None:
                    updates.append("source_url = ?")
                    params.append(source_url)
                if thumbnail_url is not None:
                    updates.append("thumbnail_url = ?")
                    params.append(thumbnail_url)
                if platform is not None:
                    updates.append("platform = ?")
                    params.append(platform)

                params.append(clean_id)
                conn.execute(
                    f"UPDATE recordings_meta SET {', '.join(updates)} WHERE recording_id = ?;",
                    tuple(params),
                )

            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    meta = get_recording_meta(clean_id, db_path=db_path)
    return meta or {}


def find_recording_by_source_url(
    source_url: str,
    statuses: Tuple[str, ...] = ("processing", "ready"),
    owner_user_id: Optional[str] = None,
    db_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Finds an existing recording matching the given source_url scoped strictly to owner_user_id
    when provided, preventing cross-user data leakage or duplicate downloads within one account.
    """
    from app.services.registry_service import get_db_connection

    clean_url = (source_url or "").strip()
    if not clean_url:
        return None

    init_recordings_table(db_path)
    placeholders = ", ".join("?" for _ in statuses)
    with get_db_connection(db_path) as conn:
        if owner_user_id is not None:
            cursor = conn.execute(
                f"SELECT * FROM recordings_meta WHERE source_url = ? AND owner_user_id = ? "
                f"AND status IN ({placeholders}) ORDER BY created_at DESC LIMIT 1;",
                (clean_url, owner_user_id, *statuses),
            )
        else:
            cursor = conn.execute(
                f"SELECT * FROM recordings_meta WHERE source_url = ? AND status IN ({placeholders}) "
                f"ORDER BY created_at DESC LIMIT 1;",
                (clean_url, *statuses),
            )
        row = cursor.fetchone()
        if row is not None:
            return dict(row)

        # Fallback: match YouTube video ID or TED talk slug across URL variants (e.g. youtu.be vs watch?v=)
        from app.services.url_ingestion_service import extract_youtube_video_id
        from app.services.url_providers import extract_ted_talk_slug

        yt_vid = extract_youtube_video_id(clean_url)
        ted_slug = extract_ted_talk_slug(clean_url) if not yt_vid else None
        if yt_vid or ted_slug:
            if owner_user_id is not None:
                cands = conn.execute(
                    f"SELECT * FROM recordings_meta WHERE owner_user_id = ? AND status IN ({placeholders}) "
                    "AND source_url IS NOT NULL ORDER BY created_at DESC;",
                    (owner_user_id, *statuses),
                ).fetchall()
            else:
                cands = conn.execute(
                    f"SELECT * FROM recordings_meta WHERE status IN ({placeholders}) "
                    "AND source_url IS NOT NULL ORDER BY created_at DESC;",
                    (*statuses,),
                ).fetchall()
            for cand in cands:
                cand_url = str(cand["source_url"] or "")
                if yt_vid and extract_youtube_video_id(cand_url) == yt_vid:
                    return dict(cand)
                if ted_slug and extract_ted_talk_slug(cand_url) == ted_slug:
                    return dict(cand)

        return None


def get_recording_meta(
    recording_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Retrieves metadata for a specific recording ID from recordings_meta.
    Falls back to detecting files on disk and active versions if no metadata row exists.
    """
    from app.services.registry_service import get_active_version, get_db_connection

    clean_id = validate_recording_id(recording_id)
    init_recordings_table(db_path)

    with get_db_connection(db_path) as conn:
        cursor = conn.execute(
            "SELECT * FROM recordings_meta WHERE recording_id = ?;",
            (clean_id,),
        )
        row = cursor.fetchone()
        if row is not None:
            return dict(row)

    # Fallback: check if media file exists on disk
    media_path = get_media_file_path(clean_id)
    if media_path and media_path.is_file():
        active_ver = None
        try:
            active_ver = get_active_version(clean_id, db_path=db_path)
        except Exception:
            pass

        return {
            "recording_id": clean_id,
            "original_filename": media_path.name,
            "saved_filename": media_path.name,
            "media_type": "video" if media_path.suffix.lower() == ".mp4" else "audio",
            "file_size": media_path.stat().st_size,
            "status": "ready" if active_ver is not None else "uploaded",
            "duration_seconds": None,
            "chunk_count": 0,
            "error_message": None,
            "created_at": media_path.stat().st_ctime,
            "updated_at": media_path.stat().st_mtime,
        }

    return None


def list_recordings_meta(
    owner_user_id: Optional[str] = None,
    db_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    """
    Lists recorded media metadata, scoped to owner_user_id when provided,
    sorted by creation timestamp descending.
    """
    from app.services.registry_service import get_db_connection

    init_recordings_table(db_path)

    with get_db_connection(db_path) as conn:
        if owner_user_id is not None:
            cursor = conn.execute(
                "SELECT * FROM recordings_meta WHERE owner_user_id = ? ORDER BY created_at DESC;",
                (owner_user_id,),
            )
        else:
            cursor = conn.execute(
                "SELECT * FROM recordings_meta ORDER BY created_at DESC;"
            )
        return [dict(row) for row in cursor.fetchall()]


def get_recording_transcript_chunks(
    recording_id: str,
    db_path: Optional[Union[str, Path]] = None,
    collection: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Retrieves all transcript chunks for a recording from ChromaDB, filtered by active version.
    Returns chronologically sorted chunks with formatted time ranges.
    """
    from app.services.rag_service import format_timestamp_range
    from app.services.registry_service import get_active_version
    from app.services.vector_store_service import get_vector_collection

    clean_id = validate_recording_id(recording_id)
    target_col = collection if collection is not None else get_vector_collection()

    active_ver = None
    try:
        active_ver = get_active_version(clean_id, db_path=db_path)
    except Exception as exc:
        logger.warning("Could not resolve active version for transcript retrieval: %s", exc)

    where_filter: Dict[str, Any]
    if active_ver is not None:
        where_filter = {
            "$and": [
                {"recording_id": clean_id},
                {"version": active_ver},
            ]
        }
    else:
        where_filter = {"recording_id": clean_id}

    try:
        raw = target_col.get(
            where=where_filter,
            include=["documents", "metadatas"],
        )
    except Exception as exc:
        logger.error("ChromaDB get failed for recording '%s': %s", clean_id, exc)
        return []

    ids = raw.get("ids") or []
    docs = raw.get("documents") or []
    metas = raw.get("metadatas") or []

    chunks: List[Dict[str, Any]] = []
    for idx, chunk_id in enumerate(ids):
        doc = docs[idx] if idx < len(docs) else ""
        meta = metas[idx] if idx < len(metas) else {}
        if not isinstance(meta, dict):
            continue

        start = float(meta.get("start", 0.0))
        end = float(meta.get("end", 0.0))

        try:
            time_range = format_timestamp_range(start, end)
        except Exception:
            time_range = f"{start:.1f}s–{end:.1f}s"

        chunks.append({
            "chunk_id": str(chunk_id),
            "recording_id": clean_id,
            "chunk_index": int(meta.get("chunk_index", idx)),
            "start": start,
            "end": end,
            "timestamp_range": time_range,
            "text": str(doc).strip(),
            "segment_count": int(meta.get("segment_count", 1)),
        })

    # Sort chunks chronologically
    chunks.sort(key=lambda c: (c["start"], c["end"], c["chunk_index"]))
    return chunks


def delete_recording_data(
    recording_id: str,
    db_path: Optional[Union[str, Path]] = None,
    collection: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Safely and idempotently removes a recording and all its associated artifacts:
    1. Validates recording_id to defend against path traversal.
    2. Checks recording status; aborts if currently 'processing'.
    3. Prunes ChromaDB vector embeddings scoped strictly to this recording_id.
    4. Removes SQLite metadata and version records (recordings_meta, recording_versions, ingestion_versions).
    5. Removes uploaded and processed media files belonging to the recording.
    """
    from app.services.registry_service import acquire_recording_lock, get_db_connection
    from app.services.vector_store_service import get_vector_collection

    clean_id = validate_recording_id(recording_id)
    init_recordings_table(db_path)

    # 1. Acquire recording lock to prevent race conditions with ongoing operations
    with acquire_recording_lock(clean_id):
        # 2. Check metadata
        meta = get_recording_meta(clean_id, db_path=db_path)
        if meta and meta.get("status") == "processing":
            raise ValueError(f"Cannot delete recording '{clean_id}' while it is actively processing.")

        # 3. Clean up ChromaDB vectors for this recording
        try:
            target_col = collection if collection is not None else get_vector_collection()
            existing_chunks = target_col.get(where={"recording_id": clean_id})
            chunk_ids = existing_chunks.get("ids", []) if existing_chunks else []
            if chunk_ids:
                logger.info("Deleting %d vector chunk(s) for recording '%s'...", len(chunk_ids), clean_id)
                target_col.delete(ids=chunk_ids)
        except Exception as chroma_err:
            logger.warning("Error pruning ChromaDB vectors for recording '%s': %s", clean_id, chroma_err)

        # 4. Clean up SQLite metadata and registry tables
        with get_db_connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table';")
                existing_tables = {row["name"] for row in cursor.fetchall()}

                if "recordings_meta" in existing_tables:
                    conn.execute("DELETE FROM recordings_meta WHERE recording_id = ?;", (clean_id,))
                if "recording_versions" in existing_tables:
                    conn.execute("DELETE FROM recording_versions WHERE recording_id = ?;", (clean_id,))
                if "ingestion_versions" in existing_tables:
                    conn.execute("DELETE FROM ingestion_versions WHERE recording_id = ?;", (clean_id,))
                if "qa_history" in existing_tables:
                    conn.execute("DELETE FROM qa_history WHERE recording_id = ?;", (clean_id,))
                conn.execute("COMMIT;")
                logger.info("Deleted SQLite records for recording '%s'.", clean_id)
            except Exception as db_err:
                conn.execute("ROLLBACK;")
                logger.error("Failed to delete SQLite records for recording '%s': %s", clean_id, db_err)
                raise

        # 5. Clean up media and temporary files strictly scoped to this recording_id
        removed_files: List[str] = []
        upload_dir = get_upload_dir()
        processed_dir = get_processed_dir()

        # Check uploads directory
        if upload_dir.is_dir():
            upload_dir_resolved = upload_dir.resolve()
            for ext in ALLOWED_EXTENSIONS | {".media", ".bin"}:
                for prefix in (clean_id, f"tmp_{clean_id}"):
                    candidate = (upload_dir / f"{prefix}{ext}").resolve()
                    if candidate.is_file() and upload_dir_resolved in candidate.parents:
                        try:
                            candidate.unlink()
                            removed_files.append(candidate.name)
                        except Exception as unlink_err:
                            logger.warning("Failed to unlink '%s': %s", candidate, unlink_err)

        # Check processed directory
        if processed_dir.is_dir():
            proc_dir_resolved = processed_dir.resolve()
            # Direct extracted audio file
            candidate_wav = (processed_dir / f"{clean_id}.wav").resolve()
            if candidate_wav.is_file() and proc_dir_resolved in candidate_wav.parents:
                try:
                    candidate_wav.unlink()
                    removed_files.append(candidate_wav.name)
                except Exception as unlink_err:
                    logger.warning("Failed to unlink '%s': %s", candidate_wav, unlink_err)

            # Segmented files if any
            for seg_file in processed_dir.glob(f"{clean_id}_seg_*.wav"):
                seg_resolved = seg_file.resolve()
                if seg_resolved.is_file() and proc_dir_resolved in seg_resolved.parents:
                    try:
                        seg_resolved.unlink()
                        removed_files.append(seg_resolved.name)
                    except Exception as unlink_err:
                        logger.warning("Failed to unlink segment '%s': %s", seg_resolved, unlink_err)

        return {
            "success": True,
            "recording_id": clean_id,
            "message": f"Recording '{clean_id}' successfully deleted.",
            "removed_files": removed_files,
        }


async def save_uploaded_media(file: UploadFile) -> Dict[str, Any]:
    """
    Saves an uploaded audio or video file securely in chunks to disk.

    Key Features:
    1. Validates that the file extension is allowed (.mp3, .wav, .mp4, .m4a).
    2. Enforces a maximum file size limit (100 MB) during stream writing.
    3. Replaces user-provided filenames with a secure, unique UUID to prevent
       path-traversal attacks and filename collisions.
    4. Writes in 1 MB chunks to prevent loading large media into RAM all at once.
    5. Leverages Python context manager ('with open') to ensure file handles
       are automatically closed before cleanup.
    6. Automatically removes any partially written file if an exception occurs.
    7. Keeps server-side error logging detailed while returning safe, generic
       messages to API clients to prevent leaking filesystem details.
    8. Guarantees that the uploaded file handle is closed in all scenarios.

    Args:
        file (UploadFile): The FastAPI uploaded file object from the request.

    Returns:
        Dict[str, Any]: Internal service metadata containing:
            - saved_filename: The generated UUID filename stored on disk.
            - original_filename: The client's original uploaded filename.
            - file_size: Total bytes written to disk.
            - media_type: "audio" or "video" (useful for downstream FFmpeg processing).
            - file_path: Absolute path to the saved file on the filesystem (internal use).

    Raises:
        HTTPException (400): If the file has an unsupported extension, empty payload, or missing name.
        HTTPException (413): If the file size exceeds the configured limit.
        HTTPException (500): If an unexpected filesystem or I/O error occurs.
    """
    original_filename = Path(file.filename or "").name

    # 1. Validate file extension (case-insensitive)
    file_extension = Path(original_filename).suffix.lower()
    if not file_extension or file_extension not in ALLOWED_EXTENSIONS:
        allowed_list = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{file_extension}'. Allowed formats are: {allowed_list}",
        )

    # 2. Determine general media type ("video" for all video extensions, else "audio")
    media_type = "video" if file_extension in VIDEO_UPLOAD_EXTENSIONS else "audio"

    # 3. Generate a secure, unique filename using uuid4
    unique_filename = f"{uuid.uuid4()}{file_extension}"

    # 4. Ensure the destination upload directory exists (<ECHOTRACE_DATA_DIR>/uploads/)
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    destination_path = upload_dir / unique_filename

    max_bytes = get_max_upload_size_bytes()
    max_mb = max(1, round(max_bytes / (1024 * 1024)))
    total_bytes_written = 0

    try:
        # Stream straight to disk inside FastAPI's threadpool (keeps event loop responsive
        # and cuts per-chunk coroutine switches while preserving 4 MB peak RAM and 413 checks).
        raw_file = getattr(file, "file", None)
        if raw_file is not None and callable(getattr(raw_file, "read", None)):
            total_bytes_written = await run_in_threadpool(
                _copy_sync_stream_bounded,
                raw_file,
                destination_path,
                max_bytes,
                CHUNK_SIZE_BYTES,
                f"File size exceeds the {max_mb} MB upload limit.",
            )
        else:
            with open(destination_path, "wb", buffering=CHUNK_SIZE_BYTES) as buffer:
                while True:
                    chunk = await file.read(CHUNK_SIZE_BYTES)
                    if not chunk:
                        break
                    total_bytes_written += len(chunk)
                    if total_bytes_written > max_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"File size exceeds the {max_mb} MB upload limit.",
                        )
                    await run_in_threadpool(buffer.write, chunk)

        if total_bytes_written == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The uploaded file is empty (0 bytes).",
            )

    except HTTPException:
        # If an HTTPException occurred (e.g. 413 limit exceeded), delete the partially written file
        if destination_path.exists():
            destination_path.unlink()
        raise

    except Exception as exc:
        # Clean up partial file on any unexpected disk / network write failure
        if destination_path.exists():
            destination_path.unlink()

        # Log the full traceback on the server for debugging purposes
        logger.exception("Unexpected error saving uploaded media to %s", destination_path)

        # Return a safe, generic message to the client without exposing internal filesystem paths
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while saving the uploaded file.",
        ) from exc

    finally:
        # Guarantee that FastAPI's underlying upload file descriptor is always closed
        await file.close()

    return {
        "saved_filename": unique_filename,
        "original_filename": original_filename,
        "file_size": total_bytes_written,
        "media_type": media_type,
        "file_path": str(destination_path),
    }


def normalize_uploaded_media(recording_id: str, file_path: Union[str, Path]) -> Path:
    """
    Normalize non-core uploaded formats (e.g., .mov, .mkv, .webm, .avi, .m4v, .ogg, .flac, .aac)
    into browser-streamable core pipeline containers (.mp4 for video, .m4a for audio).
    Core formats (.mp4, .mp3, .wav, .m4a) are returned unchanged immediately.
    """
    clean_id = validate_recording_id(recording_id)
    src_path = Path(file_path).resolve()
    ext = src_path.suffix.lower()

    if ext in CORE_PIPELINE_EXTENSIONS or not src_path.is_file():
        return src_path

    is_video = ext in VIDEO_UPLOAD_EXTENSIONS
    target_ext = ".mp4" if is_video else ".m4a"
    target_path = src_path.parent / f"{clean_id}{target_ext}"
    temp_path = src_path.parent / f".tmp_{clean_id}_{uuid.uuid4().hex[:8]}{target_ext}"

    from app.services.audio_service import resolve_ffmpeg_executable

    ffmpeg_bin = resolve_ffmpeg_executable()
    commands: List[List[str]]
    if is_video:
        # Fast container remux first; if codec/container isn't MP4-compatible (e.g. WebM VP8/VP9/AVI), transcode cleanly
        commands = [
            [
                ffmpeg_bin, "-y", "-i", str(src_path),
                "-map", "0:v:0", "-map", "0:a?",
                "-c", "copy", "-movflags", "+faststart",
                str(temp_path),
            ],
            [
                ffmpeg_bin, "-y", "-i", str(src_path),
                "-map", "0:v:0", "-map", "0:a?",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                str(temp_path),
            ],
        ]
    else:
        commands = [
            [
                ffmpeg_bin, "-y", "-i", str(src_path),
                "-vn", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                str(temp_path),
            ]
        ]

    last_err = ""
    try:
        for cmd in commands:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=1800,
            )
            if result.returncode == 0 and temp_path.is_file() and temp_path.stat().st_size > 0:
                temp_path.replace(target_path)
                if src_path != target_path and src_path.exists():
                    src_path.unlink(missing_ok=True)
                logger.info("Normalized uploaded media '%s' (%s -> %s).", clean_id, ext, target_ext)
                return target_path
            last_err = (result.stderr or result.stdout or f"exit code {result.returncode}")[-400:]

        raise RuntimeError(f"FFmpeg media normalization failed for '{ext}': {last_err}")
    except Exception:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise


def _get_chunk_session_dir(upload_id: str) -> Path:
    clean_id = validate_recording_id(upload_id)
    upload_root = get_upload_dir().resolve()
    chunks_root = (upload_root / ".chunks").resolve()
    session_dir = (chunks_root / clean_id).resolve()
    if chunks_root not in session_dir.parents:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid upload session ID.")
    return session_dir


def _load_chunk_session(user_id: str, upload_id: str) -> Tuple[Path, Dict[str, Any]]:
    try:
        session_dir = _get_chunk_session_dir(upload_id)
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))

    meta_path = session_dir / "session.json"
    if not meta_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Upload session not found or expired. Please restart the upload.",
        )

    session = json.loads(meta_path.read_text(encoding="utf-8"))
    if session.get("user_id") != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this upload session.",
        )
    return session_dir, session


def _prune_stale_chunk_sessions(upload_root: Path, max_age_seconds: float = 6 * 3600.0) -> None:
    """Best-effort cleanup of abandoned chunk upload sessions older than 6 hours."""
    chunks_root = upload_root / ".chunks"
    if not chunks_root.is_dir():
        return
    now = time.time()
    try:
        for child in chunks_root.iterdir():
            if not child.is_dir():
                continue
            meta_file = child / "session.json"
            try:
                created_at = json.loads(meta_file.read_text(encoding="utf-8")).get("created_at", 0) if meta_file.is_file() else child.stat().st_mtime
                if now - float(created_at) > max_age_seconds:
                    shutil.rmtree(child, ignore_errors=True)
            except Exception:
                pass
    except Exception:
        pass


def _copy_sync_stream_bounded(
    src_stream: Any,
    dst_path: Path,
    max_bytes: int,
    block_size: int,
    limit_detail: str = "Uploaded chunk exceeds allowed chunk size.",
) -> int:
    """Streams an open SpooledTemporaryFile/file-like chunk straight to disk inside a worker thread."""
    bytes_written = 0
    with open(dst_path, "wb", buffering=block_size) as buf:
        while True:
            data = src_stream.read(block_size)
            if not data:
                break
            bytes_written += len(data)
            if bytes_written > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail=limit_detail,
                )
            buf.write(data)
    return bytes_written


def init_chunked_upload(
    user_id: str,
    filename: str,
    file_size: int,
    chunk_size: Optional[int] = None,
) -> Dict[str, Any]:
    """Initialize a disk-backed chunked upload session for large multi-hundred-MB videos."""
    original_filename = Path(filename or "").name
    file_extension = Path(original_filename).suffix.lower()
    if not file_extension or file_extension not in ALLOWED_EXTENSIONS:
        allowed_list = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{file_extension}'. Allowed formats are: {allowed_list}",
        )

    if file_size <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The selected file is empty (0 bytes).",
        )

    max_bytes = get_max_upload_size_bytes()
    max_mb = max(1, round(max_bytes / (1024 * 1024)))
    if file_size > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File size exceeds the {max_mb} MB upload limit.",
        )

    _prune_stale_chunk_sessions(get_upload_dir().resolve())

    resolved_chunk_size = int(chunk_size or CHUNKED_UPLOAD_CHUNK_BYTES)
    resolved_chunk_size = max(256 * 1024, min(resolved_chunk_size, 50 * 1024 * 1024))
    total_chunks = max(1, math.ceil(file_size / resolved_chunk_size))

    upload_id = str(uuid.uuid4())
    media_type = "video" if file_extension in VIDEO_UPLOAD_EXTENSIONS else "audio"
    session_dir = _get_chunk_session_dir(upload_id)
    session_dir.mkdir(parents=True, exist_ok=True)

    session_data = {
        "upload_id": upload_id,
        "user_id": user_id,
        "original_filename": original_filename,
        "file_extension": file_extension,
        "media_type": media_type,
        "declared_size": int(file_size),
        "chunk_size": resolved_chunk_size,
        "total_chunks": total_chunks,
        "created_at": time.time(),
    }
    (session_dir / "session.json").write_text(json.dumps(session_data), encoding="utf-8")
    return {
        "upload_id": upload_id,
        "chunk_size": resolved_chunk_size,
        "total_chunks": total_chunks,
        "max_upload_size_mb": max_mb,
    }


async def save_upload_chunk(
    user_id: str,
    upload_id: str,
    chunk_index: int,
    chunk_file: UploadFile,
) -> Dict[str, Any]:
    """Stream a single upload chunk cleanly to disk in threadpool without buffering in RAM."""
    session_dir, session = _load_chunk_session(user_id, upload_id)
    total_chunks = int(session["total_chunks"])
    if chunk_index < 0 or chunk_index >= total_chunks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid chunk index {chunk_index}; expected 0..{total_chunks - 1}.",
        )

    part_path = session_dir / f"part_{chunk_index:06d}"
    tmp_part_path = session_dir / f".tmp_part_{chunk_index:06d}_{uuid.uuid4().hex[:6]}"
    max_chunk_bytes = int(session["chunk_size"]) + (1024 * 1024)  # small tolerance for last/overhead
    bytes_written = 0

    try:
        raw_file = getattr(chunk_file, "file", None)
        if raw_file is not None and callable(getattr(raw_file, "read", None)):
            bytes_written = await run_in_threadpool(
                _copy_sync_stream_bounded,
                raw_file,
                tmp_part_path,
                max_chunk_bytes,
                CHUNK_SIZE_BYTES,
            )
        else:
            with open(tmp_part_path, "wb", buffering=CHUNK_SIZE_BYTES) as buf:
                while True:
                    data = await chunk_file.read(CHUNK_SIZE_BYTES)
                    if not data:
                        break
                    bytes_written += len(data)
                    if bytes_written > max_chunk_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="Uploaded chunk exceeds allowed chunk size.",
                        )
                    await run_in_threadpool(buf.write, data)

        if bytes_written == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded chunk is empty.",
            )
        tmp_part_path.replace(part_path)
    except HTTPException:
        if tmp_part_path.exists():
            tmp_part_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if tmp_part_path.exists():
            tmp_part_path.unlink(missing_ok=True)
        logger.exception("Error writing upload chunk %s/%s", upload_id, chunk_index)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save upload chunk.",
        ) from exc
    finally:
        await chunk_file.close()

    return {
        "success": True,
        "upload_id": upload_id,
        "chunk_index": chunk_index,
        "bytes_written": bytes_written,
    }


def finalize_chunked_upload(user_id: str, upload_id: str) -> Dict[str, Any]:
    """Assemble uploaded chunks into the final media file using zero-copy chunk 0 promote + buffered C append."""
    session_dir, session = _load_chunk_session(user_id, upload_id)
    total_chunks = int(session["total_chunks"])
    part_paths: List[Path] = []
    missing_indices: List[int] = []
    for idx in range(total_chunks):
        part_p = session_dir / f"part_{idx:06d}"
        if not part_p.is_file():
            missing_indices.append(idx)
        else:
            part_paths.append(part_p)

    if missing_indices:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Upload incomplete; missing chunk(s): {missing_indices[:5]}",
        )

    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    recording_id = str(uuid.uuid4())
    file_extension = session["file_extension"]
    unique_filename = f"{recording_id}{file_extension}"
    destination_path = upload_dir / unique_filename
    tmp_assembled_path = upload_dir / f".tmp_assembled_{unique_filename}"

    max_bytes = get_max_upload_size_bytes()
    max_mb = max(1, round(max_bytes / (1024 * 1024)))
    append_buf_size = 8 * 1024 * 1024

    try:
        # Promote chunk 0 into place with an O(1) atomic rename (avoids copying chunk 0),
        # then stream remaining parts sequentially using fast 8 MB C-level copyfileobj.
        part_paths[0].replace(tmp_assembled_path)
        total_bytes_written = tmp_assembled_path.stat().st_size
        if total_bytes_written > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File size exceeds the {max_mb} MB upload limit.",
            )

        if len(part_paths) > 1:
            with open(tmp_assembled_path, "ab", buffering=append_buf_size) as out_buf:
                for part_p in part_paths[1:]:
                    part_size = part_p.stat().st_size
                    total_bytes_written += part_size
                    if total_bytes_written > max_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"File size exceeds the {max_mb} MB upload limit.",
                        )
                    with open(part_p, "rb", buffering=append_buf_size) as in_buf:
                        shutil.copyfileobj(in_buf, out_buf, append_buf_size)
                    part_p.unlink(missing_ok=True)

        if total_bytes_written == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The uploaded file is empty (0 bytes).",
            )

        tmp_assembled_path.replace(destination_path)
    except HTTPException:
        if tmp_assembled_path.exists():
            tmp_assembled_path.unlink(missing_ok=True)
        shutil.rmtree(session_dir, ignore_errors=True)
        raise
    except Exception as exc:
        if tmp_assembled_path.exists():
            tmp_assembled_path.unlink(missing_ok=True)
        shutil.rmtree(session_dir, ignore_errors=True)
        logger.exception("Error assembling chunked upload %s", upload_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to assemble uploaded media file.",
        ) from exc

    shutil.rmtree(session_dir, ignore_errors=True)
    return {
        "saved_filename": unique_filename,
        "original_filename": session["original_filename"],
        "file_size": total_bytes_written,
        "media_type": session["media_type"],
        "file_path": str(destination_path),
    }


def abort_chunked_upload(user_id: str, upload_id: str) -> None:
    """Cancel and clean up temporary chunks for an in-progress upload session."""
    session_dir, _ = _load_chunk_session(user_id, upload_id)
    shutil.rmtree(session_dir, ignore_errors=True)
