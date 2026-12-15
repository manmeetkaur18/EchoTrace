import json
import logging
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.services.audio_service import get_max_video_duration_seconds
from app.services.pipeline_service import validate_normalized_transcript

logger = logging.getLogger(__name__)

ALLOWED_TRANSCRIPT_EXTENSIONS = {".srt", ".vtt", ".txt", ".json"}
MAX_TRANSCRIPT_BYTES = 10 * 1024 * 1024  # 10 MB text upper bound

_SRT_VTT_CUE_RE = re.compile(
    r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?(?:\s+.*)?$"
)
_STANDALONE_TS_RE = re.compile(r"^\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?\s*$")
_INLINE_TS_RE = re.compile(
    r"^\s*[\[\(]?(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?[\]\)]?(?:\s*[-–—:]\s*|\s+)(.+?)\s*$"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _ts_parts_to_seconds(hours: Optional[str], minutes: str, seconds: str, millis: Optional[str] = None) -> float:
    h = int(hours) if hours is not None else 0
    m = int(minutes)
    s = int(seconds)
    if s >= 60 or (hours is not None and m >= 60):
        raise ValueError(f"Invalid timestamp '{hours + ':' if hours is not None else ''}{minutes}:{seconds}' (seconds and minutes must be < 60).")
    ms = int(millis.ljust(3, "0")) if millis else 0
    if m >= 60 and hours is None:
        return round(m * 60 + s + ms / 1000.0, 3)
    return round(h * 3600 + m * 60 + s + ms / 1000.0, 3)


def _clean_caption_text(raw: str) -> str:
    no_tags = _HTML_TAG_RE.sub(" ", raw or "")
    return re.sub(r"\s+", " ", no_tags).strip()


def _parse_json_transcript(raw_text: str, strict: bool = False) -> Optional[Dict[str, Any]]:
    stripped = raw_text.strip()
    if not stripped or stripped[0] not in ("{", "["):
        if strict:
            raise ValueError("JSON transcript file must contain a JSON object or array of segments.")
        return None
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError as exc:
        if strict:
            raise ValueError("Invalid JSON transcript format. Provide valid JSON with a non-empty 'segments' array.") from exc
        return None

    language = "unknown"
    raw_items: Any = payload
    if isinstance(payload, dict):
        language = str(payload.get("language") or "unknown")
        raw_items = payload.get("segments")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("JSON transcript must contain a non-empty 'segments' array.")

    segments: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise ValueError(f"JSON transcript segment at index {idx} must be an object.")
        text = _clean_caption_text(str(item.get("text") or ""))
        if not text:
            continue
        start_val = item.get("start", item.get("offset", item.get("start_seconds")))
        if isinstance(start_val, bool) or not isinstance(start_val, (int, float)):
            raise ValueError(f"JSON transcript segment at index {idx} is missing a numeric 'start' timestamp.")
        start_f = float(start_val)
        end_val = item.get("end", item.get("end_seconds"))
        if isinstance(end_val, (int, float)) and not isinstance(end_val, bool):
            end_f = float(end_val)
        elif isinstance(item.get("duration"), (int, float)) and not isinstance(item.get("duration"), bool):
            end_f = start_f + max(0.0, float(item["duration"]))
        else:
            end_f = start_f + 4.0
        if end_f < start_f:
            end_f = start_f
        segments.append({"id": len(segments), "start": round(start_f, 3), "end": round(end_f, 3), "text": text})

    if not segments:
        raise ValueError("JSON transcript contained no readable text segments.")
    return validate_normalized_transcript({"segments": segments, "language": language})


def _parse_srt_or_vtt(raw_text: str, require_cues: bool = False) -> Optional[Dict[str, Any]]:
    lines = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    has_cue = any(_SRT_VTT_CUE_RE.match(line) for line in lines[:200])
    if not has_cue:
        if require_cues:
            raise ValueError(
                "Invalid or empty subtitle file (.srt / .vtt): expected valid cue timestamps like '00:00:01,000 --> 00:00:05,000'."
            )
        return None

    segments: List[Dict[str, Any]] = []
    last_cue_lines: List[str] = []
    idx = 0
    total = len(lines)
    while idx < total:
        line = lines[idx].strip()
        upper_line = line.upper()
        if not line or upper_line.startswith("WEBVTT") or upper_line.startswith("KIND:") or upper_line.startswith("LANGUAGE:"):
            idx += 1
            continue
        if upper_line.startswith(("NOTE", "STYLE", "REGION")) and "-->" not in line:
            idx += 1
            while idx < total and lines[idx].strip():
                idx += 1
            continue
        cue_match = _SRT_VTT_CUE_RE.match(line)
        if not cue_match:
            if "-->" in line and require_cues:
                raise ValueError(
                    f"Malformed subtitle cue timestamp near line {idx + 1}: expected 'HH:MM:SS --> HH:MM:SS'."
                )
            idx += 1
            continue
        start_s = _ts_parts_to_seconds(cue_match.group(1), cue_match.group(2), cue_match.group(3), cue_match.group(4))
        end_s = _ts_parts_to_seconds(cue_match.group(5), cue_match.group(6), cue_match.group(7), cue_match.group(8))
        if end_s < start_s:
            end_s = start_s
        idx += 1
        cue_lines: List[str] = []
        while idx < total and lines[idx].strip():
            cleaned_line = _clean_caption_text(lines[idx].strip())
            if cleaned_line:
                cue_lines.append(cleaned_line)
            idx += 1
        if not cue_lines:
            continue

        deduped_lines = list(cue_lines)
        if segments and last_cue_lines and abs(segments[-1]["end"] - start_s) <= 0.5:
            max_overlap = min(len(last_cue_lines), len(cue_lines))
            for k in range(max_overlap, 0, -1):
                if last_cue_lines[-k:] == cue_lines[:k]:
                    deduped_lines = cue_lines[k:]
                    break

        last_cue_lines = cue_lines
        text = " ".join(deduped_lines).strip()
        if text:
            if segments and segments[-1]["text"] == text and abs(segments[-1]["end"] - start_s) <= 0.5:
                segments[-1]["end"] = max(segments[-1]["end"], end_s)
            else:
                segments.append({"id": len(segments), "start": start_s, "end": end_s, "text": text})
        elif segments and abs(segments[-1]["end"] - start_s) <= 0.5:
            segments[-1]["end"] = max(segments[-1]["end"], end_s)
    if not segments:
        raise ValueError("Subtitle file (.srt / .vtt) contains timestamps but no readable dialogue text.")
    return validate_normalized_transcript({"segments": segments, "language": "unknown"})


def _parse_timestamped_text(raw_text: str, duration_hint_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    entries: List[Tuple[float, str]] = []
    pending_ts: Optional[float] = None
    pending_lines: List[str] = []

    def _flush_pending() -> None:
        nonlocal pending_ts, pending_lines
        if pending_ts is not None:
            cleaned = _clean_caption_text(" ".join(pending_lines))
            if cleaned:
                entries.append((pending_ts, cleaned))
        pending_ts = None
        pending_lines = []

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        ts_only = _STANDALONE_TS_RE.match(stripped)
        if ts_only:
            _flush_pending()
            pending_ts = _ts_parts_to_seconds(ts_only.group(1), ts_only.group(2), ts_only.group(3), ts_only.group(4))
            continue
        inline_match = _INLINE_TS_RE.match(stripped)
        if inline_match:
            _flush_pending()
            ts_val = _ts_parts_to_seconds(
                inline_match.group(1),
                inline_match.group(2),
                inline_match.group(3),
                inline_match.group(4),
            )
            cleaned_inline = _clean_caption_text(inline_match.group(5))
            if cleaned_inline:
                entries.append((ts_val, cleaned_inline))
            continue
        if pending_ts is not None:
            pending_lines.append(stripped)

    _flush_pending()
    if len(entries) < 1:
        return None

    # Sort or repair non-decreasing boundaries gracefully
    segments: List[Dict[str, Any]] = []
    for idx, (start_val, text) in enumerate(entries):
        if idx + 1 < len(entries):
            next_start = entries[idx + 1][0]
            end_val = next_start if next_start >= start_val else start_val + 4.0
        else:
            if duration_hint_seconds is not None and math.isfinite(duration_hint_seconds) and duration_hint_seconds >= start_val:
                end_val = round(duration_hint_seconds, 3)
            else:
                word_est = max(4.0, min(20.0, len(text.split()) * 0.45))
                end_val = round(start_val + word_est, 3)
        segments.append({
            "id": idx,
            "start": round(start_val, 3),
            "end": round(max(start_val, end_val), 3),
            "text": text,
        })
    return validate_normalized_transcript({"segments": segments, "language": "unknown"})


def _parse_plain_text_fallback(raw_text: str, duration_hint_seconds: Optional[float] = None) -> Dict[str, Any]:
    cleaned = _clean_caption_text(raw_text)
    if not cleaned:
        raise ValueError("Transcript content is empty.")
    if not re.search(r"[^\W_]", cleaned):
        raise ValueError("Transcript content does not contain readable text.")

    # Split into sentence-sized pieces (~350 chars max)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", raw_text.strip()) if s.strip()]
    grouped: List[str] = []
    buf: List[str] = []
    buf_len = 0
    for sent in sentences:
        clean_sent = _clean_caption_text(sent)
        if not clean_sent:
            continue
        if buf and buf_len + len(clean_sent) > 350:
            grouped.append(" ".join(buf))
            buf = [clean_sent]
            buf_len = len(clean_sent)
        else:
            buf.append(clean_sent)
            buf_len += len(clean_sent) + 1
    if buf:
        grouped.append(" ".join(buf))

    if not grouped:
        raise ValueError("Transcript content does not contain readable text.")

    total_est = (
        float(duration_hint_seconds)
        if duration_hint_seconds is not None and math.isfinite(duration_hint_seconds) and duration_hint_seconds > 0
        else max(10.0, sum(max(4.0, len(g.split()) * 0.42) for g in grouped))
    )
    total_words = max(1, sum(max(1, len(g.split())) for g in grouped))

    cursor = 0.0
    segments: List[Dict[str, Any]] = []
    for idx, chunk in enumerate(grouped):
        share = max(1, len(chunk.split())) / total_words
        span = total_est * share
        start_val = round(cursor, 2)
        end_val = round(total_est if idx == len(grouped) - 1 else cursor + span, 2)
        cursor = end_val
        segments.append({"id": idx, "start": start_val, "end": max(start_val, end_val), "text": chunk})

    return validate_normalized_transcript({"segments": segments, "language": "unknown"})


def parse_imported_transcript(
    raw_text: str,
    filename: Optional[str] = None,
    duration_hint_seconds: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Parses pasted YouTube transcript text or uploaded .srt, .vtt, .txt, or .json files
    into EchoTrace's normalized timestamped transcript schema and enforces the 3-hour limit.
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Please provide transcript text or upload a .srt, .vtt, .txt, or .json transcript file.")

    raw_text = raw_text.lstrip("\ufeff")
    if "\x00" in raw_text:
        raise ValueError("Transcript contains binary or unreadable characters.")
    if not raw_text.strip():
        raise ValueError("Please provide transcript text or upload a .srt, .vtt, .txt, or .json transcript file.")

    if len(raw_text.encode("utf-8", errors="ignore")) > MAX_TRANSCRIPT_BYTES:
        raise ValueError("Transcript file exceeds the maximum allowed text limit of 10 MB.")

    ext = Path(filename).suffix.lower() if filename else ""
    if ext and ext not in ALLOWED_TRANSCRIPT_EXTENSIONS:
        raise ValueError(
            f"Unsupported transcript format '{ext}'. Supported transcript files: .srt, .vtt, .txt, .json."
        )

    stripped_start = raw_text.lstrip()
    strict_json = ext == ".json" or stripped_start.startswith("{") or bool(re.match(r"^\[\s*(?:\{|\]|$)", stripped_start))
    require_sub_cues = ext in (".srt", ".vtt") or stripped_start.upper().startswith("WEBVTT") or "-->" in raw_text

    parsed: Optional[Dict[str, Any]] = None
    if strict_json:
        parsed = _parse_json_transcript(raw_text, strict=True)

    if parsed is None:
        parsed = _parse_srt_or_vtt(raw_text, require_cues=require_sub_cues)

    if parsed is None:
        parsed = _parse_timestamped_text(raw_text, duration_hint_seconds=duration_hint_seconds)

    if parsed is None:
        parsed = _parse_plain_text_fallback(raw_text, duration_hint_seconds=duration_hint_seconds)

    segments = parsed.get("segments") or []
    max_end = max(float(s["end"]) for s in segments) if segments else 0.0
    max_duration = get_max_video_duration_seconds()
    if max_end > max_duration:
        raise ValueError(
            f"Transcript duration ({max_end:.0f}s) exceeds the maximum allowed limit of 3 hours ({int(max_duration)} seconds)."
        )

    return parsed
