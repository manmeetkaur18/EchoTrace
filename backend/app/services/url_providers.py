import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from app.services.pipeline_service import AUDIO_EXTENSIONS, SUPPORTED_EXTENSIONS, VIDEO_EXTENSIONS
from app.services.registry_service import resolve_data_dir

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
YTDLP_METADATA_TIMEOUT_SECONDS: float = 45.0
YTDLP_DOWNLOAD_TIMEOUT_SECONDS: float = 900.0     # 15 minutes for long 1-3h videos
FFMPEG_NORMALIZE_TIMEOUT_SECONDS: float = 900.0   # 15 minutes for long media normalization
MAX_CONCURRENT_DOWNLOADS: int = 3
MIN_FREE_DISK_BYTES: int = 100 * 1024 * 1024      # Require at least 100 MB free before starting downloads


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
    raw_info: Dict[str, Any] = field(default_factory=dict, repr=False)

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
            "reason": self.reason,
        }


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

    # 1b. YouTube automated cloud-IP bot-check (distinct from private/members/DRM)
    if any(k in low for k in (
        "sign in to confirm you're not a bot",
        "sign in to confirm you’re not a bot",
        "confirm you're not a bot",
        "confirm you are not a bot",
    )):
        return TemporarilyUnavailableError(
            f"{platform.capitalize()} blocked automated access from the server IP ('Sign in to confirm you're not a bot'). Try another public video or upload the file directly."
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
        return AccessRestrictedError(
            f"Access to this {platform} source is restricted (private, login-required, paywalled, or region-blocked)."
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
        return UnsupportedSourceError(
            f"This {platform} media was not found or is no longer available."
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

    def fetch_metadata(self, url: str) -> SourceMetadata:
        parsed = urlparse(url)
        filename = Path(parsed.path).name or "Direct Media"
        ext = Path(parsed.path).suffix.lower()
        media_type = "video" if ext in (".mp4", ".webm") else "audio"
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
    ) -> ProviderDownloadResult:
        from app.services import url_ingestion_service

        if progress_callback:
            progress_callback("downloading_media")

        meta = self.fetch_metadata(url)
        with _DOWNLOAD_SEMAPHORE:
            downloaded_path, ext = url_ingestion_service.download_media_from_url(
                url=url,
                recording_id=recording_id,
            )

        # Normalize .webm/.ogg/.flac into core .mp4/.m4a if needed
        target_upload_dir = url_ingestion_service.get_upload_dir()
        final_path, final_ext, media_type = normalize_downloaded_media(
            source_path=downloaded_path,
            recording_id=recording_id,
            target_dir=target_upload_dir,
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
        path_lower = parsed.path.lower()
        return (
            path_lower.endswith(".rss")
            or path_lower.endswith(".xml")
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
            "--socket-timeout", "15",
            "--retries", "2",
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
            if any(
                k in err_low
                for k in (
                    "sign in to confirm",
                    "not a bot",
                    "requested format is not available",
                    "failed to extract any player response",
                    "unable to extract player",
                )
            ):
                logger.info("Retrying public YouTube extraction using fallback player_client profile...")
                fallback_cmd = (
                    self._base_flags()
                    + ["--extractor-args", "youtube:player_client=android_vr,ios,tv"]
                    + cmd_tail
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

        meta = self.fetch_metadata(url)

        if progress_callback:
            progress_callback("downloading_media")

        max_download_bytes = get_max_ytdlp_download_size_bytes()
        max_mb = max_download_bytes // (1024 * 1024)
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

        with tempfile.TemporaryDirectory(prefix=f"echotrace_ytdlp_{recording_id}_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            out_template = str(tmp_path / f"{recording_id}.%(ext)s")

            cmd_tail = [
                "--max-filesize", f"{max_mb}M",
                "-f", format_spec,
                "--merge-output-format", "mp4",
                "-o", out_template,
                meta.url,
            ]

            with _DOWNLOAD_SEMAPHORE:
                try:
                    proc = self._run_ytdlp_with_fallback(
                        cmd_tail=cmd_tail,
                        timeout_seconds=YTDLP_DOWNLOAD_TIMEOUT_SECONDS,
                        platform=meta.platform,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise TemporarilyUnavailableError(
                        f"Downloading from {meta.platform} timed out after {int(YTDLP_DOWNLOAD_TIMEOUT_SECONDS)}s."
                    ) from exc

            if proc.returncode != 0:
                logger.warning(
                    "yt-dlp download failed for '%s' (code=%s): %s",
                    meta.url,
                    proc.returncode,
                    (proc.stderr or "")[-500:],
                )
                raise _classify_ytdlp_error(proc.stderr, meta.platform)

            # Locate downloaded artifact inside isolated temporary directory
            candidates = [
                p for p in tmp_path.iterdir()
                if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp"))
            ]
            if not candidates:
                raise DownloadFailedError(
                    f"Download from {meta.platform} completed without a valid media file (it may exceed the {max_mb} MB limit).",
                    retryable=False,
                )

            # Prefer largest valid media file if multiple artifacts exist
            downloaded_file = max(candidates, key=lambda p: p.stat().st_size)
            file_size = downloaded_file.stat().st_size
            if file_size == 0:
                raise DownloadFailedError("Downloaded file is empty (0 bytes).", retryable=True)
            if file_size > max_download_bytes:
                raise DownloadFailedError(
                    f"Downloaded media size ({file_size / (1024 * 1024):.2f} MB) exceeds maximum allowed limit of {max_mb} MB.",
                    retryable=False,
                )

            final_path, final_ext, media_type = normalize_downloaded_media(
                source_path=downloaded_file,
                recording_id=recording_id,
                target_dir=target_upload_dir,
                max_bytes=max_download_bytes,
            )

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

        try:
            if isinstance(provider, PodcastProvider):
                return provider.fetch_metadata(safe_url, requested_episode=requested_episode)
            return provider.fetch_metadata(safe_url)
        except URLSourceError as src_err:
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
    ) -> ProviderDownloadResult:
        from app.services import url_ingestion_service

        if progress_callback:
            progress_callback("validating_url")

        safe_url = url_ingestion_service.validate_url_security(url)
        provider = self.select_provider(safe_url)

        if provider is None:
            # Try yt-dlp extraction for compatible public pages; Unsupported URL fails clearly
            provider = self.ytdlp_provider

        return provider.download(
            url=safe_url,
            recording_id=recording_id,
            requested_episode=requested_episode,
            progress_callback=progress_callback,
        )
