import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from chromadb.api.models.Collection import Collection

from app.services.embedding_service import embed_query
from app.services.registry_service import (
    RegistryError,
    get_active_version,
    list_active_versions,
)
from app.services.vector_store_service import get_vector_collection

# Configure module logger for server-side diagnostics
logger = logging.getLogger(__name__)


def _is_safe_finite_number(val: Any) -> bool:
    """
    Safely checks if a value is a numeric finite float or int without raising OverflowError
    on unusually large integers.
    """
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    try:
        return math.isfinite(val)
    except (TypeError, ValueError, OverflowError):
        return False


def _validate_chunk_candidate(
    chunk_id: Any,
    doc: Any,
    meta: Any,
    dist: Any,
    expected_recording_id: Optional[str],
    active_version: Optional[str],
    active_versions_map: Optional[Dict[str, str]],
) -> Optional[Dict[str, Any]]:
    """
    Shared validator for ChromaDB chunk records across similarity search and
    adjacent neighbor expansion. Ensures version alignment and finite timestamps.
    """
    if isinstance(chunk_id, bool) or not isinstance(chunk_id, str) or not chunk_id.strip():
        logger.warning("Skipping chunk: invalid or empty chunk_id (%s).", chunk_id)
        return None
    clean_chunk_id = chunk_id.strip()

    if not isinstance(meta, dict):
        logger.warning(
            "Skipping chunk %s: metadata is missing or not a dict (%s).",
            clean_chunk_id,
            type(meta).__name__,
        )
        return None

    rec_id = meta.get("recording_id")
    chunk_idx = meta.get("chunk_index")
    start = meta.get("start")
    end = meta.get("end")
    chunk_ver = meta.get("version")

    if not isinstance(rec_id, str) or not rec_id.strip():
        logger.warning("Skipping chunk %s: invalid or empty recording_id.", clean_chunk_id)
        return None
    clean_rec = str(rec_id).strip()

    if expected_recording_id is not None and clean_rec != expected_recording_id:
        logger.warning(
            "Skipping chunk %s: recording_id '%s' != expected '%s'.",
            clean_chunk_id,
            clean_rec,
            expected_recording_id,
        )
        return None

    if expected_recording_id is not None:
        if active_version is not None:
            if chunk_ver != active_version:
                logger.warning(
                    "Skipping chunk %s for recording %s: chunk version '%s' != active version '%s'.",
                    clean_chunk_id,
                    clean_rec,
                    chunk_ver,
                    active_version,
                )
                return None
        elif chunk_ver is not None:
            logger.warning(
                "Skipping chunk %s for legacy recording %s: contains unactivated version tag '%s'.",
                clean_chunk_id,
                clean_rec,
                chunk_ver,
            )
            return None
    elif active_versions_map is not None:
        if clean_rec in active_versions_map:
            active_ver = active_versions_map[clean_rec]
            if chunk_ver != active_ver:
                logger.warning(
                    "Skipping chunk %s for recording %s: chunk version '%s' != active version '%s'.",
                    clean_chunk_id,
                    clean_rec,
                    chunk_ver,
                    active_ver,
                )
                return None
        elif chunk_ver is not None:
            logger.warning(
                "Skipping chunk %s for legacy recording %s: contains unactivated version tag '%s'.",
                clean_chunk_id,
                clean_rec,
                chunk_ver,
            )
            return None

    try:
        if isinstance(chunk_idx, bool) or not isinstance(chunk_idx, int) or chunk_idx < 0:
            logger.warning("Skipping chunk %s: invalid chunk_index (%s).", clean_chunk_id, chunk_idx)
            return None
        if not _is_safe_finite_number(start) or start < 0.0:
            logger.warning("Skipping chunk %s: invalid start timestamp (%s).", clean_chunk_id, start)
            return None
        if not _is_safe_finite_number(end) or end < start:
            logger.warning("Skipping chunk %s: invalid end timestamp (%s).", clean_chunk_id, end)
            return None
        if not _is_safe_finite_number(dist):
            logger.warning("Skipping chunk %s: non-finite distance (%s).", clean_chunk_id, dist)
            return None

        f_start = float(start)
        f_end = float(end)
        f_dist = float(dist)
        i_chunk_idx = int(chunk_idx)
    except (TypeError, ValueError, OverflowError) as num_err:
        logger.warning("Skipping chunk %s: malformed numeric metadata (%s).", clean_chunk_id, num_err)
        return None

    if not isinstance(doc, str) or not doc.strip():
        logger.warning("Skipping chunk %s: document text is missing or empty.", clean_chunk_id)
        return None

    return {
        "chunk_id": clean_chunk_id,
        "recording_id": clean_rec,
        "chunk_index": i_chunk_idx,
        "start": f_start,
        "end": f_end,
        "text": str(doc).strip(),
        "distance": f_dist,
    }


def search_transcript_chunks(
    query: str,
    recording_id: Optional[str] = None,
    top_k: int = 5,
    db_path: Optional[Union[str, Path]] = None,
    collection: Optional[Collection] = None,
    allowed_recording_ids: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Searches indexed transcript chunks using vector similarity (cosine distance).

    Versioned Retrieval Flow:
    1. Validates input parameters (query, recording_id, top_k).
    2. If recording_id is provided, queries the active-version registry:
       - If active version exists: applies compound filter {"$and": [{"recording_id": ...}, {"version": active_version}]}.
       - If registry confirms no entry (legacy recording): retains legacy {"recording_id": ...} filter.
       - If registry is unavailable or corrupted: fails safely by raising RuntimeError (NEVER falls back to unfiltered/legacy!).
    3. If recording_id is None (global search): validates active versions map from registry to filter out
       superseded or unactivated version chunks at response time.
    4. Obtains the persistent ChromaDB collection.
    5. Handles empty collections gracefully by returning an empty list without unnecessary queries.
    6. Generates a 768-dimensional query embedding via embed_query().
    7. Queries ChromaDB using cosine distance and safe where-filter.
    8. Validates and formats matching chunk results, preserving timestamps, chunk IDs, and distances.

    Args:
        query (str): User natural language search query.
        recording_id (Optional[str]): Optional recording ID to scope results to a single media file.
        top_k (int): Maximum number of top matching chunks to retrieve (default: 5).
        db_path (Optional[Union[str, Path]]): Optional path to SQLite registry (for test isolation).
        collection (Optional[Collection]): Optional ChromaDB collection instance (for test isolation).

    Returns:
        List[Dict[str, Any]]: Ranked list of matching chunks sorted by cosine distance (lower is better),
        where each item contains:
            - chunk_id (str): Unique chunk identifier (e.g., '{recording_id}_v_{version}_{chunk_index:06d}').
            - recording_id (str): ID of the media recording this chunk belongs to.
            - chunk_index (int): Sequential index of the chunk within the recording.
            - start (float): Timestamp in seconds marking the start of the chunk.
            - end (float): Timestamp in seconds marking the end of the chunk.
            - text (str): Transcript text content of the chunk.
            - distance (float): Cosine distance between query and chunk embedding.

    Raises:
        TypeError: If query, recording_id, or top_k are of invalid types.
        ValueError: If query or recording_id are empty/whitespace, or top_k <= 0.
        RuntimeError: If embedding generation, registry resolution, or ChromaDB query fails.
    """
    # ---------------------------------------------------------
    # 1. Input Validation
    # ---------------------------------------------------------
    if isinstance(query, bool) or not isinstance(query, str):
        raise TypeError(f"Query must be a string, got {type(query).__name__}.")

    clean_query = query.strip()
    if not clean_query:
        raise ValueError("Query must not be empty or whitespace-only.")

    clean_recording_id: Optional[str] = None
    if recording_id is not None:
        if isinstance(recording_id, bool) or not isinstance(recording_id, str):
            raise TypeError(
                f"recording_id must be a string or None, got {type(recording_id).__name__}."
            )
        clean_recording_id = recording_id.strip()
        if not clean_recording_id:
            raise ValueError(
                "recording_id must not be empty or whitespace-only if provided."
            )

    if isinstance(top_k, bool) or not isinstance(top_k, int):
        raise TypeError(f"top_k must be an integer, got {type(top_k).__name__}.")

    if top_k <= 0:
        raise ValueError(f"top_k must be a positive integer greater than 0, got {top_k}.")

    # ---------------------------------------------------------
    # 2. Resolve Active Version & User Recording Scope
    # ---------------------------------------------------------
    allowed_set: Optional[set] = None
    if allowed_recording_ids is not None:
        allowed_set = {str(r).strip() for r in allowed_recording_ids if str(r).strip()}
        if not allowed_set:
            return []
        if clean_recording_id is not None and clean_recording_id not in allowed_set:
            return []

    where_filter: Optional[Dict[str, Any]] = None
    active_versions_map: Optional[Dict[str, str]] = None

    if clean_recording_id is not None:
        try:
            active_version = get_active_version(clean_recording_id, db_path=db_path)
        except RegistryError as reg_err:
            logger.error(
                "Registry error while resolving active version for recording '%s': %s",
                clean_recording_id,
                reg_err,
            )
            raise RuntimeError(
                f"Active-version registry error for recording '{clean_recording_id}': {type(reg_err).__name__}."
            ) from reg_err
        except Exception as exc:
            logger.error(
                "Unexpected error accessing active-version registry for recording '%s': %s",
                clean_recording_id,
                exc,
            )
            raise RuntimeError(
                f"Active-version registry unavailable for recording '{clean_recording_id}': {type(exc).__name__}."
            ) from exc

        if active_version is not None:
            # Versioned recording: query must match both recording_id and active version
            where_filter = {
                "$and": [
                    {"recording_id": clean_recording_id},
                    {"version": active_version},
                ]
            }
            logger.info(
                "Retrieval scoped to versioned recording '%s' (active version: '%s').",
                clean_recording_id,
                active_version,
            )
        else:
            # Unversioned legacy recording: registry confirmed no entry, use legacy filter
            where_filter = {"recording_id": clean_recording_id}
            logger.info(
                "Retrieval scoped to legacy unversioned recording '%s'.",
                clean_recording_id,
            )
    else:
        # Global or user-scoped multi-recording search: load active versions map
        try:
            active_versions_map = list_active_versions(db_path=db_path)
        except Exception as exc:
            logger.error("Failed to query active versions map for global retrieval: %s", exc)
            raise RuntimeError("Active-version registry unavailable for vector search.") from exc

        if allowed_set is not None:
            if len(allowed_set) == 1:
                where_filter = {"recording_id": next(iter(allowed_set))}
            else:
                where_filter = {"recording_id": {"$in": sorted(allowed_set)}}

    # ---------------------------------------------------------
    # 3. ChromaDB Collection Access & Empty Collection Check
    # ---------------------------------------------------------
    target_col: Collection
    if collection is not None:
        target_col = collection
    else:
        try:
            target_col = get_vector_collection()
        except Exception as exc:
            logger.error(
                "Failed to access ChromaDB collection: %s",
                type(exc).__name__,
            )
            raise RuntimeError(
                f"Failed to access vector collection: {type(exc).__name__}."
            ) from exc

    try:
        total_records = target_col.count()
    except Exception as exc:
        logger.error(
            "Failed to retrieve record count from ChromaDB: %s",
            type(exc).__name__,
        )
        raise RuntimeError(
            f"Failed to inspect vector store count: {type(exc).__name__}."
        ) from exc

    # Gracefully return empty results if collection has no indexed data
    if total_records == 0:
        logger.info(
            "Vector store collection is empty. Returning 0 results without querying."
        )
        return []

    # ---------------------------------------------------------
    # 4. Query Embedding Generation
    # ---------------------------------------------------------
    logger.info(
        "Generating query embedding (query_length=%d chars)...",
        len(clean_query),
    )

    try:
        query_embedding = embed_query(clean_query)
    except Exception as exc:
        logger.error(
            "Failed to generate embedding for query: %s",
            type(exc).__name__,
        )
        raise RuntimeError(
            f"Query embedding generation failed: {type(exc).__name__}."
        ) from exc

    # ---------------------------------------------------------
    # 5. ChromaDB Vector Query Execution
    # ---------------------------------------------------------
    logger.info(
        "Executing ChromaDB query (top_k=%d, scoped_recording_id=%s, filter=%s)...",
        top_k,
        clean_recording_id,
        where_filter,
    )

    query_kwargs: Dict[str, Any] = {
        "query_embeddings": [query_embedding],
        "n_results": top_k,
        "include": ["documents", "metadatas", "distances"],
    }
    if where_filter:
        query_kwargs["where"] = where_filter

    try:
        raw_results = target_col.query(**query_kwargs)
    except Exception as exc:
        logger.error(
            "ChromaDB vector search query failed: %s",
            type(exc).__name__,
        )
        raise RuntimeError(
            f"Vector search query failed: {type(exc).__name__}."
        ) from exc

    # ---------------------------------------------------------
    # 6. Response Processing & Result Sanitization
    # ---------------------------------------------------------
    ids_batch = raw_results.get("ids") or []
    docs_batch = raw_results.get("documents") or []
    metas_batch = raw_results.get("metadatas") or []
    dists_batch = raw_results.get("distances") or []

    result_ids = ids_batch[0] if ids_batch else []
    result_docs = docs_batch[0] if docs_batch else []
    result_metas = metas_batch[0] if metas_batch else []
    result_dists = dists_batch[0] if dists_batch else []

    formatted_results: List[Dict[str, Any]] = []

    for idx, chunk_id in enumerate(result_ids):
        doc = result_docs[idx] if idx < len(result_docs) else None
        meta = result_metas[idx] if idx < len(result_metas) else None
        dist = result_dists[idx] if idx < len(result_dists) else None

        validated = _validate_chunk_candidate(
            chunk_id=chunk_id,
            doc=doc,
            meta=meta,
            dist=dist,
            expected_recording_id=clean_recording_id,
            active_version=locals().get("active_version") if clean_recording_id is not None else None,
            active_versions_map=active_versions_map,
        )
        if validated is not None:
            if allowed_set is not None and validated["recording_id"] not in allowed_set:
                continue
            formatted_results.append(validated)

    logger.info(
        "Search complete. Returning %d matching chunk(s).",
        len(formatted_results),
    )

    return formatted_results


def expand_with_adjacent_chunks(
    chunks: List[Dict[str, Any]],
    before_window: int = 1,
    after_window: int = 1,
    anchor_limit: int = 3,
    max_total_chunks: int = 16,
    db_path: Optional[Union[str, Path]] = None,
    collection: Optional[Collection] = None,
) -> List[Dict[str, Any]]:
    """
    Expands ranked semantic hit chunks with immediately preceding and following
    chunks from the exact same recording and active version, deduplicates, enforces
    a context budget, and orders each recording's chunks chronologically.
    """
    if not chunks:
        return []
    if before_window < 0 or after_window < 0:
        raise ValueError("before_window and after_window must be non-negative.")
    if anchor_limit <= 0 or max_total_chunks <= 0:
        raise ValueError("anchor_limit and max_total_chunks must be positive.")

    chunk_map: Dict[tuple, Dict[str, Any]] = {}
    recording_order: Dict[str, float] = {}

    for rank, item in enumerate(chunks):
        rec_id = str(item.get("recording_id", "")).strip()
        chunk_idx = item.get("chunk_index")
        if not rec_id or isinstance(chunk_idx, bool) or not isinstance(chunk_idx, int) or chunk_idx < 0:
            continue

        key = (rec_id, chunk_idx)
        enriched = dict(item)
        enriched.setdefault("retrieval_role", "direct_match")

        if rec_id not in recording_order:
            recording_order[rec_id] = float(rank)

        existing = chunk_map.get(key)
        if existing is None or float(enriched.get("distance", 1.0)) < float(existing.get("distance", 1.0)):
            chunk_map[key] = enriched

    if not chunk_map:
        return []

    if before_window == 0 and after_window == 0:
        selected = list(chunk_map.values())[:max_total_chunks]
        selected.sort(key=lambda c: (recording_order.get(c["recording_id"], 0.0), c["chunk_index"], c["start"]))
        return selected

    # Identify missing adjacent (recording_id, chunk_index) pairs for top semantic anchors
    anchor_chunks = list(chunks)[:anchor_limit]
    wanted_by_rec: Dict[str, Dict[int, tuple]] = {}

    for anchor in anchor_chunks:
        rec_id = str(anchor.get("recording_id", "")).strip()
        anchor_idx = anchor.get("chunk_index")
        anchor_dist = float(anchor.get("distance", 0.5))
        if not rec_id or isinstance(anchor_idx, bool) or not isinstance(anchor_idx, int) or anchor_idx < 0:
            continue

        start_idx = max(0, anchor_idx - before_window)
        end_idx = anchor_idx + after_window
        for target_idx in range(start_idx, end_idx + 1):
            if (rec_id, target_idx) in chunk_map:
                continue
            offset = abs(target_idx - anchor_idx)
            penalty_dist = round(min(1.0, anchor_dist + 0.05 * offset), 6)
            rec_targets = wanted_by_rec.setdefault(rec_id, {})
            prev = rec_targets.get(target_idx)
            if prev is None or (offset, penalty_dist) < prev:
                rec_targets[target_idx] = (offset, penalty_dist)

    adjacent_candidates: List[Dict[str, Any]] = []
    if wanted_by_rec:
        target_col = collection
        if target_col is None:
            try:
                target_col = get_vector_collection()
            except Exception as exc:
                logger.warning("Skipping adjacent chunk expansion: vector collection unavailable (%s).", exc)
                target_col = None

        if target_col is not None:
            for rec_id, wanted_indices in wanted_by_rec.items():
                try:
                    active_ver = get_active_version(rec_id, db_path=db_path)
                except RegistryError as reg_err:
                    logger.error(
                        "Registry error resolving active version during neighbor expansion for '%s': %s",
                        rec_id,
                        reg_err,
                    )
                    raise RuntimeError(
                        f"Active-version registry error for recording '{rec_id}': {type(reg_err).__name__}."
                    ) from reg_err
                except Exception as exc:
                    logger.warning("Skipping neighbor expansion for '%s' due to registry error: %s", rec_id, exc)
                    continue

                where_filter: Dict[str, Any] = (
                    {"$and": [{"recording_id": rec_id}, {"version": active_ver}]}
                    if active_ver is not None
                    else {"recording_id": rec_id}
                )

                try:
                    raw = target_col.get(where=where_filter, include=["documents", "metadatas"])
                except Exception as get_err:
                    logger.warning("Failed fetching neighbor chunks for '%s': %s", rec_id, get_err)
                    continue

                raw_ids = (raw or {}).get("ids") or []
                raw_docs = (raw or {}).get("documents") or []
                raw_metas = (raw or {}).get("metadatas") or []

                for i, cid in enumerate(raw_ids):
                    doc = raw_docs[i] if i < len(raw_docs) else None
                    meta = raw_metas[i] if i < len(raw_metas) else None
                    if not isinstance(meta, dict):
                        continue
                    c_idx = meta.get("chunk_index")
                    if isinstance(c_idx, bool) or not isinstance(c_idx, int) or c_idx not in wanted_indices:
                        continue

                    offset, penalty_dist = wanted_indices[c_idx]
                    validated = _validate_chunk_candidate(
                        chunk_id=cid,
                        doc=doc,
                        meta=meta,
                        dist=penalty_dist,
                        expected_recording_id=rec_id,
                        active_version=active_ver,
                        active_versions_map=None,
                    )
                    if validated is None:
                        continue

                    key = (rec_id, validated["chunk_index"])
                    if key in chunk_map:
                        continue
                    validated["retrieval_role"] = "adjacent_context"
                    validated["_neighbor_priority"] = (offset, penalty_dist)
                    adjacent_candidates.append(validated)

    # Budget allocation: preserve all direct semantic matches up to cap, then nearest neighbors
    direct_chunks = list(chunk_map.values())
    direct_chunks.sort(key=lambda c: float(c.get("distance", 1.0)))
    selected_map: Dict[tuple, Dict[str, Any]] = {}
    for dc in direct_chunks[:max_total_chunks]:
        selected_map[(dc["recording_id"], dc["chunk_index"])] = dc

    adjacent_candidates.sort(key=lambda c: c.get("_neighbor_priority", (99, 1.0)))
    for adj in adjacent_candidates:
        if len(selected_map) >= max_total_chunks:
            break
        key = (adj["recording_id"], adj["chunk_index"])
        if key not in selected_map:
            adj.pop("_neighbor_priority", None)
            selected_map[key] = adj

    final_chunks = list(selected_map.values())
    # Sort chronologically within each recording (keeping best-matched recordings first)
    final_chunks.sort(
        key=lambda c: (
            recording_order.get(c["recording_id"], 0.0),
            c["chunk_index"],
            c["start"],
        )
    )
    return final_chunks
