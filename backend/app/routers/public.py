"""Public overview and demo Showcase endpoints (strictly no private user data)."""

from typing import Any, Dict, List

from fastapi import APIRouter

from app.services.audio_service import get_max_video_duration_seconds
from app.services.media_service import get_max_upload_size_mb
from app.services.url_providers import get_max_ytdlp_download_size_bytes

router = APIRouter(prefix="/api/public", tags=["Public"])

PUBLIC_PRODUCT_OVERVIEW: Dict[str, Any] = {
    "product_name": "EchoTrace",
    "tagline": "Turn audio and video recordings into searchable transcripts and clear, verified answers.",
    "is_demo": True,
    "public_capabilities": {
        "supported_formats": ["MP4", "MOV", "MKV", "WebM", "AVI", "M4V", "MP3", "WAV", "M4A", "OGG", "FLAC", "AAC"],
        "supported_sources": ["Direct Media Upload", "Video Links", "Podcast Feeds", "Transcript Import"],
        "supported_transcript_formats": [".srt", ".vtt", ".txt", ".json"],
        "transcript_import_supported": True,
        "pipeline_stages": 4,
        "retrieval_mode": "Timestamp-Aligned Q&A",
    },
    "features": [
        {
            "id": "transcription",
            "title": "Automatic Transcription",
            "description": "Upload audio or video and get a clean, clickable transcript aligned with the exact time each word was spoken.",
        },
        {
            "id": "sequential-rag",
            "title": "Ask Questions & Get Proof",
            "description": "Ask natural questions in plain English—including follow-ups like what was discussed before or after a topic—with clickable timestamps.",
        },
        {
            "id": "workspace",
            "title": "All-in-One Review Workspace",
            "description": "Play recordings side-by-side with synced transcripts, quick 10-second skips, and saved Q&A history for each recording.",
        },
        {
            "id": "isolation",
            "title": "Your Private Workspace",
            "description": "All recordings, transcripts, and conversations stay strictly private inside your personal account.",
        },
    ],
    "demo_recording": {
        "id": "demo-showcase-01",
        "is_demo": True,
        "title": "Demo: Product Strategy Sync (Sample Preview)",
        "media_type": "video",
        "duration_label": "06:42",
        "sample_transcript": [
            {
                "timestamp": "00:14",
                "text": "Welcome everyone. Today we are reviewing customer onboarding and how to help new users find answers inside long recordings.",
            },
            {
                "timestamp": "00:48",
                "text": "When every sentence in a transcript links straight to the playback timeline, anyone can verify a quote in one click.",
            },
            {
                "timestamp": "01:26",
                "text": "Right after reviewing transcripts, asking questions lets you jump directly to key decisions without rewatching the whole video.",
            },
        ],
        "sample_qa": {
            "question": "How do users verify answers inside a long recording?",
            "answer": "Every answer links back to exact spoken moments in the recording so you can click a timestamp and play that exact section right away.",
            "cited_timestamps": ["00:48", "01:26"],
        },
    },
}


@router.get(
    "/overview",
    summary="Public EchoTrace overview, features, and sample demo content",
)
def get_public_overview() -> Dict[str, Any]:
    """
    Returns static public product details and clearly labeled demo content.
    Never queries private recordings, users, or Q&A history tables.
    """
    return {
        **PUBLIC_PRODUCT_OVERVIEW,
        "public_capabilities": {
            **PUBLIC_PRODUCT_OVERVIEW["public_capabilities"],
            "max_upload_size_mb": get_max_upload_size_mb(),
            "max_duration_seconds": int(get_max_video_duration_seconds()),
            "max_url_download_size_mb": get_max_ytdlp_download_size_bytes() // (1024 * 1024),
        },
    }
