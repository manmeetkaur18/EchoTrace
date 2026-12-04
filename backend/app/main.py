import logging
import os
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


def is_production_env() -> bool:
    env_val = os.getenv("ECHOTRACE_ENV") or os.getenv("ENVIRONMENT") or "development"
    return env_val.strip().lower() == "production"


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
    if not is_production_env():
        return LOCAL_ORIGIN_REGEX
    return None


app = FastAPI(
    title="EchoTrace",
    description="AI-powered multimedia search and evidence retrieval platform",
    version="1.0.0"
)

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


@app.get("/")
def home():
    return {
        "message": "Welcome to EchoTrace!",
        "status": "Backend is running"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }
