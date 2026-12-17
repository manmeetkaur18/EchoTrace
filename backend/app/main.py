from contextlib import asynccontextmanager
import importlib.util
import inspect
import logging
import os
import shutil
import sys
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.media import router as media_router
from app.routers.auth import router as auth_router
from app.routers.public import router as public_router
from app.routers.rag import router as rag_router
from app.routers.study import router as study_router
from app.services.audio_service import get_max_video_duration_seconds, resolve_ffmpeg_executable
from app.services.media_service import get_max_upload_size_mb
from app.services.registry_service import is_production_env
from app.worker import is_embedded_worker_enabled, start_embedded_worker, stop_embedded_worker

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BACKEND_DIR / ".env"
if ENV_PATH.is_file():
    load_dotenv(dotenv_path=ENV_PATH)

_DEV_DEFAULT_ORIGINS = [
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
LOCAL_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1|\[::1\]|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$"


def _normalize_origin(raw: str) -> Optional[str]:
    candidate = (raw or "").strip().strip('"').strip("'").rstrip("/")
    if not candidate or candidate == "*":
        return None
    if "://" not in candidate and "." in candidate and " " not in candidate:
        candidate = f"https://{candidate}"
    parsed = urlparse(candidate)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return None


def get_allowed_cors_origins() -> List[str]:
    origins: List[str] = []

    def _add(val: str) -> None:
        norm = _normalize_origin(val)
        if norm and norm not in origins:
            origins.append(norm)

    if not is_production_env():
        for dev_origin in _DEV_DEFAULT_ORIGINS:
            _add(dev_origin)

    raw_list = os.getenv("CORS_ALLOWED_ORIGINS", "")
    for item in raw_list.split(","):
        _add(item)

    frontend_base = os.getenv("FRONTEND_BASE_URL", "")
    _add(frontend_base)

    return origins


def get_allowed_origin_regex() -> Optional[str]:
    custom_regex = os.getenv("CORS_ALLOW_ORIGIN_REGEX", "").strip()
    if custom_regex:
        return custom_regex
    allow_vercel_previews = os.getenv("CORS_ALLOW_VERCEL_PREVIEWS", "").strip().lower() in ("1", "true", "yes")
    if allow_vercel_previews:
        return r"^https://[a-z0-9-]+(?:\.vercel\.app)$"
    if not is_production_env():
        return LOCAL_ORIGIN_REGEX
    return None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    is_test_runner = "unittest" in sys.modules or bool(os.getenv("PYTEST_CURRENT_TEST"))
    if not is_test_runner:
        start_embedded_worker()
    try:
        yield
    finally:
        if not is_test_runner:
            stop_embedded_worker()


_fastapi_kwargs = {
    "title": "EchoTrace",
    "description": "AI-powered multimedia search and evidence retrieval platform",
    "version": "1.0.0",
    "lifespan": lifespan,
}
if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
    _fastapi_kwargs["telemetry"] = {
        "tracing": False,
        "metrics": False,
        "logs": False,
        "operation_spans": False,
        "auto_configure": False,
    }

app = FastAPI(**_fastapi_kwargs)

# ---------------------------------------------------------
# CORS Configuration (Explicit Origins, Never Wildcard '*')
# ---------------------------------------------------------
ALLOWED_ORIGINS = get_allowed_cors_origins()
ALLOWED_ORIGIN_REGEX = get_allowed_origin_regex()

if is_production_env() and not ALLOWED_ORIGINS and not ALLOWED_ORIGIN_REGEX:
    logger.warning(
        "Production environment started with empty CORS_ALLOWED_ORIGINS and FRONTEND_BASE_URL; "
        "browser requests from Vercel will fail until configured."
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)

# Register API routers
app.include_router(auth_router)
app.include_router(public_router)
app.include_router(media_router)
app.include_router(rag_router)
app.include_router(study_router)


@app.get("/")
def home():
    return {
        "message": "Welcome to EchoTrace!",
        "status": "Backend is running"
    }


@app.get("/health")
def health_check():
    origins = get_allowed_cors_origins()
    regex = get_allowed_origin_regex()
    ffmpeg_bin = resolve_ffmpeg_executable()
    yt_dlp_spec = importlib.util.find_spec("yt_dlp")
    yt_dlp_version = None
    if yt_dlp_spec is not None:
        try:
            import yt_dlp.version
            yt_dlp_version = getattr(yt_dlp.version, "__version__", None)
        except Exception:
            yt_dlp_version = None
    return {
        "status": "healthy",
        "environment": "production" if is_production_env() else "development",
        "cors_configured": bool(origins or regex),
        "max_upload_size_mb": get_max_upload_size_mb(),
        "max_duration_seconds": int(get_max_video_duration_seconds()),
        "ffmpeg_available": bool(shutil.which("ffmpeg") or ffmpeg_bin != "ffmpeg"),
        "yt_dlp_available": yt_dlp_spec is not None,
        "yt_dlp_version": yt_dlp_version,
        "yt_dlp_ejs_available": importlib.util.find_spec("yt_dlp_ejs") is not None,
        "js_runtime_available": bool(shutil.which("node") or shutil.which("deno")),
        "youtube_api_configured": bool(os.getenv("YOUTUBE_API_KEY", "").strip()),
        "youtube_oauth_configured": bool(
            (os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip() and os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip())
            or os.getenv("YOUTUBE_OAUTH_ACCESS_TOKEN", "").strip()
        ),
        "transcript_api_configured": bool(os.getenv("SUPADATA_API_KEY", "").strip()),
        "worker_enabled": is_embedded_worker_enabled(),
    }
