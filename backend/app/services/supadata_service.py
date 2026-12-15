"""
Supadata YouTube Transcript API integration (server-side only).

Official endpoint:
- GET https://api.supadata.ai/v1/transcript?url=VIDEO_URL&mode=native&text=false
- GET https://api.supadata.ai/v1/transcript/{jobId}

Protects the 100-credit monthly free tier:
- Defaults to `mode=native` (1 credit) and never silently triggers AI generation (2 credits/min).
- Tracks monthly estimated credit usage in SQLite (`supadata_usage`).
- Persists async `jobId` before polling so Render restarts resume cleanly without double-billing.
"""

import logging
import math
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union
from urllib.parse import quote

import httpx

from app.services.pipeline_service import get_max_video_duration_seconds
from app.services.registry_service import get_db_connection

logger = logging.getLogger(__name__)

SUPADATA_TRANSCRIPT_ENDPOINT = "https://api.supadata.ai/v1/transcript"
DEFAULT_FREE_CREDIT_BUDGET = 100
DEFAULT_POLL_INTERVAL_SECONDS = 2.5
DEFAULT_POLL_TIMEOUT_SECONDS = 180.0
DEFAULT_HTTP_TIMEOUT_SECONDS = 25.0


def is_supadata_configured() -> bool:
    return bool(os.getenv("SUPADATA_API_KEY", "").strip())


def get_supadata_free_credit_budget() -> int:
    raw = os.getenv("SUPADATA_FREE_CREDIT_BUDGET", str(DEFAULT_FREE_CREDIT_BUDGET)).strip()
    try:
        val = int(raw)
        return max(1, val)
    except ValueError:
        return DEFAULT_FREE_CREDIT_BUDGET


def is_supadata_ai_generate_allowed() -> bool:
    return os.getenv("SUPADATA_ALLOW_AI_GENERATE", "false").strip().lower() in ("1", "true", "yes")


def _current_month_key() -> str:
    return time.strftime("%Y-%m", time.gmtime())


def init_supadata_usage_table(db_path: Optional[Union[str, Path]] = None) -> None:
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS supadata_usage (
                    month_key TEXT PRIMARY KEY,
                    credits_used INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );
                """
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def get_supadata_monthly_credits_used(db_path: Optional[Union[str, Path]] = None) -> int:
    month_key = _current_month_key()
    init_supadata_usage_table(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT credits_used FROM supadata_usage WHERE month_key = ?;",
            (month_key,),
        ).fetchone()
    return int(row["credits_used"]) if row is not None else 0


def record_supadata_credits(credits: int, db_path: Optional[Union[str, Path]] = None) -> int:
    if credits <= 0:
        return get_supadata_monthly_credits_used(db_path)
    month_key = _current_month_key()
    now = time.time()
    init_supadata_usage_table(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO supadata_usage (month_key, credits_used, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(month_key) DO UPDATE SET
                    credits_used = supadata_usage.credits_used + excluded.credits_used,
                    updated_at = excluded.updated_at;
                """,
                (month_key, int(credits), now),
            )
            row = conn.execute(
                "SELECT credits_used FROM supadata_usage WHERE month_key = ?;",
                (month_key,),
            ).fetchone()
            conn.execute("COMMIT;")
            return int(row["credits_used"]) if row is not None else int(credits)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def estimate_ai_generation_credits(duration_seconds: Optional[float]) -> Optional[int]:
    """Supadata AI transcription costs 2 credits per video minute (rounded up)."""
    if duration_seconds is None or not isinstance(duration_seconds, (int, float)) or duration_seconds <= 0:
        return None
    minutes = max(1, math.ceil(float(duration_seconds) / 60.0))
    return minutes * 2


def parse_supadata_payload(payload: Any) -> Optional[Dict[str, Any]]:
    """
    Converts a Supadata JSON response (`content`: [{text, offset(ms), duration(ms)}], `lang`)
    into EchoTrace's standard `{text, segments, language, provider}` transcript dictionary.
    Validates timestamps, segment ordering, empty cues, and the 3-hour max limit.
    """
    from app.services.url_providers import AVAILABILITY_UNSUPPORTED, URLSourceError

    if not isinstance(payload, dict):
        return None

    inner = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    raw_content = inner.get("content")
    lang = str(inner.get("lang") or payload.get("lang") or "en").strip() or "en"
    available_langs = inner.get("availableLangs") or payload.get("availableLangs") or []

    if isinstance(raw_content, str):
        clean_str = raw_content.strip()
        if not clean_str:
            return None
        from app.services.transcript_import_service import parse_imported_transcript

        parsed_txt = parse_imported_transcript(clean_str, filename="supadata.txt")
        parsed_txt["language"] = lang
        parsed_txt["provider"] = "supadata"
        if isinstance(available_langs, list):
            parsed_txt["available_langs"] = [str(x) for x in available_langs if x]
        return parsed_txt

    if not isinstance(raw_content, list):
        return None

    # Sort safely by offset if provided while preserving original sequence for ties
    indexed_items = []
    for idx, item in enumerate(raw_content):
        if not isinstance(item, dict):
            continue
        seg_text = " ".join(str(item.get("text") or "").split())
        if not seg_text:
            continue
        try:
            start_ms = float(item.get("offset") or 0.0)
            dur_ms = float(item.get("duration") or 0.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(start_ms) or not math.isfinite(dur_ms):
            continue
        indexed_items.append((max(0.0, start_ms), idx, max(0.0, dur_ms), seg_text))

    indexed_items.sort(key=lambda t: (t[0], t[1]))

    segments: List[Dict[str, Any]] = []
    text_parts: List[str] = []
    for start_ms, _orig_idx, dur_ms, seg_text in indexed_items:
        start_sec = round(max(0.0, start_ms / 1000.0), 2)
        end_sec = round(max(start_sec + 0.5, (start_ms + max(dur_ms, 500.0)) / 1000.0), 2)
        segments.append(
            {
                "id": len(segments),
                "start": start_sec,
                "end": end_sec,
                "text": seg_text,
            }
        )
        text_parts.append(seg_text)

    if not segments:
        return None

    total_duration = max(float(s["end"]) for s in segments)
    max_duration = float(get_max_video_duration_seconds())
    if total_duration > max_duration:
        max_hours = max_duration / 3600.0
        label = (
            f"{max_hours:.0f} hours ({int(max_duration):,} seconds)"
            if max_hours.is_integer()
            else f"{int(max_duration // 60)} minutes"
        )
        raise URLSourceError(
            f"Media duration exceeds the maximum allowed limit of {label}.",
            availability=AVAILABILITY_UNSUPPORTED,
            retryable=False,
        )

    out: Dict[str, Any] = {
        "text": " ".join(text_parts),
        "segments": segments,
        "language": lang,
        "provider": "supadata",
    }
    if isinstance(available_langs, list):
        out["available_langs"] = [str(x) for x in available_langs if x]
    return out


def _classify_http_error(resp: httpx.Response) -> Dict[str, Any]:
    """Maps non-200/202 Supadata responses to exact non-silent EchoTrace error states."""
    code = int(resp.status_code)
    body: Dict[str, Any] = {}
    try:
        parsed_body = resp.json()
        if isinstance(parsed_body, dict):
            body = parsed_body
    except Exception:
        body = {}

    err_code = str(body.get("error") or "").lower()
    err_msg = str(body.get("message") or body.get("details") or "").strip()

    if code == 402 or "upgrade-required" in err_code:
        return {
            "status": "insufficient_credits",
            "http_status": code,
            "retryable": False,
            "reason": (
                "Supadata free-tier credits or plan limits are exhausted (HTTP 402). "
                "Please upload an SRT/VTT transcript, paste transcript text, or upload the video file directly."
            ),
            "credits_used": 0,
        }

    if code == 403 or err_code == "forbidden":
        return {
            "status": "access_restricted",
            "http_status": code,
            "retryable": False,
            "reason": "This YouTube video is private, age/region-restricted, or inaccessible to Supadata.",
            "credits_used": 0,
        }

    if code == 404 or err_code == "not-found":
        return {
            "status": "unavailable",
            "http_status": code,
            "retryable": False,
            "reason": "This YouTube video could not be found or is unavailable.",
            "credits_used": 0,
        }

    if code == 429 or err_code == "limit-exceeded":
        has_upgrade_url = bool(body.get("upgradeUrl")) or "monthly" in err_msg.lower() or "credit" in err_msg.lower()
        if has_upgrade_url:
            return {
                "status": "insufficient_credits",
                "http_status": 429,
                "retryable": False,
                "reason": (
                    "Supadata monthly free quota (100 credits/month) has been reached. "
                    "Use Import Transcript (.srt, .vtt, or pasted text) or upload the video file directly."
                ),
                "credits_used": 0,
            }
        return {
            "status": "rate_limited",
            "http_status": 429,
            "retryable": True,
            "reason": "Supadata rate limit reached temporarily. Please retry shortly or import a transcript directly.",
            "credits_used": 0,
        }

    if code >= 500:
        return {
            "status": "provider_error",
            "http_status": code,
            "retryable": True,
            "reason": f"Supadata transcript service returned a temporary server error (HTTP {code}). Please retry shortly or import a transcript.",
            "credits_used": 0,
        }

    if code == 401:
        return {
            "status": "provider_error",
            "http_status": 401,
            "retryable": False,
            "reason": "Supadata API authentication failed on the server. Please check SUPADATA_API_KEY configuration.",
            "credits_used": 0,
        }

    return {
        "status": "provider_error",
        "http_status": code,
        "retryable": False,
        "reason": f"Supadata rejected the URL cleanly (HTTP {code}). Please verify the YouTube URL or import a transcript.",
        "credits_used": 0,
    }


def poll_supadata_job(
    supadata_job_id: str,
    api_key: Optional[str] = None,
    poll_interval_seconds: Optional[float] = None,
    max_wait_seconds: Optional[float] = None,
    on_poll_tick: Optional[Callable[[str, int], None]] = None,
) -> Dict[str, Any]:
    """
    Polls GET https://api.supadata.ai/v1/transcript/{jobId} until status reaches
    'completed' or 'failed', respecting bounded retries and timeout ceilings.
    """
    key = (api_key or os.getenv("SUPADATA_API_KEY", "")).strip()
    if not key or not supadata_job_id:
        return {"status": "not_configured", "reason": "SUPADATA_API_KEY is not configured.", "retryable": False}

    interval = float(poll_interval_seconds if poll_interval_seconds is not None else os.getenv("SUPADATA_POLL_INTERVAL_SECONDS", DEFAULT_POLL_INTERVAL_SECONDS))
    max_wait = float(max_wait_seconds if max_wait_seconds is not None else os.getenv("SUPADATA_POLL_MAX_SECONDS", DEFAULT_POLL_TIMEOUT_SECONDS))
    status_url = f"{SUPADATA_TRANSCRIPT_ENDPOINT}/{quote(supadata_job_id.strip(), safe='')}"
    headers = {"x-api-key": key, "Accept": "application/json"}

    deadline = time.monotonic() + max(5.0, max_wait)
    consecutive_transient = 0
    attempt = 0

    try:
        with httpx.Client(trust_env=False, timeout=DEFAULT_HTTP_TIMEOUT_SECONDS) as client:
            while True:
                attempt += 1
                if on_poll_tick:
                    on_poll_tick(supadata_job_id, attempt)

                resp = client.get(status_url, headers=headers)
                if resp.status_code == 200:
                    consecutive_transient = 0
                    data = resp.json() or {}
                    job_state = str(data.get("status") or "").strip().lower()
                    if job_state in ("queued", "active", "processing"):
                        if time.monotonic() >= deadline:
                            return {
                                "status": "timeout",
                                "job_id": supadata_job_id,
                                "retryable": True,
                                "reason": "Supadata transcript job timed out while still processing. Retry shortly or import an SRT/VTT transcript.",
                                "credits_used": 0,
                            }
                        time.sleep(max(0.1, min(interval, max(0.1, deadline - time.monotonic()))))
                        continue
                    if job_state == "failed":
                        err_obj = data.get("error")
                        err_detail = str(err_obj.get("message") if isinstance(err_obj, dict) else (err_obj or "")).strip()
                        return {
                            "status": "no_captions",
                            "job_id": supadata_job_id,
                            "retryable": False,
                            "reason": err_detail or "Supadata could not extract captions for this video. Please upload SRT/VTT or paste transcript text.",
                            "credits_used": 0,
                        }
                    if job_state == "completed" or "content" in data or "result" in data:
                        transcript = parse_supadata_payload(data)
                        if not transcript:
                            return {
                                "status": "no_captions",
                                "job_id": supadata_job_id,
                                "retryable": False,
                                "reason": "Supadata completed the job but returned an empty transcript. Please import SRT/VTT captions or upload the video.",
                                "credits_used": 0,
                            }
                        return {
                            "status": "completed",
                            "job_id": supadata_job_id,
                            "transcript": transcript,
                            "language": transcript.get("language", "en"),
                            "credits_used": 0,
                        }

                    return {
                        "status": "provider_error",
                        "job_id": supadata_job_id,
                        "retryable": False,
                        "reason": f"Unexpected Supadata job status '{job_state or 'unknown'}'.",
                        "credits_used": 0,
                    }

                if resp.status_code in (429, 500, 502, 503, 504):
                    classified = _classify_http_error(resp)
                    if not classified.get("retryable"):
                        classified["job_id"] = supadata_job_id
                        return classified
                    consecutive_transient += 1
                    if consecutive_transient >= 3 or time.monotonic() >= deadline:
                        classified["job_id"] = supadata_job_id
                        return classified
                    time.sleep(min(interval * consecutive_transient, 5.0))
                    continue

                classified = _classify_http_error(resp)
                classified["job_id"] = supadata_job_id
                return classified
    except httpx.TimeoutException:
        return {
            "status": "timeout",
            "job_id": supadata_job_id,
            "retryable": True,
            "reason": "Timed out polling Supadata transcript job status.",
            "credits_used": 0,
        }


def retrieve_supadata_youtube_transcript(
    url: str,
    expected_duration_seconds: Optional[float] = None,
    existing_job_id: Optional[str] = None,
    on_job_created: Optional[Callable[[str], None]] = None,
    on_poll_tick: Optional[Callable[[str, int], None]] = None,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Retrieves a YouTube transcript cleanly via Supadata:
    1. If `existing_job_id` is supplied (resumed after Render restart), resumes polling it directly.
    2. Checks local monthly budget before issuing paid requests.
    3. Requests `mode=native&text=false` first (1 credit) and handles HTTP 200, 202 (async jobId),
       206 (no native captions), 402, 403, 404, 429, and 5xx cleanly.
    4. Never triggers AI-generated transcription (2 credits/min) unless SUPADATA_ALLOW_AI_GENERATE=true
       and expected credit cost fits within remaining monthly budget.
    """
    api_key = os.getenv("SUPADATA_API_KEY", "").strip()
    if not api_key or not url:
        return {
            "status": "not_configured",
            "retryable": False,
            "reason": "Supadata API key (SUPADATA_API_KEY) is not configured on this server.",
            "credits_used": 0,
        }

    # Resume existing async job immediately without consuming additional credits
    if existing_job_id and str(existing_job_id).strip():
        return poll_supadata_job(
            supadata_job_id=str(existing_job_id).strip(),
            api_key=api_key,
            on_poll_tick=on_poll_tick,
        )

    budget = get_supadata_free_credit_budget()
    used_before = get_supadata_monthly_credits_used(db_path=db_path)
    if used_before >= budget:
        return {
            "status": "insufficient_credits",
            "retryable": False,
            "reason": (
                f"Configured Supadata monthly credit budget ({used_before}/{budget} credits) reached. "
                "Please import SRT/VTT captions, paste transcript text, or upload the video file directly."
            ),
            "credits_used": 0,
        }

    headers = {"x-api-key": api_key, "Accept": "application/json"}
    params = {"url": url, "text": "false", "mode": "native"}

    def _call_transcript_endpoint(req_params: Dict[str, str], credit_cost: int) -> Dict[str, Any]:
        last_transient: Optional[Dict[str, Any]] = None
        for attempt in range(2):
            try:
                with httpx.Client(trust_env=False, timeout=DEFAULT_HTTP_TIMEOUT_SECONDS) as client:
                    resp = client.get(SUPADATA_TRANSCRIPT_ENDPOINT, params=req_params, headers=headers)
            except httpx.TimeoutException:
                last_transient = {
                    "status": "timeout",
                    "retryable": True,
                    "reason": "Timed out connecting to Supadata transcript API.",
                    "credits_used": 0,
                }
                if attempt == 0:
                    time.sleep(1.5)
                    continue
                return last_transient
            except Exception as exc:
                logger.warning("Supadata transcript HTTP request failed cleanly (%s).", type(exc).__name__)
                return {
                    "status": "provider_error",
                    "retryable": True,
                    "reason": "Could not reach Supadata transcript service cleanly.",
                    "credits_used": 0,
                }

            if resp.status_code == 200:
                record_supadata_credits(credit_cost, db_path=db_path)
                payload = resp.json() or {}
                transcript = parse_supadata_payload(payload)
                if not transcript:
                    return {
                        "status": "no_captions",
                        "retryable": False,
                        "reason": (
                            "Supadata returned an empty transcript for this video. "
                            "Please upload an SRT/VTT file, paste transcript text, or upload the video directly."
                        ),
                        "credits_used": credit_cost,
                    }
                return {
                    "status": "completed",
                    "transcript": transcript,
                    "language": transcript.get("language", "en"),
                    "credits_used": credit_cost,
                }

            if resp.status_code == 202:
                record_supadata_credits(credit_cost, db_path=db_path)
                data = resp.json() or {}
                job_id = str(data.get("jobId") or "").strip()
                if not job_id:
                    return {
                        "status": "provider_error",
                        "retryable": False,
                        "reason": "Supadata returned HTTP 202 without a valid jobId.",
                        "credits_used": credit_cost,
                    }
                if on_job_created:
                    on_job_created(job_id)
                polled = poll_supadata_job(
                    supadata_job_id=job_id,
                    api_key=api_key,
                    on_poll_tick=on_poll_tick,
                )
                polled["credits_used"] = credit_cost
                return polled

            if resp.status_code == 206:
                record_supadata_credits(1, db_path=db_path)
                return {
                    "status": "native_unavailable",
                    "http_status": 206,
                    "retryable": False,
                    "credits_used": 1,
                    "reason": "Native YouTube captions are unavailable for this video.",
                }

            classified = _classify_http_error(resp)
            if classified.get("retryable") and attempt == 0:
                last_transient = classified
                time.sleep(1.5)
                continue
            return classified

        return last_transient or {"status": "provider_error", "retryable": True, "reason": "Supadata request failed.", "credits_used": 0}

    native_res = _call_transcript_endpoint(params, credit_cost=1)
    if native_res["status"] != "native_unavailable":
        return native_res

    # Native captions do not exist (HTTP 206). Never silently incur 2 credits/min AI costs.
    used_now = get_supadata_monthly_credits_used(db_path=db_path)
    remaining = max(0, budget - used_now)
    expected_ai_cost = estimate_ai_generation_credits(expected_duration_seconds)

    if not is_supadata_ai_generate_allowed():
        return {
            "status": "no_captions",
            "retryable": False,
            "credits_used": native_res.get("credits_used", 1),
            "reason": (
                "No native YouTube captions exist for this video (AI transcription skipped to protect your "
                "100-credit monthly free budget). Upload an SRT or VTT file, paste transcript text, or upload the video directly."
            ),
        }

    if expected_ai_cost is None:
        return {
            "status": "no_captions",
            "retryable": False,
            "credits_used": native_res.get("credits_used", 1),
            "reason": (
                "No native YouTube captions exist and video duration is unknown, so AI transcription credit cost "
                "(2 credits/min) cannot be verified against your free budget. Please import a transcript or upload the video."
            ),
        }

    if expected_ai_cost > remaining:
        return {
            "status": "no_captions",
            "retryable": False,
            "credits_used": native_res.get("credits_used", 1),
            "reason": (
                f"No native captions exist for this video, and AI transcription (~{expected_ai_cost} credits at 2 credits/min) "
                f"exceeds your remaining Supadata budget ({remaining}/{budget} credits). Please import SRT/VTT, paste transcript, or upload the video."
            ),
        }

    ai_res = _call_transcript_endpoint({"url": url, "text": "false", "mode": "generate"}, credit_cost=expected_ai_cost)
    ai_res["credits_used"] = int(native_res.get("credits_used", 1)) + int(ai_res.get("credits_used", 0))
    return ai_res
