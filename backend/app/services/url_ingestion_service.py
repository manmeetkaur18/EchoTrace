import ipaddress
import logging
import os
from pathlib import Path
import re
import socket
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union
from urllib.parse import parse_qs, urlparse, urljoin
import uuid
import xml.etree.ElementTree as ET

import httpx

from app.services.pipeline_service import (
    AUDIO_EXTENSIONS,
    MAX_AUDIO_SIZE_BYTES,
    SUPPORTED_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ingest_recording,
)
from app.services.registry_service import resolve_data_dir

# Configure module logger for server-side diagnostics
logger = logging.getLogger(__name__)

# Base directory paths under ECHOTRACE_DATA_DIR (defaults to backend/data/uploads/)
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
UPLOAD_DIR = resolve_data_dir() / "uploads"
_INITIAL_UPLOAD_DIR = UPLOAD_DIR


def get_upload_dir() -> Path:
    """Resolve the uploads directory (honoring test patches and ECHOTRACE_DATA_DIR)."""
    if UPLOAD_DIR != _INITIAL_UPLOAD_DIR:
        return Path(UPLOAD_DIR)
    return resolve_data_dir() / "uploads"

# ---------------------------------------------------------
# Security & Limit Configuration
# ---------------------------------------------------------
MAX_DOWNLOAD_SIZE_BYTES: int = 100 * 1024 * 1024  # 100 MB max downloaded media
MAX_FEED_SIZE_BYTES: int = 5 * 1024 * 1024        # 5 MB max RSS feed size
MAX_REDIRECTS: int = 5
CONNECT_TIMEOUT_SECONDS: float = 10.0
READ_TIMEOUT_SECONDS: float = 30.0
STREAM_CHUNK_SIZE_BYTES: int = 64 * 1024          # 64 KB per stream chunk

ALLOWED_SCHEMES: Set[str] = {"http", "https"}

# Content-Type mapping to permitted file extensions
CONTENT_TYPE_MAP: Dict[str, str] = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-pn-wav": ".wav",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".m4a",
    "audio/ogg": ".ogg",
    "application/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "audio/webm": ".webm",
}

DIRECT_URL_EXTENSIONS: Set[str] = SUPPORTED_EXTENSIONS | {".webm", ".ogg", ".flac", ".aac"}
STREAM_MANIFEST_EXTENSIONS: Set[str] = {".m3u8", ".mpd"}

# Regex patterns for platform source detection
YOUTUBE_ID_RE = re.compile(r"^[\w-]{11}$")
YOUTUBE_REGEX = re.compile(
    r"^https?:\/\/(?:(?:www|m|music)\.)?(?:youtube\.com\/(?:watch\?v=|embed\/|v\/|shorts\/|live\/)|youtu\.be\/)([\w-]{11})",
    re.IGNORECASE,
)
TED_REGEX = re.compile(
    r"^https?:\/\/(?:www\.)?ted\.com\/talks\/([\w-]+)",
    re.IGNORECASE,
)


def extract_youtube_video_id(url: str) -> Optional[str]:
    """
    Safely extract a valid 11-character YouTube video ID from standard watch,
    shortened youtu.be, shorts, embed, live, or music URLs regardless of query parameter order.
    """
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return None
    host = (parsed.hostname or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    for sub in ("m.", "music."):
        if host.startswith(sub) and host[len(sub):] == "youtube.com":
            host = "youtube.com"
            break

    path_parts = [p for p in parsed.path.split("/") if p]
    if host == "youtu.be":
        if path_parts and YOUTUBE_ID_RE.match(path_parts[0]):
            return path_parts[0]
        return None

    if host == "youtube.com" or host.endswith(".youtube.com"):
        if parsed.path in ("/watch", "/watch/"):
            qs = parse_qs(parsed.query)
            vid = (qs.get("v") or [None])[0]
            if isinstance(vid, str) and YOUTUBE_ID_RE.match(vid):
                return vid
            return None
        if len(path_parts) >= 2 and path_parts[0].lower() in ("shorts", "embed", "v", "live"):
            if YOUTUBE_ID_RE.match(path_parts[1]):
                return path_parts[1]
            return None
    return None


def _is_youtube_host(hostname: Optional[str]) -> bool:
    if not hostname:
        return False
    host = hostname.lower().strip(".")
    return host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com") or host.endswith(".youtu.be")


def normalize_youtube_url(url: str) -> str:
    """Validate and canonicalize public YouTube URLs safely."""
    video_id = extract_youtube_video_id(url)
    if not video_id:
        raise ValueError(
            "Invalid YouTube URL: could not find a valid 11-character video ID. "
            "Use a link such as https://www.youtube.com/watch?v=VIDEO_ID, https://youtu.be/VIDEO_ID, or /shorts/VIDEO_ID."
        )
    return f"https://www.youtube.com/watch?v={video_id}"


# ---------------------------------------------------------
# 1. URL Security & SSRF Protection
# ---------------------------------------------------------
def is_ip_restricted(ip_obj: Union[ipaddress.IPv4Address, ipaddress.IPv6Address]) -> bool:
    """
    Rigorously verifies whether an IP address belongs to a non-public, internal,
    loopback, link-local, multicast, reserved, unspecified, or embedded private range.

    Covers:
    - IPv4: loopback (127.0.0.0/8), private (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16),
      link-local / cloud metadata (169.254.0.0/16), multicast (224.0.0.0/4),
      reserved (240.0.0.0/4), unspecified (0.0.0.0/8), broadcast (255.255.255.255).
    - IPv6: loopback (::1), unspecified (::), unique-local ULA (fc00::/7, fd00::/8),
      link-local (fe80::/10), multicast (ff00::/8), documentation (2001:db8::/32).
    - IPv6 transitions & embeddings:
      * IPv4-mapped IPv6 (::ffff:x.x.x.x)
      * 6to4 prefix (2002::/16 embedding IPv4 in bytes 2..6)
      * Teredo prefix (2001:0000::/32 embedding inverted IPv4 in bytes 12..16)

    Args:
        ip_obj: An instantiated IPv4Address or IPv6Address.

    Returns:
        bool: True if the address is restricted / private; False if publicly routable.
    """
    # 1. Base property checks
    if (
        not ip_obj.is_global
        or ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        return True

    # 2. IPv6-specific transitions and embeddings
    if isinstance(ip_obj, ipaddress.IPv6Address):
        # IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1)
        if ip_obj.ipv4_mapped:
            return is_ip_restricted(ip_obj.ipv4_mapped)

        # 6to4 encapsulation (2002::/16) - bytes 2..6 contain an IPv4 address
        if ip_obj in ipaddress.IPv6Network("2002::/16"):
            embedded_ipv4 = ipaddress.IPv4Address(ip_obj.packed[2:6])
            if is_ip_restricted(embedded_ipv4):
                return True

        # Teredo tunneling (2001:0000::/32) - last 4 bytes contain XOR'd client IPv4
        if ip_obj in ipaddress.IPv6Network("2001::/32"):
            raw_bytes = bytes(b ^ 0xFF for b in ip_obj.packed[12:16])
            embedded_ipv4 = ipaddress.IPv4Address(raw_bytes)
            if is_ip_restricted(embedded_ipv4):
                return True

    return False


def validate_url_security(url: str) -> str:
    """
    Validates URL scheme, resolves hostname to IP addresses, and ensures the target
    is a publicly routable address to defend against SSRF (Server-Side Request Forgery)
    and unauthorized access to internal resources.

    Security Controls:
    1. Rejects schemes other than http and https.
    2. Resolves DNS via socket.getaddrinfo and inspects every resolved IP address.
    3. Blocks loopback, private RFC-1918, link-local, multicast, reserved, and IPv6 ULA.
    4. Rejects IPv4-mapped and IPv4-embedded IPv6 addresses targeting private networks.

    Args:
        url (str): The raw user-supplied URL.

    Returns:
        str: Validated, stripped URL string.

    Raises:
        ValueError: If scheme is disallowed, hostname is missing, or IP is private/restricted.
    """
    if isinstance(url, bool) or not isinstance(url, str):
        raise TypeError(f"URL must be a string, got {type(url).__name__}.")

    clean_url = url.strip()
    if not clean_url:
        raise ValueError("URL must not be empty or whitespace-only.")

    parsed = urlparse(clean_url)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ValueError(
            f"Unsupported URL scheme '{scheme}'. Only HTTP and HTTPS are permitted."
        )

    hostname = parsed.hostname
    if not hostname:
        raise ValueError(f"URL '{clean_url}' does not contain a valid hostname.")

    port = parsed.port or (443 if scheme == "https" else 80)

    # Resolve hostname to all associated IP addresses
    try:
        addr_info = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(
            f"Failed to resolve hostname '{hostname}': {exc}"
        ) from exc

    resolved_ips: Set[str] = set()
    for entry in addr_info:
        sockaddr = entry[4]
        ip_str = sockaddr[0]
        resolved_ips.add(ip_str)

    if not resolved_ips:
        raise ValueError(f"No IP addresses resolved for host '{hostname}'.")

    # Inspect every resolved IP address
    for ip_str in resolved_ips:
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise ValueError(f"Invalid resolved IP '{ip_str}': {exc}") from exc

        if is_ip_restricted(ip_obj):
            logger.warning(
                "SSRF attempt blocked: Hostname '%s' resolved to restricted IP %s.",
                hostname,
                ip_obj,
            )
            raise ValueError(
                f"URL host '{hostname}' resolves to restricted internal/private IP address: {ip_obj}. Access denied."
            )

    if _is_youtube_host(hostname):
        return normalize_youtube_url(clean_url)

    return clean_url


# ---------------------------------------------------------
# 2. Source Category Classifier
# ---------------------------------------------------------
def classify_source_url(url: str) -> str:
    """
    Classifies a submitted URL into its corresponding EchoTrace source category.

    Categories:
    - "youtube": YouTube watch or share link.
    - "ted": TED Talk page link.
    - "podcast_rss": RSS/XML podcast feed.
    - "direct_media": Direct audio or video link (.mp3, .wav, .m4a, .mp4).
    - "unsupported": Unrecognized or unsupported URL.

    Args:
        url (str): The URL to inspect.

    Returns:
        str: Category identifier string.
    """
    parsed = urlparse(url)
    path_lower = parsed.path.lower()

    if extract_youtube_video_id(url) or YOUTUBE_REGEX.match(url):
        return "youtube"

    if TED_REGEX.match(url):
        return "ted"

    # Direct audio/video file extension
    for ext in DIRECT_URL_EXTENSIONS:
        if path_lower.endswith(ext):
            return "direct_media"

    # Public HLS / DASH stream manifests
    for ext in STREAM_MANIFEST_EXTENSIONS:
        if path_lower.endswith(ext):
            return "hls_dash"

    from app.services.url_providers import YTDLP_KNOWN_HOSTS, _host_matches, _normalize_host

    host = _normalize_host(parsed.hostname)
    # Common RSS feed host/extension patterns
    if (
        host.startswith(("feeds.", "rss."))
        or path_lower.endswith(".rss")
        or path_lower.endswith(".xml")
        or path_lower.endswith("/rss")
        or path_lower.endswith("/feed")
        or "feed=" in parsed.query.lower()
        or path_lower.endswith("/podcast")
    ):
        return "podcast_rss"

    if _host_matches(host, YTDLP_KNOWN_HOSTS):
        return "ytdlp_video"

    return "unsupported"


# ---------------------------------------------------------
# 3. Magic Bytes & File Signature Detection
# ---------------------------------------------------------
def detect_extension_from_magic_bytes(header_bytes: bytes) -> Optional[str]:
    """
    Inspects initial bytes of a downloaded payload to determine verified media file format.
    Ensures that HTML, executables, archives, and arbitrary binaries are strictly rejected.

    Signatures:
    - MP3 (with ID3): starts with 'ID3' (bytes 0..3)
    - MP3 (frame sync): starts with 0xFF and second byte has sync bits set (0xE0) and Layer III bits (0x02)
    - WAV: starts with 'RIFF' and contains 'WAVE' at offset 8..12
    - MP4 / M4A: contains 'ftyp' at offset 4..8 with corresponding brand identifier
    """
    if len(header_bytes) < 4:
        return None

    # Immediate rejection of known non-media signatures (HTML, XML, executables, archives)
    if (
        header_bytes.startswith(b"<!DO")
        or header_bytes.startswith(b"<!do")
        or header_bytes.startswith(b"<htm")
        or header_bytes.startswith(b"<HTM")
        or header_bytes.startswith(b"<?xm")
        or header_bytes.startswith(b"MZ")        # Windows PE executable
        or header_bytes.startswith(b"\x7fELF")   # Linux ELF executable
        or header_bytes.startswith(b"PK\x03\x04")# ZIP archive / JAR
        or header_bytes.startswith(b"7z\xbc\xaf")# 7-Zip archive
        or header_bytes.startswith(b"Rar!\x1a")  # RAR archive
    ):
        return None

    # MP3 (ID3 tag header)
    if header_bytes[:3] == b"ID3":
        return ".mp3"

    # MP3 (MPEG audio frame sync: 11 bits sync word + Layer III)
    # Byte 0: 0xFF
    # Byte 1: 0b111xxxxx (sync bits) and bits 1..2 describe layer (0b01 = Layer III)
    if (
        header_bytes[0] == 0xFF
        and (header_bytes[1] & 0xE0) == 0xE0
        and ((header_bytes[1] >> 1) & 0x03) == 0x01
    ):
        return ".mp3"

    # WAV (RIFF....WAVE)
    if len(header_bytes) >= 12 and header_bytes[:4] == b"RIFF" and header_bytes[8:12] == b"WAVE":
        return ".wav"

    # MP4 / M4A (ISO Base Media File Format: ....ftyp)
    if len(header_bytes) >= 12 and header_bytes[4:8] == b"ftyp":
        brand = header_bytes[8:12]
        if brand in (b"M4A ", b"m4a "):
            return ".m4a"
        return ".mp4"

    # WebM / Matroska (EBML header: 0x1A 0x45 0xDF 0xA3)
    if header_bytes[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm"

    # OGG container (OggS)
    if header_bytes[:4] == b"OggS":
        return ".ogg"

    # FLAC lossless audio (fLaC)
    if header_bytes[:4] == b"fLaC":
        return ".flac"

    return None


# ---------------------------------------------------------
# 4. Secure Streaming Downloader
# ---------------------------------------------------------
def download_media_from_url(
    url: str,
    recording_id: Optional[str] = None,
    max_bytes: int = MAX_DOWNLOAD_SIZE_BYTES,
) -> Tuple[Path, str]:
    """
    Downloads media from an external URL with comprehensive security controls:
    - Validates target IP against SSRF before connecting.
    - Manually tracks redirects (up to 5) and re-validates each redirect destination.
    - Disables environment proxy inheritance (`trust_env=False`) to prevent proxy bypass.
    - Streams directly to disk without loading full file into memory.
    - Immediately aborts and cleans up if byte count exceeds max_bytes (default: 100 MB).
    - Requires mandatory media signature (magic bytes) validation. Content-Type and URL
      extensions are never trusted without signature proof.
    - Generates a safe server-side UUID filename (never trusts user-provided filename).

    Args:
        url (str): Target media URL.
        recording_id (Optional[str]): Optional custom recording ID (generates UUID if None).
        max_bytes (int): Maximum permitted download size in bytes (default: 100 MB).

    Returns:
        Tuple[Path, str]: (Path to downloaded file on disk, detected file extension).

    Raises:
        ValueError: If security checks fail, redirect limit is exceeded, download exceeds size,
                    or file signature is invalid/unsupported.
        Exception: If download connection or streaming fails.
    """
    current_url = validate_url_security(url)
    rec_id = recording_id.strip() if recording_id else str(uuid.uuid4())
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)

    client_timeout = httpx.Timeout(
        timeout=READ_TIMEOUT_SECONDS,
        connect=CONNECT_TIMEOUT_SECONDS,
    )

    redirect_count = 0
    temp_target_path: Optional[Path] = None

    try:
        # trust_env=False prevents proxy environment variables (HTTP_PROXY, HTTPS_PROXY)
        # from bypassing intended IP validation.
        with httpx.Client(
            follow_redirects=False,
            timeout=client_timeout,
            trust_env=False,
        ) as client:

            # Handle redirects manually to re-verify SSRF on each hop
            while redirect_count <= MAX_REDIRECTS:
                response = client.get(current_url, headers={"User-Agent": "EchoTrace/1.0"})

                if response.is_redirect:
                    redirect_count += 1
                    if redirect_count > MAX_REDIRECTS:
                        raise ValueError(
                            f"Exceeded maximum redirect limit of {MAX_REDIRECTS}."
                        )

                    location = response.headers.get("Location")
                    if not location:
                        raise ValueError("Received redirect without Location header.")

                    next_url = urljoin(current_url, location)
                    current_url = validate_url_security(next_url)
                    logger.info("Redirect %d: -> %s", redirect_count, current_url)
                    continue

                # Final destination reached
                if response.status_code != 200:
                    raise ValueError(
                        f"Failed to fetch media from URL. HTTP status: {response.status_code}."
                    )

                # Check Content-Length if present
                content_length_header = response.headers.get("Content-Length")
                if content_length_header:
                    try:
                        content_length = int(content_length_header)
                        if content_length > max_bytes:
                            size_mb = content_length / (1024 * 1024)
                            limit_mb = max_bytes / (1024 * 1024)
                            raise ValueError(
                                f"Source media size ({size_mb:.2f} MB) exceeds maximum allowed limit of {limit_mb:.0f} MB."
                            )
                    except ValueError as parse_err:
                        if "exceeds maximum allowed limit" in str(parse_err):
                            raise

                # Determine candidate extension from URL path or Content-Type
                content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                detected_ext = CONTENT_TYPE_MAP.get(content_type)

                if not detected_ext:
                    parsed_path = urlparse(current_url).path.lower()
                    for ext in DIRECT_URL_EXTENSIONS:
                        if parsed_path.endswith(ext):
                            detected_ext = ext
                            break

                # Stream response body to disk
                temp_filename = f"tmp_{rec_id}.bin"
                temp_target_path = upload_dir / temp_filename

                total_downloaded = 0
                header_sample = bytearray()

                with open(temp_target_path, "wb") as f_out:
                    try:
                        # Stream chunks from response
                        for chunk in response.iter_bytes(chunk_size=STREAM_CHUNK_SIZE_BYTES):
                            if not chunk:
                                continue

                            if len(header_sample) < 64:
                                header_sample.extend(chunk[: 64 - len(header_sample)])

                            total_downloaded += len(chunk)
                            if total_downloaded > max_bytes:
                                size_mb = total_downloaded / (1024 * 1024)
                                limit_mb = max_bytes / (1024 * 1024)
                                raise ValueError(
                                    f"Download exceeded maximum allowed limit of {limit_mb:.0f} MB (read {size_mb:.2f} MB)."
                                )

                            f_out.write(chunk)
                    finally:
                        response.close()

                if total_downloaded == 0:
                    raise ValueError("Downloaded file is empty (0 bytes).")

                # Mandatory file signature (magic bytes) verification
                magic_ext = detect_extension_from_magic_bytes(bytes(header_sample))
                if not magic_ext or magic_ext not in DIRECT_URL_EXTENSIONS:
                    allowed_list = ", ".join(sorted(DIRECT_URL_EXTENSIONS))
                    raise ValueError(
                        f"Downloaded content signature is invalid, unrecognized, or untrusted. "
                        f"Allowed media formats are: {allowed_list} (received Content-Type: '{content_type}')."
                    )

                # Ensure claimed extension is consistent with actual signature
                if detected_ext and detected_ext != magic_ext:
                    raise ValueError(
                        f"Mismatched media format: URL or Content-Type indicated '{detected_ext}', "
                        f"but verified file signature is '{magic_ext}'."
                    )

                final_ext = magic_ext

                # Rename to permanent server-side safe UUID filename
                final_filename = f"{rec_id}{final_ext}"
                final_path = upload_dir / final_filename

                if temp_target_path.exists():
                    temp_target_path.replace(final_path)

                logger.info(
                    "Stream download complete: '%s' (%.2f MB, ext=%s).",
                    final_filename,
                    total_downloaded / (1024 * 1024),
                    final_ext,
                )

                return final_path, final_ext

    except Exception:
        # Clean up any partial or temporary files left behind on failure
        if temp_target_path and temp_target_path.exists():
            try:
                temp_target_path.unlink()
            except Exception:
                pass
        raise


# ---------------------------------------------------------
# 5. Incremental Stream Fetcher for Podcast RSS Feeds
# ---------------------------------------------------------
def fetch_podcast_rss_text(
    url: str,
    max_bytes: int = MAX_FEED_SIZE_BYTES,
) -> str:
    """
    Safely retrieves a podcast RSS feed via HTTP streaming with strict SSRF controls:
    - Disables automatic redirects; manually re-validates each redirect target against SSRF.
    - Enforces MAX_REDIRECTS (5).
    - Disables environment proxy inheritance (`trust_env=False`).
    - Streams response body incrementally to enforce MAX_FEED_SIZE_BYTES (5 MB) without
      loading unbounded payloads into memory.
    - Closes response streams and cleans up properly on any error or limit breach.

    Args:
        url (str): Target RSS feed URL.
        max_bytes (int): Maximum allowed feed size in bytes (default: 5 MB).

    Returns:
        str: Decoded XML text of the RSS feed.

    Raises:
        ValueError: If security checks fail, redirect limit is exceeded, or feed size > max_bytes.
    """
    current_url = validate_url_security(url)
    redirect_count = 0

    client_timeout = httpx.Timeout(
        timeout=READ_TIMEOUT_SECONDS,
        connect=CONNECT_TIMEOUT_SECONDS,
    )

    with httpx.Client(
        follow_redirects=False,
        timeout=client_timeout,
        trust_env=False,
    ) as client:
        while redirect_count <= MAX_REDIRECTS:
            response = client.get(current_url, headers={"User-Agent": "EchoTrace/1.0"})

            if response.is_redirect:
                redirect_count += 1
                if redirect_count > MAX_REDIRECTS:
                    raise ValueError(
                        f"Exceeded maximum redirect limit of {MAX_REDIRECTS}."
                    )

                location = response.headers.get("Location")
                if not location:
                    raise ValueError("Received redirect without Location header.")

                next_url = urljoin(current_url, location)
                current_url = validate_url_security(next_url)
                logger.info("RSS Redirect %d: -> %s", redirect_count, current_url)
                continue

            # Final destination reached
            if response.status_code != 200:
                raise ValueError(
                    f"Failed to fetch podcast RSS feed. HTTP status: {response.status_code}."
                )

            # Check Content-Length header if present
            content_length_header = response.headers.get("Content-Length")
            if content_length_header:
                try:
                    cl = int(content_length_header)
                    if cl > max_bytes:
                        limit_mb = max_bytes / (1024 * 1024)
                        raise ValueError(
                            f"Podcast RSS feed exceeds maximum allowed size of {limit_mb:.0f} MB."
                        )
                except ValueError as parse_err:
                    if "exceeds maximum allowed size" in str(parse_err):
                        raise

            # Stream body incrementally to enforce byte limit safely
            total_bytes = 0
            chunks: List[bytes] = []

            try:
                for chunk in response.iter_bytes(chunk_size=STREAM_CHUNK_SIZE_BYTES):
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        limit_mb = max_bytes / (1024 * 1024)
                        raise ValueError(
                            f"Podcast RSS feed exceeds maximum allowed size of {limit_mb:.0f} MB."
                        )
                    chunks.append(chunk)
            finally:
                response.close()

            if total_bytes == 0:
                raise ValueError("Podcast RSS feed is empty (0 bytes).")

            raw_bytes = b"".join(chunks)
            encoding = response.encoding or "utf-8"
            try:
                return raw_bytes.decode(encoding)
            except (UnicodeDecodeError, LookupError):
                return raw_bytes.decode("utf-8", errors="replace")

    raise ValueError(f"Exceeded maximum redirect limit of {MAX_REDIRECTS}.")


# ---------------------------------------------------------
# 6. Podcast RSS Feed Parser
# ---------------------------------------------------------
def parse_podcast_rss(
    rss_text: str,
    requested_episode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parses a podcast RSS 2.0 feed using standard library xml.etree.ElementTree.
    Extracts the audio enclosure URL for the requested episode (or the latest episode
    if requested_episode is None).

    Args:
        rss_text (str): Raw XML text of the RSS feed.
        requested_episode (Optional[str]): Optional episode title or GUID substring to match.

    Returns:
        Dict[str, Any]: Episode metadata containing:
            - title: str (Episode title)
            - enclosure_url: str (Direct audio download link)
            - enclosure_type: str (MIME type)
            - duration: Optional[str]

    Raises:
        ValueError: If XML is malformed, has no items, or lacks a valid audio enclosure.
    """
    try:
        root = ET.fromstring(rss_text)
    except ET.ParseError as exc:
        raise ValueError(f"Failed to parse podcast RSS feed XML: {exc}") from exc

    channel = root.find("channel")
    if channel is None:
        raise ValueError("Invalid podcast RSS: missing <channel> root element.")

    items = channel.findall("item")
    if not items:
        raise ValueError("Podcast feed contains no <item> episodes.")

    target_item: Optional[ET.Element] = None

    if requested_episode:
        req_clean = requested_episode.strip().lower()
        for item in items:
            title_elem = item.find("title")
            guid_elem = item.find("guid")
            title_text = title_elem.text.lower() if title_elem is not None and title_elem.text else ""
            guid_text = guid_elem.text.lower() if guid_elem is not None and guid_elem.text else ""

            if req_clean in title_text or req_clean in guid_text:
                target_item = item
                break

        if target_item is None:
            raise ValueError(
                f"Requested episode matching '{requested_episode}' was not found in podcast feed."
            )
    else:
        # Default to latest episode (first item in RSS channel)
        target_item = items[0]

    title_elem = target_item.find("title")
    title = title_elem.text.strip() if title_elem is not None and title_elem.text else "Untitled Episode"

    enclosure = target_item.find("enclosure")
    if enclosure is None:
        raise ValueError(
            f"Podcast episode '{title}' does not contain an audio <enclosure> link."
        )

    enclosure_url = enclosure.get("url")
    if not enclosure_url or not enclosure_url.strip():
        raise ValueError(
            f"Podcast episode '{title}' has an invalid or empty enclosure URL."
        )

    enclosure_type = enclosure.get("type", "audio/mpeg").strip().lower()

    return {
        "title": title,
        "enclosure_url": enclosure_url.strip(),
        "enclosure_type": enclosure_type,
    }


# ---------------------------------------------------------
# 7. Unified URL Ingestion Orchestrator
# ---------------------------------------------------------
def inspect_url_source(
    url: str,
    requested_episode: Optional[str] = None,
    resolver: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Safely inspects a submitted URL without downloading full media:
    - Validates SSRF & protocol safety.
    - Identifies platform and provider adapter.
    - Fetches title, thumbnail, duration, media_type, and availability status.
    """
    from app.services.url_providers import URLSourceResolver

    active_resolver = resolver or URLSourceResolver()
    meta = active_resolver.inspect_url(url=url, requested_episode=requested_episode)
    return meta.to_preview_dict()


def ingest_from_url(
    url: str,
    recording_id: Optional[str] = None,
    authorized_transcript: Optional[Dict[str, Any]] = None,
    requested_episode: Optional[str] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
    detail_callback: Optional[Callable[[str, Optional[int], Optional[str]], None]] = None,
    resolver: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Main entry point for URL-based recording ingestion:
    1. Validates URL security (blocks private IPs, loops, SSRF).
    2. If an authorized pre-existing transcript is provided, reuses it directly.
    3. Otherwise resolves the appropriate provider via URLSourceResolver
       (DirectMediaProvider, PodcastProvider, or YtDlpProvider):
       - Direct MP4/WebM/audio URLs: streamed with SSRF & magic-byte checks, normalized if needed.
       - Podcast RSS: parses feed and streams episode enclosure.
       - YouTube / TED / compatible public video platforms / HLS & DASH streams:
         extracted safely via yt-dlp when publicly permitted within size/duration limits.
    4. Passes the normalized local media file or transcript into ingest_recording().
    5. Cleans up any downloaded files in data/uploads/ if downstream ingestion fails.
    """
    from app.services.url_providers import URLSourceResolver

    if progress_callback:
        progress_callback("url_validated")
    if detail_callback:
        detail_callback("url_validated", 12, "URL validated...")

    # 1. Validate URL security
    safe_url = validate_url_security(url)
    rec_id = recording_id.strip() if recording_id else str(uuid.uuid4())

    # 2. Classify source category
    category = classify_source_url(safe_url)
    logger.info("Classified URL '%s' as category: %s", safe_url, category)

    # ---------------------------------------------------------
    # Fast Path: Authorized Pre-Existing Transcript Reuse
    # ---------------------------------------------------------
    if authorized_transcript is not None:
        if progress_callback:
            progress_callback("generating_embeddings")
        if detail_callback:
            detail_callback("generating_transcript", 90, "Generating transcript index...")

        ingest_kwargs: Dict[str, Any] = {
            "recording_id": rec_id,
            "existing_transcript": authorized_transcript,
        }
        if progress_callback is not None:
            ingest_kwargs["progress_callback"] = progress_callback
        if detail_callback is not None:
            ingest_kwargs["detail_callback"] = detail_callback

        result = ingest_recording(**ingest_kwargs)
        result["source_category"] = category if category != "podcast_rss" else "podcast"
        result["source_url"] = safe_url

        if category == "youtube":
            vid = extract_youtube_video_id(safe_url)
            if not vid:
                match = YOUTUBE_REGEX.match(safe_url)
                vid = match.group(1) if match else "unknown"
            result["video_id"] = vid
        elif category == "ted":
            match = TED_REGEX.match(safe_url)
            result["talk_slug"] = match.group(1) if match else "unknown"

        return result

    # ---------------------------------------------------------
    # Provider Resolution & Media Retrieval
    # ---------------------------------------------------------
    active_resolver = resolver or URLSourceResolver()
    dl_kwargs: Dict[str, Any] = {
        "url": safe_url,
        "recording_id": rec_id,
        "requested_episode": requested_episode,
        "progress_callback": progress_callback,
    }
    if detail_callback is not None:
        dl_kwargs["detail_callback"] = detail_callback
    dl_outcome = active_resolver.resolve_and_download(**dl_kwargs)

    downloaded_path = dl_outcome.file_path
    try:
        ingest_kwargs = {
            "recording_id": rec_id,
            "media_path": downloaded_path,
            "result_stage": "generating_transcript",
        }
        if progress_callback is not None:
            ingest_kwargs["progress_callback"] = progress_callback
        if detail_callback is not None:
            ingest_kwargs["detail_callback"] = detail_callback

        result = ingest_recording(**ingest_kwargs)
        source_cat = "podcast" if dl_outcome.metadata.provider == "podcast_rss" else dl_outcome.metadata.provider
        if dl_outcome.metadata.platform in ("youtube", "ted", "vimeo", "hls_dash"):
            source_cat = dl_outcome.metadata.platform

        result["source_category"] = source_cat
        result["source_url"] = safe_url
        result["platform"] = dl_outcome.metadata.platform
        result["media_type"] = dl_outcome.media_type
        if dl_outcome.metadata.title:
            result["title"] = dl_outcome.metadata.title
        if dl_outcome.metadata.thumbnail_url:
            result["thumbnail_url"] = dl_outcome.metadata.thumbnail_url
        result.update(dl_outcome.extra)
        return result
    except Exception:
        if downloaded_path.exists():
            try:
                downloaded_path.unlink()
            except Exception:
                pass
        raise
