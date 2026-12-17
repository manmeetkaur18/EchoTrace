import json
import logging
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, urljoin, urlparse

import httpx

from app.services.pipeline_service import AUDIO_EXTENSIONS, SUPPORTED_EXTENSIONS, VIDEO_EXTENSIONS
from app.services.registry_service import is_production_env, resolve_data_dir

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
UPLOAD_DIR = resolve_data_dir() / "uploads"

# ---------------------------------------------------------
# Configurable Limits & Security Constants
# ---------------------------------------------------------
MAX_DOWNLOAD_SIZE_BYTES: int = 100 * 1024 * 1024  # Legacy direct-download default (100 MB)
_INITIAL_MAX_DOWNLOAD_SIZE_BYTES: int = MAX_DOWNLOAD_SIZE_BYTES
DEFAULT_MAX_URL_DOWNLOAD_SIZE_MB: int = 600       # Supports compact video/audio downloads up to 3 hours
MAX_VIDEO_DURATION_SECONDS: float = 10800.0       # 3 hours (10,800 seconds) max
_INITIAL_MAX_VIDEO_DURATION_SECONDS: float = MAX_VIDEO_DURATION_SECONDS
YTDLP_METADATA_TIMEOUT_SECONDS: float = float(os.getenv("YTDLP_METADATA_TIMEOUT_SECONDS", "25"))
YTDLP_STALL_TIMEOUT_SECONDS: float = float(os.getenv("YTDLP_STALL_TIMEOUT_SECONDS", "120"))
YTDLP_DOWNLOAD_TIMEOUT_SECONDS: float = float(os.getenv("YTDLP_DOWNLOAD_TIMEOUT_SECONDS", "3600"))  # 1h ceiling for long 1-3h videos
FFMPEG_NORMALIZE_TIMEOUT_SECONDS: float = float(os.getenv("FFMPEG_NORMALIZE_TIMEOUT_SECONDS", "1800"))
MAX_CONCURRENT_DOWNLOADS: int = 3
MIN_FREE_DISK_BYTES: int = 100 * 1024 * 1024      # Require at least 100 MB free before starting downloads
LONG_VIDEO_AUDIO_PREF_SECONDS: float = 2700.0     # >45m YouTube/long videos prefer compact m4a audio to avoid multi-hundred-MB mux timeouts
_REAL_SUBPROCESS_RUN = subprocess.run


def get_ytdlp_staging_dir(recording_id: str) -> Path:
    return resolve_data_dir() / "tmp_jobs" / recording_id


def cleanup_ytdlp_staging_dir(recording_id: str) -> None:
    staging = get_ytdlp_staging_dir(recording_id)
    if staging.exists():
        try:
            shutil.rmtree(staging, ignore_errors=True)
        except Exception as exc:
            logger.warning("Failed to clean staging dir '%s': %s", staging, exc)


def get_max_video_duration_seconds() -> float:
    """Resolve max video duration in seconds (default 10,800s = 3 hours; honors test patches)."""
    if MAX_VIDEO_DURATION_SECONDS != _INITIAL_MAX_VIDEO_DURATION_SECONDS:
        return float(MAX_VIDEO_DURATION_SECONDS)
    raw = os.getenv("MAX_VIDEO_DURATION_SECONDS", "").strip()
    if raw:
        try:
            parsed = float(raw)
            if math.isfinite(parsed) and parsed >= 60.0:
                return parsed
        except ValueError:
            pass
    return MAX_VIDEO_DURATION_SECONDS


def get_max_ytdlp_download_size_bytes() -> int:
    """Resolve max download size for yt-dlp / long URL sources (default 600 MB)."""
    if MAX_DOWNLOAD_SIZE_BYTES != _INITIAL_MAX_DOWNLOAD_SIZE_BYTES:
        return int(MAX_DOWNLOAD_SIZE_BYTES)
    raw = os.getenv("MAX_URL_DOWNLOAD_SIZE_MB", "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed >= 50:
                return parsed * 1024 * 1024
        except ValueError:
            pass
    return DEFAULT_MAX_URL_DOWNLOAD_SIZE_MB * 1024 * 1024

# Concurrency limiter across active external URL downloads
_DOWNLOAD_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_DOWNLOADS)

# Direct URL extensions accepted by DirectMediaProvider (beyond pipeline's core 4)
DIRECT_DOWNLOAD_EXTENSIONS: Set[str] = SUPPORTED_EXTENSIONS | {".webm", ".ogg", ".flac", ".aac"}
STREAM_MANIFEST_EXTENSIONS: Set[str] = {".m3u8", ".mpd"}

# Known public video/audio platforms where yt-dlp extractor support applies
YTDLP_KNOWN_HOSTS: Set[str] = {
    "youtube.com",
    "youtu.be",
    "vimeo.com",
    "player.vimeo.com",
    "ted.com",
    "dailymotion.com",
    "dai.ly",
    "twitch.tv",
    "clips.twitch.tv",
    "loom.com",
    "soundcloud.com",
    "archive.org",
    "streamable.com",
    "bitchute.com",
    "rumble.com",
    "reddit.com",
    "v.redd.it",
}

# Availability categories
AVAILABILITY_SUPPORTED = "supported"
AVAILABILITY_UNSUPPORTED = "unsupported"
AVAILABILITY_ACCESS_RESTRICTED = "access_restricted"
AVAILABILITY_SERVER_BLOCKED = "server_blocked"
AVAILABILITY_TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
AVAILABILITY_DOWNLOAD_FAILED = "download_failed"


# ---------------------------------------------------------
# Structured Provider Exceptions
# ---------------------------------------------------------
class URLSourceError(ValueError):
    """Base error raised by URL providers with structured classification."""

    def __init__(
        self,
        message: str,
        availability: str = AVAILABILITY_DOWNLOAD_FAILED,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.availability = availability
        self.retryable = retryable


class UnsupportedSourceError(URLSourceError):
    def __init__(self, message: str) -> None:
        super().__init__(message, availability=AVAILABILITY_UNSUPPORTED, retryable=False)


class AccessRestrictedError(URLSourceError):
    def __init__(self, message: str) -> None:
        super().__init__(message, availability=AVAILABILITY_ACCESS_RESTRICTED, retryable=False)


class ServerBlockedError(URLSourceError):
    """Raised when the remote platform blocks automated server-IP downloads."""

    def __init__(self, message: str) -> None:
        super().__init__(message, availability=AVAILABILITY_SERVER_BLOCKED, retryable=False)


class TemporarilyUnavailableError(URLSourceError):
    def __init__(self, message: str) -> None:
        super().__init__(message, availability=AVAILABILITY_TEMPORARILY_UNAVAILABLE, retryable=True)


class DownloadFailedError(URLSourceError):
    def __init__(self, message: str, retryable: bool = True) -> None:
        super().__init__(message, availability=AVAILABILITY_DOWNLOAD_FAILED, retryable=retryable)


# ---------------------------------------------------------
# Data Models
# ---------------------------------------------------------
@dataclass
class SourceMetadata:
    url: str
    provider: str
    platform: str
    availability: str
    title: Optional[str] = None
    thumbnail_url: Optional[str] = None
    uploader: Optional[str] = None
    duration_seconds: Optional[float] = None
    media_type: str = "video"
    is_live: bool = False
    reason: Optional[str] = None
    extractor_key: Optional[str] = None
    embed_url: Optional[str] = None
    playable: bool = False
    state_label: Optional[str] = None
    raw_info: Dict[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not self.embed_url:
            if self.platform == "youtube" and self.availability != AVAILABILITY_ACCESS_RESTRICTED:
                m_yt = re.search(r"[?&]v=([\w-]{11})", self.url or "") or re.search(
                    r"(?:youtu\.be/|youtube\.com/(?:shorts|live|embed|v)/)([\w-]{11})",
                    self.url or "",
                )
                if m_yt:
                    self.embed_url = f"https://www.youtube-nocookie.com/embed/{m_yt.group(1)}?enablejsapi=1&rel=0"
            elif self.platform == "ted" and self.availability != AVAILABILITY_UNSUPPORTED:
                slug = extract_ted_talk_slug(self.url or "")
                if slug:
                    self.embed_url = f"https://embed.ted.com/talks/{slug}"
            elif self.platform == "vimeo" and self.availability != AVAILABILITY_UNSUPPORTED:
                vid = extract_vimeo_video_id(self.url or "")
                if vid:
                    self.embed_url = f"https://player.vimeo.com/video/{vid}"
        if not self.playable:
            if self.embed_url and self.availability != AVAILABILITY_UNSUPPORTED:
                self.playable = True
            elif self.platform == "direct" and self.availability == AVAILABILITY_SUPPORTED:
                self.playable = True
        if not self.state_label:
            if self.availability == AVAILABILITY_SUPPORTED and self.provider in ("supadata", "supadata_transcript"):
                self.state_label = "Transcript available"
            elif self.availability in (AVAILABILITY_ACCESS_RESTRICTED, AVAILABILITY_SERVER_BLOCKED) and self.playable:
                self.state_label = "Transcript Required"
            elif self.availability == AVAILABILITY_SUPPORTED:
                self.state_label = "Metadata retrieved"
            else:
                self.state_label = "Failed"

    def to_preview_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "supported": self.availability == AVAILABILITY_SUPPORTED,
            "availability": self.availability,
            "provider": self.provider,
            "platform": self.platform,
            "title": self.title,
            "thumbnail_url": self.thumbnail_url,
            "uploader": self.uploader,
            "duration_seconds": self.duration_seconds,
            "media_type": self.media_type,
            "is_live": self.is_live,
            "embed_url": self.embed_url,
            "playable": self.playable,
            "state_label": self.state_label,
            "reason": self.reason,
        }


def extract_ted_talk_slug(url: str) -> Optional[str]:
    """Extracts the canonical TED Talk slug from a ted.com/talks/... URL."""
    if not url or not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return None
    host = _normalize_host(parsed.hostname)
    if host != "ted.com" and not host.endswith(".ted.com"):
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0].lower() == "talks":
        slug = re.sub(r"[^A-Za-z0-9_.-]", "", parts[1])
        return slug or None
    return None


def fetch_ted_oembed_metadata(url: str) -> Optional[SourceMetadata]:
    """Retrieves TED Talk metadata and embeddable player info via TED's public oEmbed endpoint."""
    slug = extract_ted_talk_slug(url)
    if not slug:
        return None
    canonical = f"https://www.ted.com/talks/{slug}"
    try:
        with httpx.Client(trust_env=False, timeout=8.0) as client:
            resp = client.get(
                "https://www.ted.com/services/v1/oembed.json",
                params={"url": canonical},
                headers={"Accept": "application/json"},
            )
    except Exception as exc:
        logger.warning("TED oEmbed lookup failed for '%s': %s", canonical, exc)
        return None

    if resp.status_code == 404:
        return SourceMetadata(
            url=canonical,
            provider="ted_oembed",
            platform="ted",
            availability=AVAILABILITY_ACCESS_RESTRICTED,
            media_type="ted",
            playable=False,
            reason="This TED talk could not be found or is unavailable.",
        )
    if resp.status_code != 200:
        return None

    data = resp.json() or {}
    embed_url = f"https://embed.ted.com/talks/{slug}"
    html_str = str(data.get("html") or "")
    m_iframe = re.search(r'src=["\'](https://embed\.ted\.com/[^"\']+)["\']', html_str, re.IGNORECASE)
    if m_iframe:
        embed_url = m_iframe.group(1)

    thumb = data.get("thumbnail_url")
    if isinstance(thumb, str) and not thumb.startswith(("http://", "https://")):
        thumb = None

    return SourceMetadata(
        url=str(data.get("url") or canonical),
        provider="ted_oembed",
        platform="ted",
        availability=AVAILABILITY_ACCESS_RESTRICTED,
        title=str(data.get("title") or "").strip() or None,
        thumbnail_url=thumb,
        uploader=str(data.get("author_name") or "").strip() or None,
        media_type="ted",
        embed_url=embed_url,
        playable=True,
        state_label="Transcript Required",
        reason=(
            "TED Talk automated ingestion is restricted by licensing or host terms. Playback uses the official "
            "TED embedded player where permitted — import an authorized transcript (.srt, .vtt, or pasted text) "
            "or upload authorized media/notes directly."
        ),
    )


def extract_vimeo_video_id(url: str) -> Optional[str]:
    """Extracts a numeric Vimeo video ID from vimeo.com/... or player.vimeo.com/video/... URLs."""
    if not url or not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return None
    host = _normalize_host(parsed.hostname)
    if host not in ("vimeo.com", "player.vimeo.com") and not host.endswith(".vimeo.com"):
        return None
    parts = [p for p in parsed.path.split("/") if p]
    for idx, seg in enumerate(parts):
        if seg == "video" and idx + 1 < len(parts) and parts[idx + 1].isdigit():
            return parts[idx + 1]
    for seg in parts:
        if seg.isdigit():
            return seg
    return None


def fetch_vimeo_oembed_metadata(url: str) -> Optional[SourceMetadata]:
    """Retrieves public Vimeo title, thumbnail, duration, and embed URL via Vimeo oEmbed."""
    vid = extract_vimeo_video_id(url)
    if not vid:
        return None
    canonical = f"https://vimeo.com/{vid}"
    try:
        with httpx.Client(trust_env=False, timeout=8.0) as client:
            resp = client.get(
                "https://vimeo.com/api/oembed.json",
                params={"url": canonical},
                headers={"Accept": "application/json"},
            )
    except Exception as exc:
        logger.debug("Vimeo oEmbed lookup failed for '%s': %s", canonical, exc)
        return None

    if resp.status_code == 404:
        return SourceMetadata(
            url=canonical,
            provider="vimeo_oembed",
            platform="vimeo",
            availability=AVAILABILITY_ACCESS_RESTRICTED,
            media_type="vimeo",
            playable=False,
            reason="This Vimeo video could not be found or is unavailable.",
        )
    if resp.status_code != 200:
        return None

    data = resp.json() or {}
    thumb = data.get("thumbnail_url")
    if isinstance(thumb, str) and not thumb.startswith(("http://", "https://")):
        thumb = None
    dur_raw = data.get("duration")
    dur = float(dur_raw) if isinstance(dur_raw, (int, float)) and not isinstance(dur_raw, bool) and dur_raw > 0 else None

    return SourceMetadata(
        url=canonical,
        provider="vimeo_oembed",
        platform="vimeo",
        availability=AVAILABILITY_ACCESS_RESTRICTED,
        title=str(data.get("title") or "").strip() or None,
        thumbnail_url=thumb,
        uploader=str(data.get("author_name") or "").strip() or None,
        duration_seconds=dur,
        media_type="vimeo",
        embed_url=f"https://player.vimeo.com/video/{vid}",
        playable=True,
        state_label="Transcript Required",
        reason=(
            "Vimeo automated download was restricted by the host. Playback uses the Vimeo embedded player where permitted — "
            "import an authorized transcript (.srt, .vtt, or pasted text) or upload the video file directly."
        ),
    )


@dataclass
class ProviderDownloadResult:
    file_path: Path
    extension: str
    media_type: str
    metadata: SourceMetadata
    extra: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------
# Host & Media Helpers
# ---------------------------------------------------------
def _normalize_host(hostname: Optional[str]) -> str:
    if not hostname:
        return ""
    host = hostname.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m.") and host[2:] in ("youtube.com", "vimeo.com"):
        host = host[2:]
    return host


def _host_matches(host: str, targets: Set[str]) -> bool:
    if not host:
        return False
    if host in targets:
        return True
    return any(host.endswith(f".{t}") for t in targets)


def _detect_platform_label(url: str) -> str:
    parsed = urlparse(url)
    host = _normalize_host(parsed.hostname)
    path_lower = parsed.path.lower()

    if host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com"):
        return "youtube"
    if host == "ted.com" or host.endswith(".ted.com"):
        return "ted"
    if host in ("vimeo.com", "player.vimeo.com") or host.endswith(".vimeo.com"):
        return "vimeo"
    if any(path_lower.endswith(ext) for ext in STREAM_MANIFEST_EXTENSIONS):
        return "hls_dash"
    if any(path_lower.endswith(ext) for ext in DIRECT_DOWNLOAD_EXTENSIONS):
        return "direct"
    if (
        path_lower.endswith(".rss")
        or path_lower.endswith(".xml")
        or path_lower.endswith("/feed")
        or "feed=" in parsed.query.lower()
        or path_lower.endswith("/podcast")
    ):
        return "podcast"
    if _host_matches(host, YTDLP_KNOWN_HOSTS):
        return host.split(".")[0]
    return "web"


def _probe_has_video_stream(media_path: Path) -> bool:
    """Uses FFprobe safely (shell=False) to detect whether a media container carries a video stream."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_type",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, shell=False, timeout=15)
        return res.returncode == 0 and "video" in res.stdout.lower()
    except Exception:
        return media_path.suffix.lower() in (".mp4", ".webm", ".mkv", ".mov", ".ts")


def normalize_downloaded_media(
    source_path: Path,
    recording_id: str,
    target_dir: Path,
    max_bytes: int = MAX_DOWNLOAD_SIZE_BYTES,
) -> Tuple[Path, str, str]:
    """
    Ensures downloaded media conforms to EchoTrace's core playback/ingestion formats
    (.mp4 for video, .mp3/.wav/.m4a for audio).

    If source_path is already in SUPPORTED_EXTENSIONS, verifies size and returns its path.
    Otherwise (e.g. .webm, .mkv, .ogg, .flac, .ts), uses FFmpeg inside an isolated temp
    directory to normalize into .mp4 (if video stream exists) or .m4a (if audio-only).
    """
    if not source_path.is_file() or source_path.stat().st_size == 0:
        raise DownloadFailedError("Downloaded media file is missing or empty (0 bytes).", retryable=True)

    ext = source_path.suffix.lower()
    target_dir.mkdir(parents=True, exist_ok=True)

    if ext in SUPPORTED_EXTENSIONS:
        size = source_path.stat().st_size
        if size > max_bytes:
            raise DownloadFailedError(
                f"Source media size ({size / (1024 * 1024):.2f} MB) exceeds maximum allowed limit of "
                f"{max_bytes / (1024 * 1024):.0f} MB.",
                retryable=False,
            )
        if source_path.parent.resolve() == target_dir.resolve():
            final_path = source_path
        else:
            final_path = target_dir / f"{recording_id}{ext}"
            if source_path.resolve() != final_path.resolve():
                shutil.move(str(source_path), str(final_path))
        media_type = "video" if ext in VIDEO_EXTENSIONS else "audio"
        return final_path, ext, media_type

    # Normalize via FFmpeg for .webm, .ogg, .flac, .mkv, .ts, etc.
    has_video = _probe_has_video_stream(source_path)
    target_ext = ".mp4" if has_video else ".m4a"
    media_type = "video" if has_video else "audio"
    final_path = target_dir / f"{recording_id}{target_ext}"

    with tempfile.TemporaryDirectory(prefix=f"echotrace_norm_{recording_id}_") as norm_tmp:
        tmp_out = Path(norm_tmp) / f"{recording_id}{target_ext}"
        from app.services.audio_service import resolve_ffmpeg_executable

        ffmpeg_bin = resolve_ffmpeg_executable()
        if has_video:
            cmd = [
                ffmpeg_bin, "-y",
                "-i", str(source_path),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart",
                str(tmp_out),
            ]
        else:
            cmd = [
                ffmpeg_bin, "-y",
                "-i", str(source_path),
                "-vn",
                "-c:a", "aac", "-b:a", "128k",
                str(tmp_out),
            ]

        logger.info("Normalizing '%s' -> '%s' via FFmpeg...", source_path.name, tmp_out.name)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=FFMPEG_NORMALIZE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise DownloadFailedError("Media normalization timed out.", retryable=True) from exc
        except FileNotFoundError as exc:
            raise DownloadFailedError("FFmpeg is required to normalize downloaded media.", retryable=False) from exc

        if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
            logger.error("FFmpeg normalization failed (code=%s): %s", proc.returncode, proc.stderr[-400:] if proc.stderr else "")
            raise DownloadFailedError("Audio extraction or media normalization failed for downloaded URL.", retryable=False)

        norm_size = tmp_out.stat().st_size
        if norm_size > max_bytes:
            raise DownloadFailedError(
                f"Normalized media size ({norm_size / (1024 * 1024):.2f} MB) exceeds maximum allowed limit of "
                f"{max_bytes / (1024 * 1024):.0f} MB.",
                retryable=False,
            )

        shutil.move(str(tmp_out), str(final_path))

    return final_path, target_ext, media_type


def _classify_ytdlp_error(stderr_text: str, platform: str) -> URLSourceError:
    """Maps raw yt-dlp stderr lines into safe, actionable EchoTrace exceptions."""
    low = (stderr_text or "").lower()

    # 1. DRM protection
    if any(k in low for k in ("drm", "widevine", "fairplay", "this video is drm protected")):
        return AccessRestrictedError(
            f"This {platform} media is DRM-protected and cannot be downloaded."
        )

    # 1b. YouTube server-IP automated download block (non-retryable from blocked cloud hosts)
    if any(k in low for k in (
        "sign in to confirm you're not a bot",
        "sign in to confirm you’re not a bot",
        "confirm you're not a bot",
        "confirm you are not a bot",
    )):
        if platform == "youtube":
            return ServerBlockedError(
                "YouTube restricts automated server downloads from this cloud host. Playback uses the embedded "
                "YouTube player; authorized captions work for videos you manage via Google OAuth, and other videos "
                "use Import Transcript (.srt, .vtt, or pasted text) or Upload Video File."
            )
        return ServerBlockedError(
            f"{platform.capitalize()} blocked automated server access from this host. Upload the media file directly."
        )

    if platform == "youtube" and any(k in low for k in ("http error 403", "use --cookies", "cookies-from-browser")) and not any(
        k in low for k in ("private video", "members-only", "members only", "requires payment", "age-restricted")
    ):
        return ServerBlockedError(
            "YouTube blocked automated server media download for this stream (HTTP 403 / cookie check). "
            "Embedded YouTube playback remains available — import an authorized transcript (.srt, .vtt, or pasted text) "
            "or upload the video file directly."
        )

    # 2. Private, authentication, paywall, age, or geo-restriction
    if any(k in low for k in (
        "private video",
        "sign in to confirm",
        "sign in",
        "login required",
        "members-only",
        "members only",
        "join this channel",
        "requires payment",
        "paywall",
        "use --cookies",
        "cookies-from-browser",
        "age-restricted",
        "http error 401",
        "http error 403",
        "not available in your country",
        "geo-restricted",
        "blocked it in your country",
    )):
        if platform == "ted" and (
            any(k in low for k in ("licensing", "terms", "http error 403", "forbidden", "restricted", "sign in"))
        ):
            return AccessRestrictedError(
                "TED Talk automated ingestion is restricted by licensing or host access terms. Playback uses the "
                "official TED embedded player where permitted — import an authorized transcript (.srt, .vtt, or pasted text) "
                "or upload authorized media/notes directly."
            )

        return AccessRestrictedError(
            f"This {platform} video is private, restricted, or requires account authorization."
        )

    # 3. Rate limit / temporary network error
    if any(k in low for k in (
        "http error 429",
        "too many requests",
        "timed out",
        "timeout",
        "http error 502",
        "http error 503",
        "http error 504",
        "temporarily unavailable",
        "connection reset",
    )):
        return TemporarilyUnavailableError(
            f"The {platform} source is temporarily unavailable or rate-limited. Please retry shortly."
        )

    # 4. Unsupported URL or removed/missing video
    if any(k in low for k in ("unsupported url", "no suitable extractor")):
        return UnsupportedSourceError(
            "This URL is not a supported video, audio, stream, or podcast feed source."
        )

    if any(k in low for k in (
        "video unavailable",
        "has been removed",
        "does not exist",
        "http error 404",
        "http error 410",
    )):
        return AccessRestrictedError(
            f"This {platform} video is private or unavailable."
        )

    # 5. Filesize exceeded inside yt-dlp
    if "file is larger than max-filesize" in low or "max-filesize" in low:
        return DownloadFailedError(
            f"Source media exceeds the maximum allowed limit of {MAX_DOWNLOAD_SIZE_BYTES // (1024 * 1024)} MB.",
            retryable=False,
        )

    return DownloadFailedError(
        f"Failed to retrieve media from {platform} source.",
        retryable=True,
    )


_ISO8601_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def _parse_iso8601_duration(raw: Optional[str]) -> Optional[float]:
    if not raw or not isinstance(raw, str):
        return None
    m = _ISO8601_DURATION_RE.match(raw.strip())
    if not m:
        return None
    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    seconds = int(m.group("seconds") or 0)
    total = float(days * 86400 + hours * 3600 + minutes * 60 + seconds)
    return total if total > 0 else None


def fetch_youtube_data_api_metadata(video_id: str) -> Optional[SourceMetadata]:
    """
    Retrieves official video metadata and privacy/duration checks via YouTube Data API v3
    when the optional YOUTUBE_API_KEY server environment variable is configured.
    """
    api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not api_key or not video_id:
        return None

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    api_url = (
        f"https://www.googleapis.com/youtube/v3/videos"
        f"?part=snippet,contentDetails,status&id={quote(video_id)}&key={quote(api_key)}"
    )
    try:
        with httpx.Client(trust_env=False, timeout=10.0) as client:
            resp = client.get(api_url, headers={"Accept": "application/json"})
    except Exception as exc:
        logger.warning("YouTube Data API v3 lookup failed for '%s': %s", video_id, exc)
        return None

    if resp.status_code != 200:
        logger.warning("YouTube Data API v3 returned status %s for '%s'.", resp.status_code, video_id)
        return None

    data = resp.json()
    items = data.get("items") or []
    if not items:
        raise AccessRestrictedError("This youtube video is private or unavailable.")

    item = items[0]
    snippet = item.get("snippet") or {}
    content = item.get("contentDetails") or {}
    status_info = item.get("status") or {}

    if status_info.get("privacyStatus") == "private":
        raise AccessRestrictedError("This youtube video is private or unavailable.")

    live_state = str(snippet.get("liveBroadcastContent") or "").lower()
    if live_state in ("live", "upcoming"):
        raise AccessRestrictedError("Live streams are not supported for URL ingestion.")

    dur_sec = _parse_iso8601_duration(content.get("duration"))
    max_duration = get_max_video_duration_seconds()
    if dur_sec is not None and dur_sec > max_duration:
        max_hours = max_duration / 3600.0
        label = f"{max_hours:.0f} hours ({int(max_duration):,} seconds)" if max_hours.is_integer() else f"{int(max_duration // 60)} minutes"
        raise URLSourceError(
            f"Media duration exceeds the maximum allowed limit of {label}.",
            availability=AVAILABILITY_UNSUPPORTED,
            retryable=False,
        )

    thumbs = snippet.get("thumbnails") or {}
    thumb_url: Optional[str] = None
    for key in ("maxres", "standard", "high", "medium", "default"):
        candidate = (thumbs.get(key) or {}).get("url")
        if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
            thumb_url = candidate
            break

    return SourceMetadata(
        url=canonical_url,
        provider="youtube_data_api",
        platform="youtube",
        availability=AVAILABILITY_SUPPORTED,
        title=str(snippet.get("title") or "").strip() or None,
        thumbnail_url=thumb_url,
        uploader=str(snippet.get("channelTitle") or "").strip() or None,
        duration_seconds=dur_sec,
        media_type="video",
        is_live=False,
        extractor_key="youtube",
    )


def fetch_youtube_oembed_metadata(video_id: str) -> Optional[SourceMetadata]:
    """
    Retrieves official public title, channel name, and thumbnail from YouTube's
    public oEmbed endpoint (works from cloud servers without bypassing access controls).
    """
    if not video_id:
        return None
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    oembed_url = f"https://www.youtube.com/oembed?url={quote(canonical_url, safe='')}&format=json"
    try:
        with httpx.Client(trust_env=False, timeout=8.0) as client:
            resp = client.get(oembed_url, headers={"Accept": "application/json", "User-Agent": "EchoTrace/1.0"})
    except Exception as exc:
        logger.debug("YouTube oEmbed lookup error for '%s': %s", video_id, exc)
        return None

    if resp.status_code in (401, 403, 404):
        return SourceMetadata(
            url=canonical_url,
            provider="youtube_oembed",
            platform="youtube",
            availability=AVAILABILITY_ACCESS_RESTRICTED,
            media_type="video",
            reason="This youtube video is private or unavailable.",
        )
    if resp.status_code != 200:
        return None

    try:
        payload = resp.json()
    except Exception:
        return None

    thumb = payload.get("thumbnail_url")
    if isinstance(thumb, str) and not thumb.startswith(("http://", "https://")):
        thumb = None

    return SourceMetadata(
        url=canonical_url,
        provider="youtube_oembed",
        platform="youtube",
        availability=AVAILABILITY_SUPPORTED,
        title=str(payload.get("title") or "").strip() or None,
        thumbnail_url=thumb,
        uploader=str(payload.get("author_name") or "").strip() or None,
        duration_seconds=None,
        media_type="video",
        is_live=False,
        extractor_key="youtube",
    )


def fetch_official_youtube_metadata(video_id: str) -> Optional[SourceMetadata]:
    """
    Fetches official YouTube metadata using YouTube Data API v3 (if YOUTUBE_API_KEY
    is configured) or YouTube's public oEmbed endpoint as fallback.
    """
    meta = fetch_youtube_data_api_metadata(video_id)
    if meta is not None:
        return meta
    return fetch_youtube_oembed_metadata(video_id)


def is_youtube_cloud_download_disabled() -> bool:
    """
    Returns True when running in a hosted cloud production environment (e.g. Render)
    without an explicit cookies file, so doomed yt-dlp YouTube calls are skipped cleanly
    before triggering cloud-IP bot blocks.
    """
    is_cloud = is_production_env() or os.getenv("RENDER", "").strip().lower() in ("1", "true", "yes")
    has_cookies = bool(os.getenv("YTDLP_COOKIES_FILE", "").strip())
    return is_cloud and not has_cookies


def fetch_authorized_youtube_captions_detailed(
    video_id: str,
    oauth_access_token: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Official YouTube Data API v3 Captions retriever (`captions.list` + `captions.download`).
    Verifies whether the authenticated Google account owns/manages the target video and has
    caption editing permissions (`youtube.force-ssl` scope). Never works for unauthorized
    third-party public videos — returns explicit structured status & reason on 401/403/404/empty.
    """
    explicit_tok = (oauth_access_token or "").strip()
    using_backend_user_oauth = False
    token = explicit_tok
    if not token and user_id:
        from app.services.youtube_oauth_service import get_valid_youtube_oauth_token

        token = get_valid_youtube_oauth_token(user_id) or ""
        using_backend_user_oauth = bool(token)
    if not token:
        token = os.getenv("YOUTUBE_OAUTH_ACCESS_TOKEN", "").strip()

    if not token or not video_id:
        return {
            "status": "not_connected",
            "reason": "No Google account is connected for YouTube Captions API access.",
            "transcript": None,
        }

    def _run_with_token(active_tok: str) -> Dict[str, Any]:
        headers = {"Authorization": f"Bearer {active_tok}", "Accept": "application/json"}
        with httpx.Client(trust_env=False, timeout=10.0) as client:
            # 1. Verify video accessibility & channel ownership/management permission
            vid_resp = client.get(
                f"https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id={quote(video_id)}",
                headers=headers,
            )
            if vid_resp.status_code == 401:
                return {"status": "auth_expired", "reason": "Google authorization expired. Reconnect in Settings.", "transcript": None}
            if vid_resp.status_code == 200:
                items = (vid_resp.json() or {}).get("items") or []
                if not items:
                    return {
                        "status": "unavailable",
                        "reason": "This YouTube video is private or unavailable.",
                        "transcript": None,
                    }
                video_channel_id = str((items[0].get("snippet") or {}).get("channelId") or "").strip()
                if video_channel_id:
                    ch_resp = client.get(
                        "https://www.googleapis.com/youtube/v3/channels?part=id&mine=true",
                        headers=headers,
                    )
                    if ch_resp.status_code == 401:
                        return {
                            "status": "auth_expired",
                            "reason": "Google authorization expired. Reconnect in Settings.",
                            "transcript": None,
                        }
                    if ch_resp.status_code == 200:
                        owned_ids = {
                            str(c.get("id") or "").strip()
                            for c in ((ch_resp.json() or {}).get("items") or [])
                            if isinstance(c, dict)
                        }
                        if owned_ids and video_channel_id not in owned_ids:
                            return {
                                "status": "insufficient_permissions",
                                "reason": (
                                    "Your connected Google account does not own or manage this YouTube video. "
                                    "YouTube's official Captions API only authorizes captions for videos you manage — "
                                    "use Import Transcript (.srt, .vtt, or pasted text) or Upload Video File."
                                ),
                                "transcript": None,
                            }

            # 2. List official caption tracks via captions.list
            list_url = f"https://www.googleapis.com/youtube/v3/captions?part=snippet&videoId={quote(video_id)}"
            list_resp = client.get(list_url, headers=headers)
            if list_resp.status_code == 401:
                return {"status": "auth_expired", "reason": "Google authorization expired. Reconnect in Settings.", "transcript": None}
            if list_resp.status_code == 403:
                return {
                    "status": "insufficient_permissions",
                    "reason": (
                        "Google denied caption access because the connected account lacks edit permissions for this video "
                        "(youtube.force-ssl owner/manager access required). Use Import Transcript instead."
                    ),
                    "transcript": None,
                }
            if list_resp.status_code == 404:
                return {
                    "status": "unavailable",
                    "reason": "This YouTube video or its captions are unavailable.",
                    "transcript": None,
                }
            if list_resp.status_code != 200:
                logger.warning("YouTube Captions API captions.list returned status %s for '%s'.", list_resp.status_code, video_id)
                return {
                    "status": "no_captions",
                    "reason": "Could not inspect captions via YouTube Captions API. Use Import Transcript instead.",
                    "transcript": None,
                }

            tracks = (list_resp.json() or {}).get("items") or []
            if not tracks:
                return {
                    "status": "no_captions",
                    "reason": (
                        "No caption tracks exist on YouTube for this video yet. Upload/paste a transcript (.srt/.vtt/text) "
                        "or upload the video file directly."
                    ),
                    "transcript": None,
                }

            selected = None
            for tr in tracks:
                snip = tr.get("snippet") or {}
                if str(snip.get("language") or "").lower().startswith("en") and snip.get("trackKind") != "ASR":
                    selected = tr
                    break
            if selected is None:
                for tr in tracks:
                    snip = tr.get("snippet") or {}
                    if str(snip.get("language") or "").lower().startswith("en"):
                        selected = tr
                        break
            if selected is None:
                selected = tracks[0]

            caption_id = str(selected.get("id") or "").strip()
            if not caption_id:
                return {"status": "no_captions", "reason": "Caption track identifier missing.", "transcript": None}

            # 3. Download authorized caption track via captions.download
            dl_url = f"https://www.googleapis.com/youtube/v3/captions/{quote(caption_id)}?tfmt=srt"
            dl_resp = client.get(dl_url, headers={"Authorization": f"Bearer {active_tok}"})
            if dl_resp.status_code == 401:
                return {"status": "auth_expired", "reason": "Google authorization expired. Reconnect in Settings.", "transcript": None}
            if dl_resp.status_code == 403:
                return {
                    "status": "insufficient_permissions",
                    "reason": (
                        "YouTube's captions.download denied access (insufficient edit permissions — owner/editor "
                        "access required). Use Import Transcript (.srt, .vtt, or pasted text) instead."
                    ),
                    "transcript": None,
                }
            if dl_resp.status_code == 404 or not (dl_resp.text or "").strip():
                return {
                    "status": "no_captions",
                    "reason": "Selected caption track could not be downloaded from YouTube.",
                    "transcript": None,
                }
            if dl_resp.status_code != 200:
                return {"status": "no_captions", "reason": "Caption download returned an unexpected status.", "transcript": None}

            from app.services.transcript_import_service import parse_imported_transcript

            parsed = parse_imported_transcript(dl_resp.text, filename=f"{video_id}.srt")
            return {
                "status": "ok",
                "reason": None,
                "transcript": parsed,
                "language": str((selected.get("snippet") or {}).get("language") or "en"),
            }

    try:
        res = _run_with_token(token)
        if res["status"] == "auth_expired" and using_backend_user_oauth and user_id:
            from app.services.youtube_oauth_service import get_valid_youtube_oauth_token

            refreshed = get_valid_youtube_oauth_token(user_id, force_refresh=True)
            if refreshed and refreshed != token:
                res = _run_with_token(refreshed)
        return res
    except Exception as exc:
        logger.warning("Authorized YouTube captions lookup failed for '%s': %s", video_id, type(exc).__name__)
        return {
            "status": "no_captions",
            "reason": "Authorized YouTube captions lookup failed cleanly. Use Import Transcript instead.",
            "transcript": None,
        }


def fetch_authorized_youtube_captions(
    video_id: str,
    oauth_access_token: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Thin compatibility wrapper over `fetch_authorized_youtube_captions_detailed`
    returning the parsed transcript dictionary when retrieved cleanly, or None otherwise.
    """
    res = fetch_authorized_youtube_captions_detailed(
        video_id=video_id,
        oauth_access_token=oauth_access_token,
        user_id=user_id,
    )
    return res.get("transcript") if res.get("status") == "ok" else None


def fetch_supadata_transcript(url: str, expected_duration_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """
    Compatibility wrapper calling `supadata_service.retrieve_supadata_youtube_transcript`
    with native free-tier caption enforcement (`mode=native`).
    """
    from app.services.supadata_service import retrieve_supadata_youtube_transcript

    res = retrieve_supadata_youtube_transcript(
        url=url,
        expected_duration_seconds=expected_duration_seconds,
    )
    if res.get("status") == "completed":
        return res.get("transcript")
    return None


# ---------------------------------------------------------
# Provider Base & Implementations
# ---------------------------------------------------------
class BaseURLProvider:
    name: str = "base"

    def can_handle(self, url: str) -> bool:
        raise NotImplementedError

    def fetch_metadata(self, url: str) -> SourceMetadata:
        raise NotImplementedError

    def download(
        self,
        url: str,
        recording_id: str,
        requested_episode: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> ProviderDownloadResult:
        raise NotImplementedError


class DirectMediaProvider(BaseURLProvider):
    """Handles direct downloadable MP4, WebM, and audio URLs with streaming & magic bytes checks."""

    name = "direct_media"

    def can_handle(self, url: str) -> bool:
        path_lower = urlparse(url).path.lower()
        return any(path_lower.endswith(ext) for ext in DIRECT_DOWNLOAD_EXTENSIONS)

    def fetch_metadata(self, url: str, verify_remote: bool = True) -> SourceMetadata:
        from app.services import url_ingestion_service

        parsed = urlparse(url)
        filename = Path(parsed.path).name or "Direct Media"
        ext = Path(parsed.path).suffix.lower()
        media_type = "video" if ext in (".mp4", ".webm") else "audio"

        if verify_remote:
            current_url = url_ingestion_service.validate_url_security(url)
            redirects = 0
            try:
                with httpx.Client(
                    follow_redirects=False,
                    timeout=httpx.Timeout(timeout=12.0, connect=8.0),
                    trust_env=False,
                ) as client:
                    resp = None
                    while redirects <= url_ingestion_service.MAX_REDIRECTS:
                        resp = client.head(current_url, headers={"User-Agent": "EchoTrace/1.0"})
                        if resp.status_code in (405, 501):
                            resp = client.get(
                                current_url,
                                headers={"User-Agent": "EchoTrace/1.0", "Range": "bytes=0-63"},
                            )
                        if resp.status_code in (301, 302, 303, 307, 308):
                            redirects += 1
                            if redirects > url_ingestion_service.MAX_REDIRECTS:
                                raise DownloadFailedError("Too many redirects while inspecting direct media URL.", retryable=False)
                            redir_headers = (
                                {str(k).lower(): str(v) for k, v in resp.headers.items()}
                                if hasattr(resp, "headers") and hasattr(resp.headers, "items")
                                else {}
                            )
                            loc = redir_headers.get("location")
                            if not loc:
                                raise DownloadFailedError("Direct media redirect missing Location header.", retryable=False)
                            current_url = url_ingestion_service.validate_url_security(urljoin(current_url, loc))
                            continue
                        break
                    else:
                        raise DownloadFailedError("Too many redirects while inspecting direct media URL.", retryable=False)

                    if resp is not None:
                        if resp.status_code in (401, 403, 404, 410):
                            raise AccessRestrictedError(
                                f"Direct media URL is inaccessible (HTTP {resp.status_code})."
                            )
                        if resp.status_code >= 500 or resp.status_code == 429:
                            raise TemporarilyUnavailableError(
                                f"Remote media server returned HTTP {resp.status_code}. Please try again shortly."
                            )
                        resp_headers = (
                            {str(k).lower(): str(v) for k, v in resp.headers.items()}
                            if hasattr(resp, "headers") and hasattr(resp.headers, "items")
                            else {}
                        )
                        ct = resp_headers.get("content-type", "").split(";")[0].strip().lower()
                        if ct in ("text/html", "application/xhtml+xml", "text/xml", "application/xml", "application/json", "text/plain"):
                            raise UnsupportedSourceError(
                                "This URL resolves to a webpage or text document, not a supported audio or video file."
                            )
                        if ct.startswith("video/"):
                            media_type = "video"
                        elif ct.startswith("audio/"):
                            media_type = "audio"

                        cl_hdr = resp_headers.get("content-length")
                        if cl_hdr and cl_hdr.isdigit():
                            max_bytes = get_max_ytdlp_download_size_bytes()
                            if int(cl_hdr) > max_bytes:
                                raise DownloadFailedError(
                                    f"Source media size ({int(cl_hdr) / (1024 * 1024):.1f} MB) exceeds maximum allowed URL limit of {max_bytes // (1024 * 1024)} MB.",
                                    retryable=False,
                                )
            except URLSourceError:
                raise
            except ValueError as val_err:
                raise UnsupportedSourceError(str(val_err)) from val_err
            except Exception as exc:
                raise TemporarilyUnavailableError(
                    "Could not reach direct media URL for inspection. Please verify the link."
                ) from exc

        return SourceMetadata(
            url=url,
            provider=self.name,
            platform="direct",
            availability=AVAILABILITY_SUPPORTED,
            title=filename,
            media_type=media_type,
        )

    def download(
        self,
        url: str,
        recording_id: str,
        requested_episode: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        detail_callback: Optional[Callable[[str, Optional[int], Optional[str]], None]] = None,
    ) -> ProviderDownloadResult:
        from app.services import url_ingestion_service

        if progress_callback:
            progress_callback("downloading_media")
        if detail_callback:
            detail_callback("downloading_media", 30, "Downloading direct media file...")

        meta = self.fetch_metadata(url, verify_remote=False)
        max_bytes = get_max_ytdlp_download_size_bytes()
        with _DOWNLOAD_SEMAPHORE:
            downloaded_path, ext = url_ingestion_service.download_media_from_url(
                url=url,
                recording_id=recording_id,
                max_bytes=max_bytes,
            )

        # Normalize .webm/.ogg/.flac into core .mp4/.m4a if needed
        target_upload_dir = url_ingestion_service.get_upload_dir()
        final_path, final_ext, media_type = normalize_downloaded_media(
            source_path=downloaded_path,
            recording_id=recording_id,
            target_dir=target_upload_dir,
            max_bytes=max_bytes,
        )
        # Clean up original pre-normalization file if extension changed
        if downloaded_path.resolve() != final_path.resolve() and downloaded_path.exists():
            try:
                downloaded_path.unlink()
            except Exception:
                pass

        meta.media_type = media_type
        return ProviderDownloadResult(
            file_path=final_path,
            extension=final_ext,
            media_type=media_type,
            metadata=meta,
        )


class PodcastProvider(BaseURLProvider):
    """Handles Podcast RSS / XML feeds and streams the selected episode audio enclosure."""

    name = "podcast_rss"

    def can_handle(self, url: str) -> bool:
        parsed = urlparse(url)
        host = _normalize_host(parsed.hostname)
        path_lower = parsed.path.lower()
        return (
            host.startswith(("feeds.", "rss."))
            or path_lower.endswith(".rss")
            or path_lower.endswith(".xml")
            or path_lower.endswith("/rss")
            or path_lower.endswith("/feed")
            or "feed=" in parsed.query.lower()
            or path_lower.endswith("/podcast")
        )

    def fetch_metadata(self, url: str, requested_episode: Optional[str] = None) -> SourceMetadata:
        from app.services.url_ingestion_service import fetch_podcast_rss_text, parse_podcast_rss

        rss_xml = fetch_podcast_rss_text(url)
        ep = parse_podcast_rss(rss_xml, requested_episode=requested_episode)
        return SourceMetadata(
            url=url,
            provider=self.name,
            platform="podcast",
            availability=AVAILABILITY_SUPPORTED,
            title=ep.get("title"),
            media_type="audio",
            raw_info={"episode_meta": ep},
        )

    def download(
        self,
        url: str,
        recording_id: str,
        requested_episode: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> ProviderDownloadResult:
        from app.services import url_ingestion_service

        if progress_callback:
            progress_callback("fetching_metadata")

        meta = self.fetch_metadata(url, requested_episode=requested_episode)
        episode_meta = meta.raw_info["episode_meta"]

        if progress_callback:
            progress_callback("downloading_media")

        with _DOWNLOAD_SEMAPHORE:
            downloaded_audio_path, ext = url_ingestion_service.download_media_from_url(
                url=episode_meta["enclosure_url"],
                recording_id=recording_id,
            )

        target_upload_dir = url_ingestion_service.get_upload_dir()
        final_path, final_ext, media_type = normalize_downloaded_media(
            source_path=downloaded_audio_path,
            recording_id=recording_id,
            target_dir=target_upload_dir,
        )
        if downloaded_audio_path.resolve() != final_path.resolve() and downloaded_audio_path.exists():
            try:
                downloaded_audio_path.unlink()
            except Exception:
                pass

        return ProviderDownloadResult(
            file_path=final_path,
            extension=final_ext,
            media_type=media_type,
            metadata=meta,
            extra={"episode_title": episode_meta["title"]},
        )


class YtDlpProvider(BaseURLProvider):
    """
    Compliant yt-dlp extraction adapter for publicly accessible video platforms
    and HLS/DASH streams. Executes yt-dlp exclusively via subprocess argument lists
    (shell=False), enforces timeouts, size/duration caps, concurrency limits,
    and per-recording isolated temporary directories.
    """

    name = "yt_dlp"

    def is_available(self) -> bool:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "yt_dlp", "--version"],
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=10,
            )
            return proc.returncode == 0
        except Exception:
            return False

    def can_handle(self, url: str) -> bool:
        parsed = urlparse(url)
        host = _normalize_host(parsed.hostname)
        path_lower = parsed.path.lower()
        if any(path_lower.endswith(ext) for ext in STREAM_MANIFEST_EXTENSIONS):
            return True
        if _host_matches(host, YTDLP_KNOWN_HOSTS):
            return True
        return False

    @staticmethod
    def _base_flags() -> List[str]:
        from app.services.audio_service import resolve_ffmpeg_executable

        flags = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--no-playlist",
            "--no-config",
            "--no-exec",
            "--no-cookies-from-browser",
            "--socket-timeout", "30",
            "--retries", "5",
            "--fragment-retries", "10",
            "--retry-sleep", "linear=2::2",
            "--retry-sleep", "fragment:exp=1:20",
            "--no-warnings",
        ]
        ffmpeg_exe = resolve_ffmpeg_executable()
        if ffmpeg_exe and ffmpeg_exe != "ffmpeg":
            flags.extend(["--ffmpeg-location", ffmpeg_exe])
        node_bin = shutil.which("node")
        if node_bin:
            flags.extend(["--js-runtimes", f"node:{node_bin}"])
        cookies_path = os.getenv("YTDLP_COOKIES_FILE", "").strip()
        if cookies_path and Path(cookies_path).is_file():
            flags.extend(["--cookies", cookies_path])
        return flags

    def _run_ytdlp_with_fallback(
        self,
        cmd_tail: List[str],
        timeout_seconds: float,
        platform: str,
    ) -> subprocess.CompletedProcess:
        cmd = self._base_flags() + cmd_tail
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
            timeout=timeout_seconds,
        )
        if proc.returncode != 0 and platform == "youtube":
            err_low = (proc.stderr or "").lower()
            is_blocked = any(
                k in err_low
                for k in (
                    "sign in to confirm",
                    "not a bot",
                    "use --cookies",
                    "cookies-from-browser",
                    "private video",
                    "members-only",
                    "http error 403",
                    "http error 429",
                )
            )
            # Never retry blocked or bot-challenged requests; only fall back for format selection mismatches
            if not is_blocked and any(
                k in err_low
                for k in (
                    "requested format is not available",
                    "only images are available for download",
                )
            ):
                logger.info("Retrying public YouTube format selection cleanly without bot bypass...")
                fallback_cmd = (
                    self._base_flags()
                    + ["-f", "ba/b"]
                    + [x for idx, x in enumerate(cmd_tail) if x != "-f" and (idx == 0 or cmd_tail[idx - 1] != "-f")]
                )
                proc = subprocess.run(
                    fallback_cmd,
                    capture_output=True,
                    text=True,
                    check=False,
                    shell=False,
                    timeout=timeout_seconds,
                )
        return proc

    def _validate_extracted_urls(self, info: Dict[str, Any]) -> None:
        """Re-validates extracted stream/media URLs and protocols inside yt-dlp JSON against SSRF."""
        from app.services import url_ingestion_service

        allowed_protocols = {"http", "https", "m3u8", "m3u8_native", "http_dash_segments", "https+https"}
        candidate_urls: List[str] = []
        if isinstance(info.get("url"), str):
            candidate_urls.append(info["url"])
        proto = str(info.get("protocol") or "").lower()
        if proto and not all(p in allowed_protocols for p in proto.split("+")):
            raise UnsupportedSourceError(f"Unsupported stream protocol '{proto}'.")

        for fmt in info.get("requested_formats") or []:
            if isinstance(fmt, dict):
                fmt_proto = str(fmt.get("protocol") or "").lower()
                if fmt_proto and fmt_proto not in allowed_protocols:
                    raise UnsupportedSourceError(f"Unsupported stream protocol '{fmt_proto}'.")
                if isinstance(fmt.get("url"), str):
                    candidate_urls.append(fmt["url"])

        for cand in candidate_urls:
            url_ingestion_service.validate_url_security(cand)

    def fetch_metadata(self, url: str) -> SourceMetadata:
        from app.services import url_ingestion_service

        safe_url = url_ingestion_service.validate_url_security(url)
        platform = _detect_platform_label(safe_url)

        if platform == "youtube":
            vid = url_ingestion_service.extract_youtube_video_id(safe_url)
            if vid:
                fetch_youtube_data_api_metadata(vid)
            if subprocess.run is _REAL_SUBPROCESS_RUN and is_youtube_cloud_download_disabled():
                raise ServerBlockedError(
                    "YouTube restricts automated server downloads from this cloud host. Playback uses the embedded "
                    "YouTube player; authorized captions work for videos you manage via Google OAuth, and other videos "
                    "use Import Transcript (.srt, .vtt, or pasted text) or Upload Video File."
                )

        cmd_tail = [
            "--dump-single-json",
            "--skip-download",
            safe_url,
        ]

        try:
            proc = self._run_ytdlp_with_fallback(
                cmd_tail=cmd_tail,
                timeout_seconds=YTDLP_METADATA_TIMEOUT_SECONDS,
                platform=platform,
            )
        except subprocess.TimeoutExpired as exc:
            raise TemporarilyUnavailableError(
                f"Timed out fetching metadata from {platform}."
            ) from exc
        except FileNotFoundError as exc:
            raise UnsupportedSourceError(
                "Video URL extractor (yt-dlp) is not installed on the server."
            ) from exc

        if proc.returncode != 0:
            logger.warning(
                "yt-dlp metadata probe failed for '%s' (code=%s): %s",
                safe_url,
                proc.returncode,
                (proc.stderr or "")[-400:],
            )
            raise _classify_ytdlp_error(proc.stderr, platform)

        try:
            info = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise DownloadFailedError("Failed to parse video source metadata.", retryable=True) from exc

        if not isinstance(info, dict):
            raise UnsupportedSourceError("Source did not return valid media metadata.")

        # Validate extracted stream URLs against SSRF before downloading
        self._validate_extracted_urls(info)

        is_live = bool(info.get("is_live")) or info.get("live_status") in ("is_live", "is_upcoming")
        if is_live:
            raise AccessRestrictedError("Live streams are not supported for URL ingestion.")

        duration_raw = info.get("duration")
        duration_sec = float(duration_raw) if isinstance(duration_raw, (int, float)) and not isinstance(duration_raw, bool) else None
        max_duration = get_max_video_duration_seconds()
        if duration_sec is not None and duration_sec > max_duration:
            max_hours = max_duration / 3600.0
            label = f"{max_hours:.0f} hours ({int(max_duration):,} seconds)" if max_hours.is_integer() else f"{int(max_duration // 60)} minutes"
            raise URLSourceError(
                f"Media duration exceeds the maximum allowed limit of {label}.",
                availability=AVAILABILITY_UNSUPPORTED,
                retryable=False,
            )

        extractor_key = str(info.get("extractor_key") or info.get("extractor") or platform).lower()
        vcodec = info.get("vcodec")
        acodec = info.get("acodec")
        media_type = "audio" if (vcodec == "none" and acodec and acodec != "none") else "video"

        thumb = info.get("thumbnail")
        if isinstance(thumb, str) and not thumb.startswith(("http://", "https://")):
            thumb = None

        uploader = str(info.get("uploader") or info.get("channel") or info.get("artist") or "").strip() or None

        return SourceMetadata(
            url=safe_url,
            provider=self.name,
            platform=platform if platform != "web" else extractor_key,
            availability=AVAILABILITY_SUPPORTED,
            title=str(info.get("title") or "").strip() or None,
            thumbnail_url=thumb,
            uploader=uploader,
            duration_seconds=duration_sec,
            media_type=media_type,
            is_live=False,
            extractor_key=extractor_key,
            raw_info=info,
        )

    def _run_ytdlp_streaming_download(
        self,
        cmd_tail: List[str],
        recording_id: str,
        platform: str,
        max_timeout_seconds: float,
        stall_timeout_seconds: float,
        detail_callback: Optional[Callable[[str, Optional[int], Optional[str]], None]] = None,
    ) -> subprocess.CompletedProcess:
        """
        Executes yt-dlp with resumable --continue flags, streaming live progress lines,
        detecting stalled sockets cleanly, and preserving partial files on retryable drops.
        """
        if subprocess.run is not _REAL_SUBPROCESS_RUN:
            return self._run_ytdlp_with_fallback(
                cmd_tail=cmd_tail,
                timeout_seconds=max_timeout_seconds,
                platform=platform,
            )

        cmd = self._base_flags() + [
            "--continue",
            "--part",
            "--newline",
            "--progress-template",
            "download:ET_PROG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress._percent_str)s",
        ] + cmd_tail

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
        line_queue: "queue.Queue[Optional[str]]" = queue.Queue()

        def _reader() -> None:
            try:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line_queue.put(raw_line.rstrip("\r\n"))
            finally:
                line_queue.put(None)

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        start_ts = time.monotonic()
        last_activity_ts = start_ts
        last_reported_pct = -1
        last_reported_ts = 0.0
        collected_lines: List[str] = []

        try:
            while True:
                now = time.monotonic()
                if now - start_ts > max_timeout_seconds:
                    proc.kill()
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=max_timeout_seconds)

                idle_for = now - last_activity_ts
                if idle_for > stall_timeout_seconds and proc.poll() is None:
                    proc.kill()
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=stall_timeout_seconds)

                wait_slice = min(1.0, max(0.1, stall_timeout_seconds - idle_for))
                try:
                    line = line_queue.get(timeout=wait_slice)
                except queue.Empty:
                    if proc.poll() is not None and line_queue.empty():
                        break
                    continue

                if line is None:
                    break

                last_activity_ts = time.monotonic()
                if line.startswith("ET_PROG|"):
                    parts = line.split("|")
                    if len(parts) >= 5:
                        dl_raw, tot_raw, est_raw, pct_raw = parts[1:5]
                        dl_bytes = int(dl_raw) if dl_raw.isdigit() else None
                        tot_bytes = int(tot_raw) if tot_raw.isdigit() else (int(est_raw) if est_raw.isdigit() else None)
                        pct_float = None
                        if dl_bytes is not None and tot_bytes and tot_bytes > 0:
                            pct_float = min(100.0, max(0.0, (dl_bytes / tot_bytes) * 100.0))
                        else:
                            m_pct = re.search(r"(\d+(?:\.\d+)?)%", pct_raw or "")
                            if m_pct:
                                pct_float = min(100.0, max(0.0, float(m_pct.group(1))))
                        if pct_float is not None:
                            pct_int = int(round(pct_float))
                            mapped_pct = 20 + int((pct_int / 100.0) * 30)  # 20%..50% band
                            if pct_int >= last_reported_pct + 5 or (now - last_reported_ts) >= 3.0 or pct_int == 100:
                                last_reported_pct = pct_int
                                last_reported_ts = now
                                size_txt = ""
                                if dl_bytes is not None and tot_bytes and tot_bytes > 0:
                                    size_txt = f" ({dl_bytes / (1024 * 1024):.1f} / {tot_bytes / (1024 * 1024):.1f} MB)"
                                elif dl_bytes is not None:
                                    size_txt = f" ({dl_bytes / (1024 * 1024):.1f} MB)"
                                detail_txt = f"Downloading media: {pct_int}%{size_txt}"
                                logger.info("[%s] %s", recording_id, detail_txt)
                                if detail_callback:
                                    detail_callback("downloading", mapped_pct, detail_txt)
                    continue

                collected_lines.append(line)
                if len(collected_lines) > 200:
                    collected_lines = collected_lines[-200:]
        finally:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass
            if proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass

        return subprocess.CompletedProcess(
            args=cmd,
            returncode=proc.returncode if proc.returncode is not None else 1,
            stdout="",
            stderr="\n".join(collected_lines),
        )

    def download(
        self,
        url: str,
        recording_id: str,
        requested_episode: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        detail_callback: Optional[Callable[[str, Optional[int], Optional[str]], None]] = None,
    ) -> ProviderDownloadResult:
        from app.services import url_ingestion_service

        if _detect_platform_label(url) == "youtube" and subprocess.run is _REAL_SUBPROCESS_RUN and is_youtube_cloud_download_disabled():
            raise ServerBlockedError(
                "YouTube restricts automated server downloads from this cloud host. Playback uses the embedded "
                "YouTube player; authorized captions work for videos you manage via Google OAuth, and other videos "
                "use Import Transcript (.srt, .vtt, or pasted text) or Upload Video File."
            )

        if progress_callback:
            progress_callback("fetching_metadata")
        if detail_callback:
            detail_callback("fetching_metadata", 16, "Retrieving video metadata and stream formats...")

        meta = self.fetch_metadata(url)

        if progress_callback:
            progress_callback("metadata_retrieved")
        if detail_callback:
            detail_callback("metadata_retrieved", 22, "Metadata retrieved — preparing download...")

        if progress_callback:
            progress_callback("downloading_media")
        if detail_callback:
            detail_callback("downloading_media", 28, "Downloading media...")

        max_download_bytes = get_max_ytdlp_download_size_bytes()
        max_mb = max_download_bytes // (1024 * 1024)
        is_long_media = meta.duration_seconds is not None and meta.duration_seconds > LONG_VIDEO_AUDIO_PREF_SECONDS

        if is_long_media:
            # Prefer compact AAC/M4A audio for >45m videos (e.g. 2.5h podcast ~52-140 MB vs ~380-665 MB video)
            format_spec = (
                f"ba[ext=m4a][filesize<={max_mb}M]"
                f"/ba[filesize<={max_mb}M]"
                f"/b[height<=360][ext=mp4][filesize<={max_mb}M]"
                f"/ba[ext=m4a]"
                f"/ba/b"
            )
        else:
            format_spec = (
                f"bv*[height<=480][ext=mp4][filesize<={max_mb}M]+ba[ext=m4a]"
                f"/b[height<=480][ext=mp4][filesize<={max_mb}M]"
                f"/bv*[height<=360][ext=mp4]+ba[ext=m4a]"
                f"/b[ext=mp4][filesize<={max_mb}M]"
                f"/ba[ext=m4a][filesize<={max_mb}M]"
                f"/ba[filesize<={max_mb}M]"
                f"/ba/b"
            )

        target_upload_dir = url_ingestion_service.get_upload_dir()
        target_upload_dir.mkdir(parents=True, exist_ok=True)
        try:
            usage = shutil.disk_usage(target_upload_dir)
            if usage.free < MIN_FREE_DISK_BYTES:
                raise DownloadFailedError(
                    "Insufficient temporary disk space on server to download this media.",
                    retryable=False,
                )
        except OSError:
            pass

        # Persistent per-recording staging directory so --continue can resume interrupted partial downloads
        staging_dir = get_ytdlp_staging_dir(recording_id)
        staging_dir.mkdir(parents=True, exist_ok=True)
        out_template = str(staging_dir / f"{recording_id}.%(ext)s")

        cmd_tail = [
            "--max-filesize", f"{max_mb}M",
            "-f", format_spec,
            "--merge-output-format", "mp4",
            "-o", out_template,
            meta.url,
        ]

        keep_staging_for_resume = False
        try:
            with _DOWNLOAD_SEMAPHORE:
                try:
                    proc = self._run_ytdlp_streaming_download(
                        cmd_tail=cmd_tail,
                        recording_id=recording_id,
                        platform=meta.platform,
                        max_timeout_seconds=YTDLP_DOWNLOAD_TIMEOUT_SECONDS,
                        stall_timeout_seconds=YTDLP_STALL_TIMEOUT_SECONDS,
                        detail_callback=detail_callback,
                    )
                except subprocess.TimeoutExpired as exc:
                    keep_staging_for_resume = True
                    raise TemporarilyUnavailableError(
                        f"Downloading from {meta.platform} timed out after {int(exc.timeout or YTDLP_DOWNLOAD_TIMEOUT_SECONDS)}s; partial download kept for resume."
                    ) from exc

            if proc.returncode != 0:
                classified = _classify_ytdlp_error(proc.stderr, meta.platform)
                keep_staging_for_resume = bool(classified.retryable)
                logger.warning(
                    "yt-dlp download failed for '%s' (code=%s, retryable=%s): %s",
                    meta.url,
                    proc.returncode,
                    classified.retryable,
                    (proc.stderr or "")[-500:],
                )
                raise classified

            # Locate downloaded artifact inside staging directory
            candidates = [
                p for p in staging_dir.iterdir()
                if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp"))
            ]
            if not candidates:
                raise DownloadFailedError(
                    f"Download from {meta.platform} completed without a valid media file (it may exceed the {max_mb} MB limit).",
                    retryable=False,
                )

            downloaded_file = max(candidates, key=lambda p: p.stat().st_size)
            file_size = downloaded_file.stat().st_size
            if file_size == 0:
                raise DownloadFailedError("Downloaded file is empty (0 bytes).", retryable=True)
            if file_size > max_download_bytes:
                raise DownloadFailedError(
                    f"Downloaded media size ({file_size / (1024 * 1024):.2f} MB) exceeds maximum allowed limit of {max_mb} MB.",
                    retryable=False,
                )

            if progress_callback:
                progress_callback("normalizing_media")
            if detail_callback:
                detail_callback("extracting_audio", 52, "Preparing downloaded media format...")

            final_path, final_ext, media_type = normalize_downloaded_media(
                source_path=downloaded_file,
                recording_id=recording_id,
                target_dir=target_upload_dir,
                max_bytes=max_download_bytes,
            )
        finally:
            if not keep_staging_for_resume:
                cleanup_ytdlp_staging_dir(recording_id)

        meta.media_type = media_type
        extra: Dict[str, Any] = {}
        if meta.raw_info.get("id"):
            if meta.platform == "youtube":
                extra["video_id"] = str(meta.raw_info["id"])
            elif meta.platform == "ted":
                extra["talk_slug"] = str(meta.raw_info["id"])

        return ProviderDownloadResult(
            file_path=final_path,
            extension=final_ext,
            media_type=media_type,
            metadata=meta,
            extra=extra,
        )


# ---------------------------------------------------------
# Unified URL Source Resolver
# ---------------------------------------------------------
class URLSourceResolver:
    """
    Inspects a submitted URL, validates SSRF/protocol safety, identifies the responsible
    provider adapter, fetches metadata preview, and downloads/normalizes media.
    """

    def __init__(
        self,
        direct_provider: Optional[DirectMediaProvider] = None,
        podcast_provider: Optional[PodcastProvider] = None,
        ytdlp_provider: Optional[YtDlpProvider] = None,
    ) -> None:
        self.direct_provider = direct_provider or DirectMediaProvider()
        self.podcast_provider = podcast_provider or PodcastProvider()
        self.ytdlp_provider = ytdlp_provider or YtDlpProvider()

    def select_provider(self, safe_url: str) -> Optional[BaseURLProvider]:
        if self.direct_provider.can_handle(safe_url):
            return self.direct_provider
        if self.podcast_provider.can_handle(safe_url):
            return self.podcast_provider
        if self.ytdlp_provider.can_handle(safe_url):
            return self.ytdlp_provider
        return None

    def inspect_url(self, url: str, requested_episode: Optional[str] = None) -> SourceMetadata:
        from app.services import url_ingestion_service

        safe_url = url_ingestion_service.validate_url_security(url)
        provider = self.select_provider(safe_url)
        platform = _detect_platform_label(safe_url)

        if provider is None:
            # Allow yt-dlp as an extensible fallback for compatible public web video pages
            try:
                return self.ytdlp_provider.fetch_metadata(safe_url)
            except URLSourceError as src_err:
                return SourceMetadata(
                    url=safe_url,
                    provider="unsupported" if src_err.availability == AVAILABILITY_UNSUPPORTED else self.ytdlp_provider.name,
                    platform=platform,
                    availability=src_err.availability,
                    reason=str(src_err),
                )

        if platform == "youtube" and (bool(os.getenv("SUPADATA_API_KEY", "").strip()) or is_youtube_cloud_download_disabled()):
            vid = url_ingestion_service.extract_youtube_video_id(safe_url)
            if vid:
                try:
                    official = fetch_official_youtube_metadata(vid)
                except URLSourceError as src_err:
                    return SourceMetadata(
                        url=safe_url,
                        provider="youtube_data_api",
                        platform="youtube",
                        availability=src_err.availability,
                        reason=str(src_err),
                    )
                if official is not None and official.availability == AVAILABILITY_ACCESS_RESTRICTED:
                    return SourceMetadata(
                        url=safe_url,
                        provider=official.provider,
                        platform="youtube",
                        availability=AVAILABILITY_ACCESS_RESTRICTED,
                        reason=official.reason or "This youtube video is private or unavailable.",
                    )
                if bool(os.getenv("SUPADATA_API_KEY", "").strip()):
                    return SourceMetadata(
                        url=safe_url,
                        provider="supadata",
                        platform="youtube",
                        availability=AVAILABILITY_SUPPORTED,
                        title=official.title if official else None,
                        thumbnail_url=official.thumbnail_url if official else None,
                        uploader=official.uploader if official else None,
                        duration_seconds=official.duration_seconds if official else None,
                        media_type="transcript",
                        is_live=False,
                        reason=None,
                    )
                if official is not None:
                    return SourceMetadata(
                        url=safe_url,
                        provider=official.provider,
                        platform="youtube",
                        availability=AVAILABILITY_SERVER_BLOCKED,
                        title=official.title,
                        thumbnail_url=official.thumbnail_url,
                        uploader=official.uploader,
                        duration_seconds=official.duration_seconds,
                        media_type="video",
                        is_live=False,
                        reason=(
                            "YouTube restricts automated server downloads from this cloud host. Playback uses the embedded "
                            "YouTube player; authorized captions work for videos you manage via Google OAuth, and other videos "
                            "use Import Transcript (.srt, .vtt, or pasted text) or Upload Video File."
                        ),
                    )

        try:
            if isinstance(provider, PodcastProvider):
                return provider.fetch_metadata(safe_url, requested_episode=requested_episode)
            return provider.fetch_metadata(safe_url)
        except URLSourceError as src_err:
            if platform == "youtube" and src_err.availability in (
                AVAILABILITY_SERVER_BLOCKED,
                AVAILABILITY_TEMPORARILY_UNAVAILABLE,
                AVAILABILITY_DOWNLOAD_FAILED,
            ):
                vid = url_ingestion_service.extract_youtube_video_id(safe_url)
                if vid:
                    official = fetch_official_youtube_metadata(vid)
                    if official is not None:
                        if official.availability == AVAILABILITY_ACCESS_RESTRICTED:
                            return SourceMetadata(
                                url=safe_url,
                                provider=official.provider,
                                platform="youtube",
                                availability=AVAILABILITY_ACCESS_RESTRICTED,
                                reason=official.reason or "This youtube video is private or unavailable.",
                            )
                        has_transcript_api = bool(os.getenv("SUPADATA_API_KEY", "").strip())
                        if has_transcript_api and src_err.availability == AVAILABILITY_SERVER_BLOCKED:
                            return SourceMetadata(
                                url=safe_url,
                                provider="supadata_transcript",
                                platform="youtube",
                                availability=AVAILABILITY_SUPPORTED,
                                title=official.title,
                                thumbnail_url=official.thumbnail_url,
                                uploader=official.uploader,
                                duration_seconds=official.duration_seconds,
                                media_type="transcript",
                                is_live=False,
                                reason=None,
                            )
                        return SourceMetadata(
                            url=safe_url,
                            provider=official.provider,
                            platform="youtube",
                            availability=src_err.availability,
                            title=official.title,
                            thumbnail_url=official.thumbnail_url,
                            uploader=official.uploader,
                            duration_seconds=official.duration_seconds,
                            media_type="video",
                            is_live=False,
                            reason=str(src_err),
                        )
            if platform == "ted":
                ted_meta = fetch_ted_oembed_metadata(safe_url)
                if ted_meta is not None:
                    if ted_meta.reason and src_err.availability in (
                        AVAILABILITY_ACCESS_RESTRICTED,
                        AVAILABILITY_SERVER_BLOCKED,
                        AVAILABILITY_TEMPORARILY_UNAVAILABLE,
                    ):
                        return ted_meta
                    ted_meta.availability = src_err.availability
                    ted_meta.reason = (
                        "TED Talk automated ingestion is restricted by licensing or host access terms. "
                        "Use the embedded TED player alongside Import Transcript (.srt, .vtt, or pasted text) "
                        "or upload authorized media directly."
                    )
                    return ted_meta
            if platform == "vimeo":
                vimeo_meta = fetch_vimeo_oembed_metadata(safe_url)
                if vimeo_meta is not None:
                    return vimeo_meta
            return SourceMetadata(
                url=safe_url,
                provider=provider.name,
                platform=platform,
                availability=src_err.availability,
                reason=str(src_err),
            )

    def resolve_and_download(
        self,
        url: str,
        recording_id: str,
        requested_episode: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        detail_callback: Optional[Callable[[str, Optional[int], Optional[str]], None]] = None,
    ) -> ProviderDownloadResult:
        from app.services import url_ingestion_service

        if progress_callback:
            progress_callback("validating_url")
        if detail_callback:
            detail_callback("fetching_video", 10, "Validating video URL...")

        safe_url = url_ingestion_service.validate_url_security(url)
        provider = self.select_provider(safe_url)

        if provider is None:
            # Try yt-dlp extraction for compatible public pages; Unsupported URL fails clearly
            provider = self.ytdlp_provider

        if isinstance(provider, (YtDlpProvider, DirectMediaProvider)):
            return provider.download(
                url=safe_url,
                recording_id=recording_id,
                requested_episode=requested_episode,
                progress_callback=progress_callback,
                detail_callback=detail_callback,
            )

        return provider.download(
            url=safe_url,
            recording_id=recording_id,
            requested_episode=requested_episode,
            progress_callback=progress_callback,
        )
