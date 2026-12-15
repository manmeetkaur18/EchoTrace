"""
Server-side Google OAuth 2.0 integration for official YouTube Data API v3 Captions.

Stores OAuth access/refresh tokens strictly in backend SQLite (`youtube_oauth_connections`),
never exposing client secrets or refresh tokens to the browser. Supports only videos owned
or managed by the authenticated Google account (`youtube.force-ssl` scope).
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import quote, urlencode, urlparse

import httpx

from app.services.auth_service import _get_stream_signing_secret, init_auth_tables
from app.services.registry_service import get_db_connection

logger = logging.getLogger(__name__)

YOUTUBE_CAPTIONS_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
OAUTH_STATE_TTL_SECONDS = 600


def get_google_oauth_config() -> Dict[str, str]:
    """Reads backend-only Google OAuth credentials cleanly from environment variables."""
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "").strip()
    if not redirect_uri:
        render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
        if render_url:
            redirect_uri = f"{render_url}/api/auth/youtube/callback"
        else:
            redirect_uri = "http://localhost:8000/api/auth/youtube/callback"
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
    }


def is_google_youtube_oauth_configured() -> bool:
    cfg = get_google_oauth_config()
    return bool(cfg["client_id"] and cfg["client_secret"])


def init_youtube_oauth_table(db_path: Optional[Union[str, Path]] = None) -> None:
    """Creates `youtube_oauth_connections` table idempotently inside SQLite registry DB."""
    init_auth_tables(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS youtube_oauth_connections (
                    user_id TEXT PRIMARY KEY,
                    access_token TEXT NOT NULL,
                    refresh_token TEXT,
                    scope TEXT,
                    expires_at REAL,
                    channel_id TEXT,
                    channel_title TEXT,
                    updated_at REAL NOT NULL
                );
                """
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def _sanitize_next_path(raw_next: Optional[str]) -> str:
    candidate = (raw_next or "/settings").strip()
    if not candidate.startswith("/") or candidate.startswith("//"):
        return "/settings"
    return candidate


def _create_signed_oauth_state(
    user_id: str,
    next_path: str = "/settings",
    db_path: Optional[Union[str, Path]] = None,
) -> str:
    payload = {
        "uid": str(user_id),
        "nonce": secrets.token_urlsafe(12),
        "exp": int(time.time()) + OAUTH_STATE_TTL_SECONDS,
        "next": _sanitize_next_path(next_path),
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    secret = _get_stream_signing_secret(db_path=db_path)
    sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def _verify_signed_oauth_state(
    state: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    if not state or "." not in state:
        return None
    encoded, provided_sig = state.split(".", 1)
    if not encoded or not provided_sig:
        return None
    secret = _get_stream_signing_secret(db_path=db_path)
    expected_sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, provided_sig):
        return None
    try:
        padded = encoded + ("=" * ((4 - len(encoded) % 4) % 4))
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(data.get("exp") or 0) < int(time.time()):
            return None
        if not str(data.get("uid") or "").strip():
            return None
        return data
    except Exception:
        return None


def build_youtube_authorize_url(
    user_id: str,
    next_path: str = "/settings",
    db_path: Optional[Union[str, Path]] = None,
) -> str:
    """Builds the Google OAuth 2.0 consent URL requesting `youtube.force-ssl` permissions."""
    cfg = get_google_oauth_config()
    if not cfg["client_id"] or not cfg["client_secret"]:
        raise RuntimeError(
            "Google OAuth credentials (GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET) are not configured on the backend."
        )
    state = _create_signed_oauth_state(user_id=user_id, next_path=next_path, db_path=db_path)
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"],
        "response_type": "code",
        "scope": YOUTUBE_CAPTIONS_SCOPE,
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def resolve_frontend_redirect_url(next_path: str = "/settings", query_params: Optional[Dict[str, str]] = None) -> str:
    base = (os.getenv("FRONTEND_BASE_URL", "http://localhost:5174") or "http://localhost:5174").strip().rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        base = "http://localhost:5174"
    safe_next = _sanitize_next_path(next_path)
    target = f"{base}{safe_next}"
    if query_params:
        sep = "&" if "?" in target else "?"
        target = f"{target}{sep}{urlencode(query_params)}"
    return target


def upsert_youtube_oauth_connection(
    user_id: str,
    access_token: str,
    refresh_token: Optional[str] = None,
    scope: Optional[str] = None,
    expires_at: Optional[float] = None,
    channel_id: Optional[str] = None,
    channel_title: Optional[str] = None,
    db_path: Optional[Union[str, Path]] = None,
) -> None:
    init_youtube_oauth_table(db_path)
    now = time.time()
    with get_db_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT refresh_token, channel_id, channel_title, scope FROM youtube_oauth_connections WHERE user_id = ?;",
            (user_id,),
        ).fetchone()
        effective_refresh = refresh_token if refresh_token else (existing["refresh_token"] if existing else None)
        effective_cid = channel_id if channel_id is not None else (existing["channel_id"] if existing else None)
        effective_ctitle = channel_title if channel_title is not None else (existing["channel_title"] if existing else None)
        effective_scope = scope if scope is not None else (existing["scope"] if existing else None)

        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO youtube_oauth_connections (
                    user_id, access_token, refresh_token, scope, expires_at, channel_id, channel_title, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    access_token = excluded.access_token,
                    refresh_token = excluded.refresh_token,
                    scope = excluded.scope,
                    expires_at = excluded.expires_at,
                    channel_id = excluded.channel_id,
                    channel_title = excluded.channel_title,
                    updated_at = excluded.updated_at;
                """,
                (
                    user_id,
                    access_token,
                    effective_refresh,
                    effective_scope,
                    expires_at,
                    effective_cid,
                    effective_ctitle,
                    now,
                ),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def get_youtube_oauth_status(
    user_id: Optional[str],
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Returns safe non-secret OAuth status metadata for the frontend."""
    configured = is_google_youtube_oauth_configured()
    env_fallback = bool(os.getenv("YOUTUBE_OAUTH_ACCESS_TOKEN", "").strip())
    if not user_id:
        return {
            "oauth_configured": configured,
            "connected": False,
            "env_token_configured": env_fallback,
            "channel_id": None,
            "channel_title": None,
            "scope": None,
            "expires_at": None,
        }

    init_youtube_oauth_table(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT scope, expires_at, channel_id, channel_title, refresh_token, access_token FROM youtube_oauth_connections WHERE user_id = ?;",
            (user_id,),
        ).fetchone()

    if row is None or not (row["access_token"] or row["refresh_token"]):
        return {
            "oauth_configured": configured,
            "connected": False,
            "env_token_configured": env_fallback,
            "channel_id": None,
            "channel_title": None,
            "scope": None,
            "expires_at": None,
        }

    return {
        "oauth_configured": configured,
        "connected": True,
        "env_token_configured": env_fallback,
        "channel_id": row["channel_id"],
        "channel_title": row["channel_title"],
        "scope": row["scope"],
        "expires_at": float(row["expires_at"]) if row["expires_at"] is not None else None,
    }


def disconnect_youtube_oauth(
    user_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    init_youtube_oauth_table(db_path)
    token_to_revoke: Optional[str] = None
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT refresh_token, access_token FROM youtube_oauth_connections WHERE user_id = ?;",
            (user_id,),
        ).fetchone()
        if row is not None:
            token_to_revoke = row["refresh_token"] or row["access_token"]
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cur = conn.execute("DELETE FROM youtube_oauth_connections WHERE user_id = ?;", (user_id,))
            deleted = (cur.rowcount or 0) > 0
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    if token_to_revoke:
        try:
            with httpx.Client(trust_env=False, timeout=5.0) as client:
                client.post(GOOGLE_REVOKE_URL, params={"token": token_to_revoke})
        except Exception:
            pass
    return deleted


def _fetch_authenticated_channel_summary(access_token: str) -> Tuple[Optional[str], Optional[str]]:
    try:
        with httpx.Client(trust_env=False, timeout=8.0) as client:
            resp = client.get(
                f"{YOUTUBE_API_BASE}/channels",
                params={"part": "id,snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            if resp.status_code == 200:
                items = (resp.json() or {}).get("items") or []
                if items:
                    first = items[0]
                    cid = str(first.get("id") or "").strip() or None
                    title = str((first.get("snippet") or {}).get("title") or "").strip() or None
                    return cid, title
    except Exception:
        pass
    return None, None


def exchange_youtube_oauth_callback(
    code: str,
    state: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Validates signed state, exchanges authorization code strictly on the backend,
    discovers the connected Google/YouTube channel, and stores tokens in SQLite.
    """
    state_data = _verify_signed_oauth_state(state, db_path=db_path)
    if state_data is None:
        raise ValueError("Invalid or expired Google OAuth state. Please start connecting again from Settings.")

    cfg = get_google_oauth_config()
    if not cfg["client_id"] or not cfg["client_secret"]:
        raise RuntimeError("Google OAuth credentials are not configured on the backend.")

    with httpx.Client(trust_env=False, timeout=15.0) as client:
        resp = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": cfg["redirect_uri"],
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )

    if resp.status_code != 200:
        logger.warning("Google OAuth token exchange failed (HTTP %s).", resp.status_code)
        raise ValueError("Could not complete Google authorization. Please try connecting again.")

    tok_payload = resp.json() or {}
    access_token = str(tok_payload.get("access_token") or "").strip()
    if not access_token:
        raise ValueError("Google authorization did not return an access token.")

    refresh_token = str(tok_payload.get("refresh_token") or "").strip() or None
    scope = str(tok_payload.get("scope") or "").strip() or None
    expires_in = tok_payload.get("expires_in")
    expires_at = time.time() + float(expires_in) if isinstance(expires_in, (int, float)) else None

    channel_id, channel_title = _fetch_authenticated_channel_summary(access_token)
    upsert_youtube_oauth_connection(
        user_id=str(state_data["uid"]),
        access_token=access_token,
        refresh_token=refresh_token,
        scope=scope,
        expires_at=expires_at,
        channel_id=channel_id,
        channel_title=channel_title,
        db_path=db_path,
    )
    return {
        "user_id": str(state_data["uid"]),
        "next_path": _sanitize_next_path(state_data.get("next")),
        "channel_id": channel_id,
        "channel_title": channel_title,
    }


def get_valid_youtube_oauth_token(
    user_id: Optional[str],
    force_refresh: bool = False,
    db_path: Optional[Union[str, Path]] = None,
) -> Optional[str]:
    """
    Returns a valid YouTube OAuth access token for `user_id` strictly server-side,
    refreshing via Google OAuth `refresh_token` if expired. Never exposed to the browser.
    """
    if not user_id:
        return None
    init_youtube_oauth_table(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT access_token, refresh_token, expires_at FROM youtube_oauth_connections WHERE user_id = ?;",
            (user_id,),
        ).fetchone()
    if row is None:
        return None

    access_token = str(row["access_token"] or "").strip()
    refresh_token = str(row["refresh_token"] or "").strip() or None
    expires_at = float(row["expires_at"]) if row["expires_at"] is not None else None

    if not force_refresh and access_token and (expires_at is None or expires_at > time.time() + 60.0):
        return access_token

    if not refresh_token:
        return None if force_refresh else (access_token or None)

    cfg = get_google_oauth_config()
    if not cfg["client_id"] or not cfg["client_secret"]:
        return access_token or None

    try:
        with httpx.Client(trust_env=False, timeout=12.0) as client:
            resp = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": cfg["client_id"],
                    "client_secret": cfg["client_secret"],
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
                headers={"Accept": "application/json"},
            )
    except Exception as exc:
        logger.warning("Google OAuth refresh failed for user '%s': %s", user_id, type(exc).__name__)
        return None

    if resp.status_code != 200:
        logger.info("Google OAuth refresh rejected (HTTP %s) for user '%s'.", resp.status_code, user_id)
        if resp.status_code in (400, 401):
            disconnect_youtube_oauth(user_id, db_path=db_path)
        return None

    refreshed = resp.json() or {}
    new_access = str(refreshed.get("access_token") or "").strip()
    if not new_access:
        return None
    new_refresh = str(refreshed.get("refresh_token") or "").strip() or refresh_token
    new_scope = str(refreshed.get("scope") or "").strip() or None
    exp_in = refreshed.get("expires_in")
    new_exp = time.time() + float(exp_in) if isinstance(exp_in, (int, float)) else None
    upsert_youtube_oauth_connection(
        user_id=user_id,
        access_token=new_access,
        refresh_token=new_refresh,
        scope=new_scope,
        expires_at=new_exp,
        db_path=db_path,
    )
    return new_access
