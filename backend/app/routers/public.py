"""Public overview and demo Showcase endpoints (strictly no private user data)."""

from typing import Any, Dict, List

from fastapi import APIRouter

router = APIRouter(prefix="/api/public", tags=["Public"])

PUBLIC_PRODUCT_OVERVIEW: Dict[str, Any] = {
    "product_name": "EchoTrace",
    "tagline": "Evidence-grounded multimedia transcription, sequential RAG search, and timestamped citations.",
    "is_demo": True,
    "public_capabilities": {
        "supported_formats": ["MP4", "WebM", "MP3", "WAV", "M4A", "FLAC", "OGG"],
        "supported_sources": ["Direct Media Upload", "YouTube / Video URLs", "Podcast RSS Feeds"],
        "pipeline_stages": 4,
        "retrieval_mode": "Timestamp-Aligned Sequential RAG",
    },
    "features": [
        {
            "id": "transcription",
            "title": "Timestamped Transcription",
            "description": "Automatic audio extraction, multi-segment processing, and millisecond-aligned transcript indexing.",
        },
        {
            "id": "sequential-rag",
            "title": "Contextual & Sequential AI Q&A",
            "description": "Ask what happened before or right after key moments with grounded citations and abstention checks.",
        },
        {
            "id": "workspace",
            "title": "Side-by-Side Research Workspace",
            "description": "Watch media alongside synced transcripts, 10s skip controls, and persistent recording-specific Q&A history.",
        },
        {
            "id": "isolation",
            "title": "Private User Workspaces",
            "description": "Recordings, transcripts, vector searches, and Q&A histories are strictly isolated per authenticated account.",
        },
    ],
    "demo_recording": {
        "id": "demo-showcase-01",
        "is_demo": True,
        "title": "Demo: Designing Reliable AI Search Pipelines (Sample Preview)",
        "media_type": "video",
        "duration_label": "06:42",
        "sample_transcript": [
            {
                "timestamp": "00:14",
                "text": "Welcome everyone. Today we break down why naive vector search drops chronological context in long recordings.",
            },
            {
                "timestamp": "00:48",
                "text": "When we anchor transcript chunks with exact start and end timestamps, users can verify every AI claim directly in the player.",
            },
            {
                "timestamp": "01:26",
                "text": "Immediately after indexing embeddings, pairing adjacent segments lets the assistant answer follow-up sequence questions reliably.",
            },
        ],
        "sample_qa": {
            "question": "Why does EchoTrace pair adjacent transcript chunks?",
            "answer": "Pairing adjacent chronological segments allows the assistant to preserve sequence context right before and after matched topics while keeping citations verifiable.",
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
    return PUBLIC_PRODUCT_OVERVIEW
