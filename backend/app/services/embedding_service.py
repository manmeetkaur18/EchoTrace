import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Callable, List, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types

# Configure module logger for server-side diagnostics
logger = logging.getLogger(__name__)

# ---------------------------------------------------------
# Environment & Path Configuration
# ---------------------------------------------------------
# Dynamic path resolution anchored to the project structure:
# __file__ -> backend/app/services/embedding_service.py
# .parent -> services/
# .parent.parent -> app/
# .parent.parent.parent -> backend/
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ENV_PATH = BACKEND_DIR / ".env"

# Explicitly load .env from backend/.env so GEMINI_API_KEY is available
if ENV_PATH.is_file():
    load_dotenv(dotenv_path=ENV_PATH)

# ---------------------------------------------------------
# Model & Vector Dimension Constants
# ---------------------------------------------------------
EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIMENSIONS = 768

_RETRY_IN_SECONDS_RE = re.compile(r"retry\s+in\s+([0-9]+(?:\.[0-9]+)?)\s*s", re.IGNORECASE)
_RETRY_IN_LONG_UNIT_RE = re.compile(r"retry\s+in\s+[0-9]+\s*[hm]", re.IGNORECASE)
_RETRY_DELAY_FIELD_RE = re.compile(r"retryDelay['\"]?\s*[:=]\s*['\"]?([0-9]+(?:\.[0-9]+)?)s", re.IGNORECASE)


def _is_daily_or_zero_quota_error(exc: Exception) -> bool:
    """Returns True when a Gemini 429 indicates exhausted daily quota or zero quota allocation."""
    msg = str(exc or "")
    msg_lower = msg.lower()
    compact = msg_lower.replace("_", "").replace(" ", "")
    if "perday" in compact or "limit: 0" in msg_lower or "quotavalue': '0'" in msg_lower:
        return True
    if _RETRY_IN_LONG_UNIT_RE.search(msg):
        return True
    delay_match = _RETRY_DELAY_FIELD_RE.search(msg) or _RETRY_IN_SECONDS_RE.search(msg)
    if delay_match and float(delay_match.group(1)) > 120.0:
        return True
    return False


def _detect_rate_limit_delay(exc: Exception) -> Optional[float]:
    """
    Returns suggested backoff seconds when an exception represents a recoverable
    short-window API rate limit (HTTP 429 PerMinute / RPM), or None for non-rate-limit
    or multi-hour daily quota exhaustion.
    """
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    msg = str(exc or "")
    upper_msg = msg.upper()

    is_rate_limit = (
        code == 429
        or "429" in msg
        or "RESOURCE_EXHAUSTED" in upper_msg
        or "RATE LIMIT" in upper_msg
        or "QUOTA EXCEEDED" in upper_msg
    )
    if not is_rate_limit:
        return None

    if _is_daily_or_zero_quota_error(exc):
        return None

    match = _RETRY_IN_SECONDS_RE.search(msg) or _RETRY_DELAY_FIELD_RE.search(msg)
    delay = float(match.group(1)) if match else 45.0
    return min(90.0, max(5.0, delay + 2.5))


def _embed_content_with_retry(
    call_fn: Callable[[], object],
    *,
    max_transient_retries: int = 2,
    max_rate_limit_retries: int = 8,
    on_rate_limit_wait: Optional[Callable[[float, int], None]] = None,
) -> object:
    """
    Executes a Gemini embedding request, handling both brief transient errors and
    recoverable HTTP 429 / RESOURCE_EXHAUSTED rate-limit windows cleanly.
    """
    transient_retries = 0
    rate_limit_retries = 0
    while True:
        try:
            return call_fn()
        except Exception as exc:
            if _is_daily_or_zero_quota_error(exc):
                logger.warning(
                    "Gemini embedding daily or zero quota exhausted; failing fast without retrying."
                )
                raise

            wait_seconds = _detect_rate_limit_delay(exc)
            if wait_seconds is not None and rate_limit_retries < max_rate_limit_retries:
                rate_limit_retries += 1
                logger.warning(
                    "Gemini embedding rate limit reached (429); sleeping %.1fs before retry (%d/%d).",
                    wait_seconds,
                    rate_limit_retries,
                    max_rate_limit_retries,
                )
                if callable(on_rate_limit_wait):
                    try:
                        on_rate_limit_wait(wait_seconds, rate_limit_retries)
                    except Exception:
                        pass
                time.sleep(wait_seconds)
                continue

            if wait_seconds is None and transient_retries < max_transient_retries:
                transient_retries += 1
                time.sleep(1.5 * transient_retries)
                continue

            raise

def get_gemini_client() -> genai.Client:
    """
    Initializes and returns an authenticated Google Gen AI client using GEMINI_API_KEY.

    Returns:
        genai.Client: Configured Google Gen AI client instance.

    Raises:
        ValueError: If GEMINI_API_KEY is missing from the environment or is empty.
        RuntimeError: If client initialization fails.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or not api_key.strip():
        logger.error("GEMINI_API_KEY is missing from environment or backend/.env.")
        raise ValueError("GEMINI_API_KEY is not configured or is empty.")

    try:
        # Initialize client securely without printing or logging the key
        return genai.Client(
            api_key=api_key.strip(),
            http_options=types.HttpOptions(timeout=60_000),
        )
    except Exception as exc:
        logger.error(
            "Failed to initialize Google Gen AI client: %s",
            type(exc).__name__,
        )
        raise RuntimeError(
            f"Failed to initialize Google Gen AI client: {type(exc).__name__}."
        ) from exc


def _generate_embedding(
    text: str,
    task_type: str,
    client: Optional[genai.Client] = None,
) -> List[float]:
    """
    Internal helper to validate inputs, request an embedding from Gemini, and
    validate the returned vector.

    Args:
        text (str): Input text to be embedded.
        task_type (str): Gemini task type ('RETRIEVAL_DOCUMENT' or 'RETRIEVAL_QUERY').
        client (Optional[genai.Client]): Optional client instance (used for testing/dependency injection).

    Returns:
        List[float]: Validated 768-dimensional float embedding vector.

    Raises:
        TypeError: If text is not a string.
        ValueError: If text is empty/whitespace-only, or if Gemini returns an invalid vector.
        RuntimeError: If the Gemini API request fails.
    """
    # ---------------------------------------------------------
    # 1. Input Validation
    # ---------------------------------------------------------
    if isinstance(text, bool) or not isinstance(text, str):
        raise TypeError(
            f"Input text must be a string, got {type(text).__name__}."
        )

    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Input text must not be empty or whitespace-only.")

    # ---------------------------------------------------------
    # 2. Client Initialization
    # ---------------------------------------------------------
    if client is None:
        client = get_gemini_client()

    # ---------------------------------------------------------
    # 3. Request Embedding from Gemini API
    # ---------------------------------------------------------
    logger.info(
        "Requesting Gemini embedding (model: %s, dim: %d, task: %s, text_len: %d chars)...",
        EMBEDDING_MODEL,
        EMBEDDING_DIMENSIONS,
        task_type,
        len(clean_text),
    )

    try:
        response = _embed_content_with_retry(
            lambda: client.models.embed_content(
                model=EMBEDDING_MODEL,
                contents=clean_text,
                config=types.EmbedContentConfig(
                    task_type=task_type,
                    output_dimensionality=EMBEDDING_DIMENSIONS,
                ),
            ),
            max_transient_retries=2,
            max_rate_limit_retries=3,
        )
    except Exception as exc:
        logger.error(
            "Gemini embedding API request failed for task '%s': %s",
            task_type,
            type(exc).__name__,
        )
        if _is_daily_or_zero_quota_error(exc):
            raise RuntimeError(
                "Gemini embedding daily quota exceeded (429 RESOURCE_EXHAUSTED)."
            ) from exc
        raise RuntimeError(
            f"Gemini embedding API request failed: {type(exc).__name__}."
        ) from exc

    # ---------------------------------------------------------
    # 4. Response Validation
    # ---------------------------------------------------------
    if not response or not getattr(response, "embeddings", None):
        logger.error("Gemini API response did not contain an embeddings list.")
        raise ValueError("Gemini API response did not contain any embeddings.")

    # Validate that the embeddings collection contains at least one non-None item
    if not any(item is not None for item in response.embeddings) or response.embeddings[0] is None:
        logger.error("Gemini API response embeddings collection contains no non-None items.")
        raise ValueError(
            "Gemini API response embeddings collection contains no non-None items."
        )

    embedding_obj = response.embeddings[0]
    raw_values = getattr(embedding_obj, "values", None)

    if raw_values is None or not isinstance(raw_values, (list, tuple)):
        logger.error("Gemini API response embedding object contains no values sequence.")
        raise ValueError("Gemini API response did not contain valid embedding values.")

    if len(raw_values) != EMBEDDING_DIMENSIONS:
        logger.error(
            "Embedding dimension mismatch: expected %d, got %d.",
            EMBEDDING_DIMENSIONS,
            len(raw_values),
        )
        raise ValueError(
            f"Expected embedding to contain exactly {EMBEDDING_DIMENSIONS} dimensions, "
            f"got {len(raw_values)}."
        )

    # ---------------------------------------------------------
    # 5. Numerical Validation & Float Conversion
    # ---------------------------------------------------------
    validated_embedding: List[float] = []
    for idx, val in enumerate(raw_values):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(
                f"Embedding value at index {idx} must be numeric, got {type(val).__name__}."
            )
        f_val = float(val)
        if not math.isfinite(f_val):
            raise ValueError(
                f"Embedding value at index {idx} must be a finite number (not NaN or infinity)."
            )
        validated_embedding.append(f_val)

    logger.info(
        "Successfully generated and validated Gemini embedding (task: %s, dim: %d).",
        task_type,
        len(validated_embedding),
    )

    return validated_embedding


def embed_document(
    text: str,
    client: Optional[genai.Client] = None,
) -> List[float]:
    """
    Generates a 768-dimensional vector embedding for a transcript document chunk.
    Uses Gemini task type 'RETRIEVAL_DOCUMENT'.
    """
    return _generate_embedding(
        text=text,
        task_type="RETRIEVAL_DOCUMENT",
        client=client,
    )


def embed_documents(
    texts: List[str],
    batch_size: int = 50,
    client: Optional[genai.Client] = None,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    status_callback: Optional[Callable[[int, int, str], None]] = None,
) -> List[List[float]]:
    """
    Generates 768-dimensional RETRIEVAL_DOCUMENT embeddings in batches using a single
    shared Gemini client so multi-hour recordings embed quickly while honoring rate limits.
    """
    if not isinstance(texts, list):
        raise TypeError(f"texts must be a list of strings, got {type(texts).__name__}.")
    if not texts:
        return []

    clean_texts: List[str] = []
    for idx, t in enumerate(texts):
        if isinstance(t, bool) or not isinstance(t, str) or not t.strip():
            raise ValueError(f"Chunk text at index {idx} must be a non-empty string.")
        clean_texts.append(t.strip())

    active_client = client if client is not None else get_gemini_client()
    eff_batch = max(1, min(100, int(batch_size)))
    all_vectors: List[List[float]] = []
    total = len(clean_texts)

    for start in range(0, total, eff_batch):
        batch = clean_texts[start:start + eff_batch]
        contents = [types.Content(parts=[types.Part(text=txt)]) for txt in batch]

        def _on_rate_wait(wait_s: float, retry_num: int) -> None:
            if callable(status_callback):
                status_callback(
                    len(all_vectors),
                    total,
                    (
                        f"Generating searchable transcript ({len(all_vectors)}/{total} — "
                        f"waiting ~{int(round(wait_s))}s for API quota window)..."
                    ),
                )

        try:
            response = _embed_content_with_retry(
                lambda: active_client.models.embed_content(
                    model=EMBEDDING_MODEL,
                    contents=contents,
                    config=types.EmbedContentConfig(
                        task_type="RETRIEVAL_DOCUMENT",
                        output_dimensionality=EMBEDDING_DIMENSIONS,
                    ),
                ),
                max_transient_retries=2,
                max_rate_limit_retries=8,
                on_rate_limit_wait=_on_rate_wait,
            )
        except Exception as last_exc:
            if _is_daily_or_zero_quota_error(last_exc):
                raise RuntimeError(
                    "Gemini embedding daily quota exceeded (429 RESOURCE_EXHAUSTED)."
                ) from last_exc
            raise RuntimeError(f"Gemini batch embedding request failed: {type(last_exc).__name__}.") from last_exc

        raw_embeddings = getattr(response, "embeddings", None) or []
        if len(raw_embeddings) != len(batch):
            raise ValueError(
                f"Gemini batch embedding count mismatch: expected {len(batch)}, got {len(raw_embeddings)}."
            )

        for emb_obj in raw_embeddings:
            raw_vals = getattr(emb_obj, "values", None)
            if raw_vals is None or len(raw_vals) != EMBEDDING_DIMENSIONS:
                raise ValueError(
                    f"Expected {EMBEDDING_DIMENSIONS} embedding dimensions, got {len(raw_vals) if raw_vals is not None else 0}."
                )
            vec: List[float] = []
            for val in raw_vals:
                f_val = float(val)
                if not math.isfinite(f_val):
                    raise ValueError("Embedding vector contains non-finite value.")
                vec.append(f_val)
            all_vectors.append(vec)

        if callable(progress_callback):
            try:
                progress_callback(len(all_vectors), total)
            except Exception:
                pass

    return all_vectors


def embed_query(
    text: str,
    client: Optional[genai.Client] = None,
) -> List[float]:
    """
    Generates a 768-dimensional vector embedding for a user search query.
    Uses Gemini task type 'RETRIEVAL_QUERY'.

    Args:
        text (str): Search query string to embed.
        client (Optional[genai.Client]): Optional Google Gen AI client instance.

    Returns:
        List[float]: 768-dimensional float embedding vector.

    Raises:
        TypeError: If text is not a string.
        ValueError: If text is empty/whitespace-only, or if validation fails.
        RuntimeError: If Gemini API request fails.
    """
    return _generate_embedding(
        text=text,
        task_type="RETRIEVAL_QUERY",
        client=client,
    )
