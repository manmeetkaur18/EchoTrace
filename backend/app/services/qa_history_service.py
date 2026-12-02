"""
Persistent Q&A history service backed by EchoTrace's existing SQLite database.

Stores per-recording questions, generated answers, serialized evidence/sources,
and timestamps inside the `qa_history` table in `registry.sqlite3`.
"""

import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from app.services.media_service import get_recording_meta, validate_recording_id
from app.services.registry_service import get_db_connection

logger = logging.getLogger(__name__)

_SAFE_HISTORY_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

_ALLOWED_EVIDENCE_FIELDS = (
    "chunk_id",
    "recording_id",
    "chunk_index",
    "start",
    "end",
    "timestamp_range",
    "text",
    "distance",
)


def validate_history_id(history_id: str) -> str:
    """Validate a Q&A history entry identifier against safe characters."""
    if not isinstance(history_id, str):
        raise ValueError("Invalid history_id: must be a string.")
    clean = history_id.strip()
    if not clean or not _SAFE_HISTORY_ID_RE.match(clean):
        raise ValueError(
            "Invalid history_id format: must be 1-64 alphanumeric, underscore, or hyphen characters."
        )
    return clean


def _sanitize_evidence(evidence: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """
    Normalize and whitelist evidence/source items before persisting to SQLite.
    Ensures timestamps, chunk metadata, and excerpts are clean and free of
    internal secrets or unserializable objects.
    """
    if not evidence:
        return []
    if not isinstance(evidence, list):
        raise ValueError("Evidence must be a list of source items.")

    sanitized: List[Dict[str, Any]] = []
    for item in evidence:
        if hasattr(item, "model_dump"):
            raw = item.model_dump()
        elif isinstance(item, dict):
            raw = item
        else:
            continue

        clean_item: Dict[str, Any] = {}
        for key in _ALLOWED_EVIDENCE_FIELDS:
            if key not in raw:
                continue
            val = raw[key]
            if key in ("start", "end", "distance"):
                try:
                    clean_item[key] = float(val)
                except (TypeError, ValueError):
                    clean_item[key] = 0.0
            elif key == "chunk_index":
                try:
                    clean_item[key] = int(val)
                except (TypeError, ValueError):
                    clean_item[key] = 0
            elif val is None:
                clean_item[key] = ""
            else:
                clean_item[key] = str(val)
        if clean_item:
            sanitized.append(clean_item)
    return sanitized


def _row_to_history_dict(row: Any) -> Dict[str, Any]:
    """Convert a SQLite qa_history row into an API-friendly dictionary."""
    raw_evidence = row["evidence"] if "evidence" in row.keys() else "[]"
    try:
        parsed_evidence = json.loads(raw_evidence) if raw_evidence else []
        if not isinstance(parsed_evidence, list):
            parsed_evidence = []
    except (TypeError, ValueError):
        logger.warning("Malformed evidence JSON for qa_history id=%s", row["id"])
        parsed_evidence = []

    return {
        "id": row["id"],
        "recording_id": row["recording_id"],
        "question": row["question"],
        "answer": row["answer"],
        "evidence": parsed_evidence,
        "has_evidence": bool(row["has_evidence"]),
        "created_at": float(row["created_at"]),
        "updated_at": float(row["updated_at"]),
    }


def init_qa_history_table(db_path: Optional[Union[str, Path]] = None) -> None:
    """Ensure the `qa_history` table and indexes exist in SQLite."""
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS qa_history (
                    id TEXT PRIMARY KEY,
                    recording_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    evidence TEXT NOT NULL DEFAULT '[]',
                    has_evidence INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_qa_history_recording_id "
                "ON qa_history (recording_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_qa_history_created_at "
                "ON qa_history (created_at);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_qa_history_recording_created "
                "ON qa_history (recording_id, created_at ASC);"
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def recording_has_history_or_exists(
    recording_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    """
    Check whether the recording exists in metadata/disk or already owns qa_history rows.
    """
    clean_id = validate_recording_id(recording_id)
    if get_recording_meta(clean_id, db_path=db_path) is not None:
        return True

    init_qa_history_table(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM qa_history WHERE recording_id = ? LIMIT 1;",
            (clean_id,),
        ).fetchone()
        return row is not None


def save_qa_entry(
    recording_id: str,
    question: str,
    answer: str,
    evidence: Optional[List[Dict[str, Any]]] = None,
    has_evidence: bool = True,
    require_recording_exists: bool = False,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Persist a single question-and-answer turn for a recording inside a transaction.
    """
    clean_recording_id = validate_recording_id(recording_id)
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Question cannot be empty.")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Answer cannot be empty.")

    if require_recording_exists and get_recording_meta(clean_recording_id, db_path=db_path) is None:
        raise KeyError(f"Recording '{clean_recording_id}' was not found.")

    init_qa_history_table(db_path)

    sanitized_evidence = _sanitize_evidence(evidence)
    evidence_json = json.dumps(sanitized_evidence, ensure_ascii=False)
    now = time.time()
    entry_id = f"qa-{uuid.uuid4().hex}"

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO qa_history (
                    id, recording_id, question, answer, evidence, has_evidence, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    entry_id,
                    clean_recording_id,
                    question.strip(),
                    answer,
                    evidence_json,
                    1 if has_evidence else 0,
                    now,
                    now,
                ),
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

    return {
        "id": entry_id,
        "recording_id": clean_recording_id,
        "question": question.strip(),
        "answer": answer,
        "evidence": sanitized_evidence,
        "has_evidence": bool(has_evidence),
        "created_at": now,
        "updated_at": now,
    }


def get_qa_history(
    recording_id: str,
    limit: int = 100,
    offset: int = 0,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Return chronological Q&A history for a recording along with total item count.
    """
    clean_recording_id = validate_recording_id(recording_id)
    if limit < 1 or limit > 500:
        raise ValueError("limit must be between 1 and 500.")
    if offset < 0:
        raise ValueError("offset must be non-negative.")

    init_qa_history_table(db_path)

    with get_db_connection(db_path) as conn:
        count_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM qa_history WHERE recording_id = ?;",
            (clean_recording_id,),
        ).fetchone()
        total = int(count_row["cnt"]) if count_row else 0

        rows = conn.execute(
            """
            SELECT id, recording_id, question, answer, evidence, has_evidence, created_at, updated_at
            FROM qa_history
            WHERE recording_id = ?
            ORDER BY created_at ASC, rowid ASC
            LIMIT ? OFFSET ?;
            """,
            (clean_recording_id, limit, offset),
        ).fetchall()

    return {
        "recording_id": clean_recording_id,
        "items": [_row_to_history_dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def delete_qa_entry(
    history_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Delete a single Q&A history entry by ID. Raises KeyError if not found.
    """
    clean_history_id = validate_history_id(history_id)
    init_qa_history_table(db_path)

    not_found = False
    recording_id = ""

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT id, recording_id FROM qa_history WHERE id = ?;",
                (clean_history_id,),
            ).fetchone()
            if row is None:
                not_found = True
                conn.execute("ROLLBACK;")
            else:
                recording_id = row["recording_id"]
                conn.execute("DELETE FROM qa_history WHERE id = ?;", (clean_history_id,))
                conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    if not_found:
        raise KeyError(f"Q&A history item '{clean_history_id}' not found.")

    return {
        "deleted": True,
        "id": clean_history_id,
        "recording_id": recording_id,
    }


def clear_recording_qa_history(
    recording_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Delete all Q&A history entries belonging to a single recording without touching
    transcript chunks, vector embeddings, or media files.
    """
    clean_recording_id = validate_recording_id(recording_id)
    init_qa_history_table(db_path)

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cursor = conn.execute(
                "DELETE FROM qa_history WHERE recording_id = ?;",
                (clean_recording_id,),
            )
            deleted_count = int(cursor.rowcount or 0)
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    return {
        "cleared": True,
        "recording_id": clean_recording_id,
        "deleted_count": deleted_count,
    }
