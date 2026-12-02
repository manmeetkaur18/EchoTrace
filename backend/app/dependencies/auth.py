"""FastAPI dependencies for extracting and validating user sessions."""

from typing import Any, Dict, Optional

from fastapi import HTTPException, Request, status

from app.services.auth_service import get_user_by_session_token
from app.services.media_service import get_recording_meta, validate_recording_id

SESSION_COOKIE_NAME = "echotrace_session"


def extract_session_token(request: Request) -> Optional[str]:
    """
    Extract session token from either `Authorization: Bearer <token>` header
    or the HttpOnly session cookie.
    """
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token

    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token and cookie_token.strip():
        return cookie_token.strip()

    return None


def get_optional_current_user(request: Request) -> Optional[Dict[str, Any]]:
    """Return the authenticated user dict if a valid session exists, else None."""
    token = extract_session_token(request)
    if not token:
        return None
    return get_user_by_session_token(token)


def get_current_user(request: Request) -> Dict[str, Any]:
    """
    Reusable FastAPI dependency requiring an authenticated user session.
    Raises HTTP 401 when unauthenticated or when session is expired/revoked.
    """
    user = get_optional_current_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_owned_recording(recording_id: str, user_id: str) -> Dict[str, Any]:
    """
    Validate recording_id, ensure the recording exists, and verify ownership
    by `user_id`. Maps invalid IDs -> 400, missing -> 404, wrong owner -> 403.
    """
    try:
        clean_id = validate_recording_id(recording_id)
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(val_err))

    meta = get_recording_meta(clean_id)
    if meta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording '{clean_id}' not found.",
        )

    if meta.get("owner_user_id") != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this recording.",
        )

    return meta
