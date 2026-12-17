"""
Study Mode document & note management service.

Stores uploaded PDFs, text/markdown study files, and pasted study notes
scoped strictly to each user inside `registry.sqlite3` (`study_sources`,
`study_chunks`) and indexes semantic vectors in a dedicated ChromaDB
collection (`echotrace_study_chunks`) isolated from recording transcripts.
"""

import io
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from pypdf import PdfReader

from app.services.embedding_service import embed_documents, embed_query
from app.services.registry_service import get_db_connection
from app.services.vector_store_service import get_chroma_client

logger = logging.getLogger(__name__)

STUDY_COLLECTION_NAME = "echotrace_study_chunks"
ALLOWED_STUDY_EXTENSIONS = {".pdf", ".txt", ".md"}
MAX_STUDY_FILE_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_CHUNK_CHARS = 1200
CHUNK_OVERLAP_CHARS = 160


def init_study_sources_tables(db_path: Optional[Union[str, Path]] = None) -> None:
    """Initializes SQLite tables for Study Mode materials and chunks idempotently."""
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS study_sources (
                    source_id TEXT PRIMARY KEY,
                    owner_user_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    original_filename TEXT,
                    page_count INTEGER NOT NULL DEFAULT 1,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    file_size_bytes INTEGER NOT NULL DEFAULT 0,
                    char_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ready',
                    created_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS study_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    owner_user_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    page_number INTEGER NOT NULL DEFAULT 1,
                    section_label TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_study_sources_owner ON study_sources (owner_user_id, created_at DESC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_study_chunks_source ON study_chunks (source_id, chunk_index ASC);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_study_chunks_owner ON study_chunks (owner_user_id, source_id);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS study_session_sources (
                    owner_user_id TEXT NOT NULL,
                    session_id TEXT NOT NULL DEFAULT 'default',
                    source_kind TEXT NOT NULL,
                    ref_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (owner_user_id, session_id, source_kind, ref_id)
                );
                """
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def get_study_vector_collection():
    """Returns the dedicated ChromaDB collection for Study Mode documents."""
    client = get_chroma_client()
    return client.get_or_create_collection(
        name=STUDY_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def _split_text_blocks(text: str, max_chars: int = MAX_CHUNK_CHARS, overlap: int = CHUNK_OVERLAP_CHARS) -> List[str]:
    """Splits text cleanly along paragraph/sentence boundaries without cutting words mid-token."""
    cleaned = re.sub(r"\r\n?", "\n", text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: List[str] = []
    start = 0
    total = len(cleaned)
    while start < total:
        end = min(total, start + max_chars)
        if end < total:
            para_break = cleaned.rfind("\n\n", start + max_chars // 2, end)
            line_break = cleaned.rfind("\n", start + max_chars // 2, end)
            space_break = cleaned.rfind(" ", start + max_chars // 2, end)
            if para_break > start:
                end = para_break
            elif line_break > start:
                end = line_break
            elif space_break > start:
                end = space_break

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= total:
            break
        start = max(end - overlap, start + 1)

    return chunks


def extract_pdf_pages(raw_bytes: bytes) -> List[Tuple[int, str]]:
    """Extracts readable text per page from an uploaded PDF file."""
    if not raw_bytes:
        raise ValueError("Uploaded PDF file is empty.")

    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise ValueError(f"Could not read PDF file: {type(exc).__name__}.") from exc

    if getattr(reader, "is_encrypted", False):
        try:
            if not reader.decrypt(""):
                raise ValueError("Encrypted or password-protected PDFs cannot be processed automatically.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Encrypted PDF could not be unlocked.") from exc

    pages: List[Tuple[int, str]] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            page_text = (page.extract_text() or "").strip()
        except Exception:
            page_text = ""
        normalized = re.sub(r"[ \t]+", " ", page_text)
        normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
        if normalized:
            pages.append((idx, normalized))

    if not pages:
        raise ValueError(
            "No extractable text layer was found in this PDF. "
            "If this is a scanned image-only PDF, paste key notes or upload a text-based PDF."
        )
    return pages


def _build_chunks_from_text_doc(raw_text: str) -> List[Dict[str, Any]]:
    """Splits plain text / markdown notes into labeled sections preserving Markdown headings."""
    normalized = re.sub(r"\r\n?", "\n", raw_text or "").strip()
    if not normalized:
        raise ValueError("Study notes text cannot be empty.")

    # Group by Markdown headings (# / ## / ###) if present
    heading_re = re.compile(r"(?m)^(#{1,3}\s+.+)$")
    parts = heading_re.split(normalized)

    sections: List[Tuple[str, str]] = []
    if len(parts) > 1:
        preamble = parts[0].strip()
        if preamble:
            sections.append(("Section 1", preamble))
        for i in range(1, len(parts), 2):
            heading = parts[i].lstrip("#").strip()
            body = parts[i + 1].strip() if i + 1 < len(parts) else ""
            if heading or body:
                sections.append((heading or f"Section {len(sections) + 1}", f"{heading}\n\n{body}".strip()))
    else:
        blocks = _split_text_blocks(normalized)
        for idx, block in enumerate(blocks, start=1):
            sections.append((f"Section {idx}", block))

    chunks: List[Dict[str, Any]] = []
    c_idx = 0
    for sec_num, (label, sec_text) in enumerate(sections, start=1):
        sub_blocks = _split_text_blocks(sec_text)
        for b in sub_blocks:
            chunks.append({
                "chunk_index": c_idx,
                "page_number": sec_num,
                "section_label": label[:80],
                "text": b,
            })
            c_idx += 1
    return chunks


def _build_chunks_from_pdf(raw_bytes: bytes) -> Tuple[List[Dict[str, Any]], int]:
    pages = extract_pdf_pages(raw_bytes)
    total_pages = pages[-1][0] if pages else 1
    chunks: List[Dict[str, Any]] = []
    c_idx = 0
    for page_no, page_text in pages:
        sub_blocks = _split_text_blocks(page_text)
        for block in sub_blocks:
            chunks.append({
                "chunk_index": c_idx,
                "page_number": page_no,
                "section_label": f"Page {page_no}",
                "text": block,
            })
            c_idx += 1
    return chunks, total_pages


def _index_study_chunks(
    source_id: str,
    owner_user_id: str,
    title: str,
    source_type: str,
    original_filename: Optional[str],
    page_count: int,
    file_size_bytes: int,
    chunks: List[Dict[str, Any]],
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    init_study_sources_tables(db_path)
    now = time.time()
    char_count = sum(len(c["text"]) for c in chunks)

    # Try vector indexing when GEMINI_API_KEY is configured, but preserve SQLite fallback if offline/quota-limited
    vectors_indexed = False
    if os.getenv("GEMINI_API_KEY", "").strip() and chunks:
        try:
            texts = [c["text"] for c in chunks]
            embeddings: List[List[float]] = []
            batch_size = 50
            for i in range(0, len(texts), batch_size):
                embeddings.extend(embed_documents(texts[i : i + batch_size]))

            collection = get_study_vector_collection()
            collection.upsert(
                ids=[f"{source_id}_{c['chunk_index']:06d}" for c in chunks],
                embeddings=embeddings,
                documents=texts,
                metadatas=[
                    {
                        "source_id": source_id,
                        "owner_user_id": owner_user_id,
                        "title": title,
                        "source_type": source_type,
                        "page_number": int(c["page_number"]),
                        "section_label": str(c["section_label"]),
                        "chunk_index": int(c["chunk_index"]),
                    }
                    for c in chunks
                ],
            )
            vectors_indexed = True
        except Exception as exc:
            logger.warning("Study source vector indexing degraded for '%s': %s", source_id, type(exc).__name__)

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO study_sources (
                    source_id, owner_user_id, title, source_type, original_filename,
                    page_count, chunk_count, file_size_bytes, char_count, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?);
                """,
                (
                    source_id,
                    owner_user_id,
                    title,
                    source_type,
                    original_filename,
                    page_count,
                    len(chunks),
                    file_size_bytes,
                    char_count,
                    now,
                ),
            )
            for c in chunks:
                cid = f"{source_id}_{c['chunk_index']:06d}"
                conn.execute(
                    """
                    INSERT INTO study_chunks (
                        chunk_id, source_id, owner_user_id, chunk_index, page_number, section_label, text, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        cid,
                        source_id,
                        owner_user_id,
                        int(c["chunk_index"]),
                        int(c["page_number"]),
                        str(c["section_label"]),
                        str(c["text"]),
                        now,
                    ),
                )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    return {
        "source_id": source_id,
        "owner_user_id": owner_user_id,
        "title": title,
        "source_type": source_type,
        "original_filename": original_filename,
        "page_count": page_count,
        "chunk_count": len(chunks),
        "file_size_bytes": file_size_bytes,
        "char_count": char_count,
        "status": "ready",
        "vectors_indexed": vectors_indexed,
        "created_at": now,
    }


def ingest_study_file(
    owner_user_id: str,
    filename: str,
    raw_bytes: bytes,
    title: Optional[str] = None,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Extracts and indexes an uploaded PDF, TXT, or Markdown study document."""
    safe_name = Path(filename or "notes.txt").name
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_STUDY_EXTENSIONS:
        raise ValueError(
            f"Unsupported study file '{ext}'. Allowed formats: {', '.join(sorted(ALLOWED_STUDY_EXTENSIONS))}."
        )
    if len(raw_bytes) > MAX_STUDY_FILE_BYTES:
        raise ValueError("Study file exceeds the 25 MB upload limit.")

    clean_title = (title or Path(safe_name).stem or "Uploaded Study Material").strip()[:160]
    source_id = str(uuid.uuid4())

    if ext == ".pdf":
        chunks, page_count = _build_chunks_from_pdf(raw_bytes)
        source_type = "pdf"
    else:
        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            decoded = raw_bytes.decode("latin-1", errors="replace")
        chunks = _build_chunks_from_text_doc(decoded)
        page_count = max(1, len({c["page_number"] for c in chunks}))
        source_type = "text_file"

    return _index_study_chunks(
        source_id=source_id,
        owner_user_id=owner_user_id,
        title=clean_title,
        source_type=source_type,
        original_filename=safe_name,
        page_count=page_count,
        file_size_bytes=len(raw_bytes),
        chunks=chunks,
        db_path=db_path,
    )


def ingest_pasted_study_note(
    owner_user_id: str,
    title: str,
    content: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Saves and indexes student-pasted study notes into Study Mode storage."""
    clean_text = (content or "").strip()
    if not clean_text:
        raise ValueError("Pasted study note content cannot be empty.")
    raw_bytes = clean_text.encode("utf-8")
    if len(raw_bytes) > MAX_STUDY_FILE_BYTES:
        raise ValueError("Study note exceeds the 25 MB limit.")

    clean_title = (title or "Pasted Study Notes").strip()[:160]
    chunks = _build_chunks_from_text_doc(clean_text)
    page_count = max(1, len({c["page_number"] for c in chunks}))

    return _index_study_chunks(
        source_id=str(uuid.uuid4()),
        owner_user_id=owner_user_id,
        title=clean_title,
        source_type="pasted_note",
        original_filename=None,
        page_count=page_count,
        file_size_bytes=len(raw_bytes),
        chunks=chunks,
        db_path=db_path,
    )


def list_study_sources(
    owner_user_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    init_study_sources_tables(db_path)
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT source_id, owner_user_id, title, source_type, original_filename,
                   page_count, chunk_count, file_size_bytes, char_count, status, created_at
            FROM study_sources
            WHERE owner_user_id = ?
            ORDER BY created_at DESC;
            """,
            (owner_user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_study_source(
    source_id: str,
    owner_user_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    init_study_sources_tables(db_path)
    clean_id = (source_id or "").strip()
    if not clean_id:
        return False

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT source_id FROM study_sources WHERE source_id = ? AND owner_user_id = ?;",
                (clean_id, owner_user_id),
            ).fetchone()
            if row is None:
                conn.execute("ROLLBACK;")
                return False
            conn.execute("DELETE FROM study_chunks WHERE source_id = ? AND owner_user_id = ?;", (clean_id, owner_user_id))
            conn.execute("DELETE FROM study_sources WHERE source_id = ? AND owner_user_id = ?;", (clean_id, owner_user_id))
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    try:
        collection = get_study_vector_collection()
        collection.delete(where={"source_id": clean_id})
    except Exception as exc:
        logger.warning("Failed to prune Chroma vectors for study source '%s': %s", clean_id, type(exc).__name__)

    return True


def _lexical_search_study_chunks(
    owner_user_id: str,
    source_ids: List[str],
    query: str,
    top_k: int = 8,
    summary_mode: bool = False,
    db_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    if not source_ids:
        return []
    init_study_sources_tables(db_path)

    placeholders = ",".join("?" for _ in source_ids)
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT sc.chunk_id, sc.source_id, sc.chunk_index, sc.page_number, sc.section_label, sc.text,
                   ss.title, ss.source_type, ss.original_filename
            FROM study_chunks sc
            JOIN study_sources ss ON sc.source_id = ss.source_id
            WHERE sc.owner_user_id = ? AND sc.source_id IN ({placeholders})
            ORDER BY sc.page_number ASC, sc.chunk_index ASC;
            """,
            [owner_user_id, *source_ids],
        ).fetchall()

    all_rows = [dict(r) for r in rows]
    if not all_rows:
        return []

    if summary_mode or len(all_rows) <= top_k:
        if len(all_rows) <= top_k:
            return [{**r, "distance": 0.15} for r in all_rows]
        # Sample evenly across pages so document summaries reflect beginning, middle, and end
        step = max(1, len(all_rows) // top_k)
        sampled = all_rows[::step][:top_k]
        return [{**r, "distance": 0.15} for r in sampled]

    q_terms = {
        tok
        for tok in re.findall(r"[a-zA-Z0-9]{3,}", (query or "").lower())
        if tok not in {"what", "explain", "describe", "using", "only", "from", "notes", "about", "this", "with"}
    }
    scored: List[Tuple[int, Dict[str, Any]]] = []
    for row in all_rows:
        text_low = row["text"].lower()
        hits = sum(1 for term in q_terms if term in text_low)
        scored.append((hits, row))

    scored.sort(key=lambda item: (-item[0], item[1]["chunk_index"]))
    top_scored = [
        {**row, "distance": round(max(0.05, 0.9 - min(0.8, hits * 0.15)), 4)}
        for hits, row in scored[:top_k]
        if hits > 0
    ]
    return top_scored if top_scored else [{**r, "distance": 0.6} for r in all_rows[: min(top_k, 4)]]


def search_study_sources(
    owner_user_id: str,
    source_ids: List[str],
    query: str,
    top_k: int = 8,
    summary_mode: bool = False,
    db_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    """
    Retrieves the most relevant chunks from explicitly owned Study Mode documents/notes.
    Uses semantic vector retrieval in `echotrace_study_chunks` for targeted questions
    and representative ordered chunks for document summaries, with SQLite fallback.
    """
    clean_ids = [str(s).strip() for s in source_ids if str(s).strip()]
    if not clean_ids:
        return []

    init_study_sources_tables(db_path)
    placeholders = ",".join("?" for _ in clean_ids)
    with get_db_connection(db_path) as conn:
        owned_rows = conn.execute(
            f"SELECT source_id, title, source_type, original_filename FROM study_sources WHERE owner_user_id = ? AND source_id IN ({placeholders});",
            [owner_user_id, *clean_ids],
        ).fetchall()
    owned_map = {r["source_id"]: dict(r) for r in owned_rows}
    valid_ids = list(owned_map.keys())
    if not valid_ids:
        return []

    if summary_mode:
        return _lexical_search_study_chunks(
            owner_user_id=owner_user_id,
            source_ids=valid_ids,
            query=query,
            top_k=max(top_k, 10),
            summary_mode=True,
            db_path=db_path,
        )

    if os.getenv("GEMINI_API_KEY", "").strip():
        try:
            q_vec = embed_query(query)
            collection = get_study_vector_collection()
            where_filter: Dict[str, Any] = (
                {"$and": [{"owner_user_id": owner_user_id}, {"source_id": valid_ids[0]}]}
                if len(valid_ids) == 1
                else {"$and": [{"owner_user_id": owner_user_id}, {"source_id": {"$in": valid_ids}}]}
            )
            res = collection.query(
                query_embeddings=[q_vec],
                n_results=max(1, top_k),
                where=where_filter,
                include=["documents", "metadatas", "distances"],
            )
            ids = (res.get("ids") or [[]])[0]
            docs = (res.get("documents") or [[]])[0]
            metas = (res.get("metadatas") or [[]])[0]
            dists = (res.get("distances") or [[]])[0]
            if ids:
                results: List[Dict[str, Any]] = []
                for cid, doc, meta, dist in zip(ids, docs, metas, dists):
                    sid = str(meta.get("source_id") or "")
                    info = owned_map.get(sid, {})
                    results.append({
                        "chunk_id": str(cid),
                        "source_id": sid,
                        "title": str(meta.get("title") or info.get("title") or "Study Material"),
                        "source_type": str(meta.get("source_type") or info.get("source_type") or "notes"),
                        "original_filename": info.get("original_filename"),
                        "page_number": int(meta.get("page_number") or 1),
                        "section_label": str(meta.get("section_label") or f"Page {meta.get('page_number', 1)}"),
                        "chunk_index": int(meta.get("chunk_index") or 0),
                        "text": str(doc or ""),
                        "distance": float(dist or 0.0),
                    })
                return results
        except Exception as exc:
            logger.warning("Study semantic vector search fell back to SQLite lookup: %s", type(exc).__name__)

    return _lexical_search_study_chunks(
        owner_user_id=owner_user_id,
        source_ids=valid_ids,
        query=query,
        top_k=top_k,
        summary_mode=False,
        db_path=db_path,
    )


def _normalize_study_session_id(session_id: Optional[str]) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]", "", (session_id or "default").strip())
    return clean[:64] or "default"


def attach_session_source(
    owner_user_id: str,
    source_kind: str,
    ref_id: str,
    session_id: str = "default",
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Attaches a study source (`study_source`) or owned media item (`recording`) to a study session."""
    init_study_sources_tables(db_path)
    kind = (source_kind or "").strip().lower()
    if kind not in ("study_source", "recording"):
        raise ValueError("source_kind must be 'study_source' or 'recording'.")
    clean_ref = (ref_id or "").strip()
    if not clean_ref:
        raise ValueError("ref_id is required.")
    clean_sess = _normalize_study_session_id(session_id)
    now = time.time()

    with get_db_connection(db_path) as conn:
        if kind == "study_source":
            row = conn.execute(
                "SELECT source_id FROM study_sources WHERE source_id = ? AND owner_user_id = ?;",
                (clean_ref, owner_user_id),
            ).fetchone()
            if row is None:
                raise ValueError("Study material not found or not owned by current user.")
        else:
            row = conn.execute(
                "SELECT recording_id FROM recordings_meta WHERE recording_id = ? AND owner_user_id = ?;",
                (clean_ref, owner_user_id),
            ).fetchone()
            if row is None:
                raise ValueError("Recording not found or not owned by current user.")

        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO study_session_sources (owner_user_id, session_id, source_kind, ref_id, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(owner_user_id, session_id, source_kind, ref_id) DO UPDATE SET
                    created_at = excluded.created_at;
                """,
                (owner_user_id, clean_sess, kind, clean_ref, now),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    return {"session_id": clean_sess, "source_kind": kind, "ref_id": clean_ref, "created_at": now}


def detach_session_source(
    owner_user_id: str,
    source_kind: str,
    ref_id: str,
    session_id: str = "default",
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    init_study_sources_tables(db_path)
    kind = (source_kind or "").strip().lower()
    clean_ref = (ref_id or "").strip()
    clean_sess = _normalize_study_session_id(session_id)
    if kind not in ("study_source", "recording") or not clean_ref:
        return False
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cur = conn.execute(
                """
                DELETE FROM study_session_sources
                WHERE owner_user_id = ? AND session_id = ? AND source_kind = ? AND ref_id = ?;
                """,
                (owner_user_id, clean_sess, kind, clean_ref),
            )
            conn.execute("COMMIT;")
            return (cur.rowcount or 0) > 0
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def replace_session_source(
    owner_user_id: str,
    old_kind: str,
    old_ref_id: str,
    new_kind: str,
    new_ref_id: str,
    session_id: str = "default",
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    detach_session_source(owner_user_id, old_kind, old_ref_id, session_id=session_id, db_path=db_path)
    return attach_session_source(owner_user_id, new_kind, new_ref_id, session_id=session_id, db_path=db_path)


def list_session_sources(
    owner_user_id: str,
    session_id: str = "default",
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Lists attached study_sources and attached recordings in chronological attachment order."""
    from app.api.media import _merge_job_fields
    from app.services.auth_service import create_stream_token
    from app.services.media_service import get_recording_meta

    init_study_sources_tables(db_path)
    clean_sess = _normalize_study_session_id(session_id)
    with get_db_connection(db_path) as conn:
        links = conn.execute(
            """
            SELECT source_kind, ref_id, created_at
            FROM study_session_sources
            WHERE owner_user_id = ? AND session_id = ?
            ORDER BY created_at ASC;
            """,
            (owner_user_id, clean_sess),
        ).fetchall()

    attached_study_sources: List[Dict[str, Any]] = []
    attached_recordings: List[Dict[str, Any]] = []
    sources_map = {s["source_id"]: s for s in list_study_sources(owner_user_id, db_path=db_path)}

    for link in links:
        kind = str(link["source_kind"])
        ref_id = str(link["ref_id"])
        if kind == "study_source":
            item = sources_map.get(ref_id)
            if item:
                attached_study_sources.append(item)
        elif kind == "recording":
            rec = get_recording_meta(ref_id, db_path=db_path)
            if rec and rec.get("owner_user_id") == owner_user_id:
                merged = _merge_job_fields(rec)
                enriched = {
                    **rec,
                    "job_id": merged.get("job_id"),
                    "processing_stage": merged.get("effective_stage"),
                    "stage_detail": merged.get("stage_detail"),
                    "progress_percent": merged.get("progress_percent"),
                    "stream_token": create_stream_token(owner_user_id, ref_id),
                }
                attached_recordings.append(enriched)

    return {
        "session_id": clean_sess,
        "study_sources": attached_study_sources,
        "recordings": attached_recordings,
        "source_ids": [s["source_id"] for s in attached_study_sources],
        "recording_ids": [r["recording_id"] for r in attached_recordings],
    }
