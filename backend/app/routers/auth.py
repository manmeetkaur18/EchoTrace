"""Authentication endpoints for signup, login, logout, and current session inspection."""

import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.dependencies.auth import (
    SESSION_COOKIE_NAME,
    extract_session_token,
    get_current_user,
)
from app.services.auth_service import (
    RESET_TOKEN_TTL_SECONDS,
    SESSION_TTL_SECONDS,
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    InvalidResetTokenError,
    change_user_password,
    create_password_reset_token,
    get_active_session_count,
    login_user,
    normalize_email,
    reset_password_with_token,
    revoke_other_sessions,
    revoke_session_token,
    signup_user,
    update_user_profile,
    verify_password_reset_token,
)
from app.services.email_service import send_password_reset_email
from app.services.registry_service import is_production_env
from app.services.youtube_oauth_service import (
    build_youtube_authorize_url,
    disconnect_youtube_oauth,
    exchange_youtube_oauth_callback,
    get_youtube_oauth_status,
    resolve_frontend_redirect_url,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


class SignupRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., max_length=254)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class UserProfileResponse(BaseModel):
    id: str
    name: str
    email: str
    created_at: float


class AuthSessionResponse(BaseModel):
    user: UserProfileResponse
    access_token: str
    token_type: str = "bearer"
    expires_at: float


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., max_length=254)


class ForgotPasswordResponse(BaseModel):
    success: bool = True
    message: str
    dev_reset_url: Optional[str] = None


class VerifyResetTokenResponse(BaseModel):
    valid: bool
    expires_at: float


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=128)


class ResetPasswordResponse(BaseModel):
    success: bool
    message: str


class UpdateProfileRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class SessionSummaryResponse(BaseModel):
    active_sessions: int


class LogoutOthersResponse(BaseModel):
    success: bool
    revoked_count: int
    active_sessions: int


_GENERIC_FORGOT_PASSWORD_MSG = (
    "If an account exists with this email, you will receive password reset instructions."
)

_rate_limit_lock = threading.Lock()
_rate_limit_buckets: Dict[str, List[float]] = {}


def reset_auth_rate_limiters() -> None:
    """Clear in-memory rate-limit buckets (used by isolated unit tests)."""
    with _rate_limit_lock:
        _rate_limit_buckets.clear()


def _enforce_rate_limit(key: str, max_requests: int, window_seconds: int) -> None:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _rate_limit_lock:
        timestamps = [ts for ts in _rate_limit_buckets.get(key, []) if ts > cutoff]
        if len(timestamps) >= max_requests:
            _rate_limit_buckets[key] = timestamps
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many password reset requests. Please try again later.",
            )
        timestamps.append(now)
        _rate_limit_buckets[key] = timestamps


def _get_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _cookie_security_kwargs() -> Dict[str, Any]:
    is_prod = is_production_env()

    secure_raw = os.getenv("COOKIE_SECURE", "").strip().lower()
    if secure_raw in ("1", "true", "yes"):
        secure = True
    elif secure_raw in ("0", "false", "no"):
        secure = False
    else:
        secure = is_prod

    samesite_raw = os.getenv("COOKIE_SAMESITE", "").strip().lower()
    if samesite_raw in ("lax", "strict", "none"):
        samesite = samesite_raw
    else:
        samesite = "none" if is_prod else "lax"

    return {"secure": secure, "samesite": samesite}


def _set_session_cookie(response: Response, token: str) -> None:
    sec = _cookie_security_kwargs()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite=sec["samesite"],
        secure=sec["secure"],
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    sec = _cookie_security_kwargs()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        samesite=sec["samesite"],
        secure=sec["secure"],
    )


@router.post(
    "/signup",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new user account",
)
def signup_endpoint(payload: SignupRequest, response: Response) -> AuthSessionResponse:
    try:
        session = signup_user(
            name=payload.name,
            email=payload.email,
            password=payload.password,
        )
    except EmailAlreadyExistsError as dup_err:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(dup_err),
        )
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err),
        )

    _set_session_cookie(response, session["access_token"])
    return AuthSessionResponse(**session)


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate and start a session",
)
def login_endpoint(payload: LoginRequest, response: Response) -> AuthSessionResponse:
    try:
        session = login_user(
            email=payload.email,
            password=payload.password,
        )
    except InvalidCredentialsError as auth_err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(auth_err),
            headers={"WWW-Authenticate": "Bearer"},
        )

    _set_session_cookie(response, session["access_token"])
    return AuthSessionResponse(**session)


@router.post(
    "/logout",
    status_code=status.HTTP_200_OK,
    summary="Revoke current session and clear session cookie",
)
def logout_endpoint(request: Request, response: Response) -> Dict[str, Any]:
    token = extract_session_token(request)
    if token:
        revoke_session_token(token)
    _clear_session_cookie(response)
    return {"success": True, "message": "Logged out successfully."}


@router.get(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Return currently authenticated user profile",
)
def me_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> UserProfileResponse:
    return UserProfileResponse(**current_user)


@router.patch(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Update currently authenticated user profile name",
)
def update_me_endpoint(
    payload: UpdateProfileRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> UserProfileResponse:
    try:
        updated = update_user_profile(user_id=current_user["id"], name=payload.name)
        return UserProfileResponse(**updated)
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err),
        )
    except InvalidCredentialsError as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(err),
        )


@router.post(
    "/change-password",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_200_OK,
    summary="Change authenticated user's password and refresh session",
)
def change_password_endpoint(
    payload: ChangePasswordRequest,
    response: Response,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> AuthSessionResponse:
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from your current password.",
        )
    try:
        session = change_user_password(
            user_id=current_user["id"],
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except InvalidCredentialsError as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(err),
        )
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err),
        )

    _set_session_cookie(response, session["access_token"])
    return AuthSessionResponse(**session)


@router.get(
    "/sessions/summary",
    response_model=SessionSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Return active session count for the authenticated user",
)
def session_summary_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> SessionSummaryResponse:
    count = get_active_session_count(current_user["id"])
    return SessionSummaryResponse(active_sessions=count)


@router.post(
    "/logout-other-sessions",
    response_model=LogoutOthersResponse,
    status_code=status.HTTP_200_OK,
    summary="Sign out all other active sessions except the current one",
)
def logout_other_sessions_endpoint(
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> LogoutOthersResponse:
    token = extract_session_token(request)
    revoked = revoke_other_sessions(current_user["id"], token)
    remaining = get_active_session_count(current_user["id"])
    return LogoutOthersResponse(
        success=True,
        revoked_count=revoked,
        active_sessions=remaining,
    )


def _safe_deliver_reset_email(
    to_email: str,
    recipient_name: str,
    raw_token: str,
    expires_minutes: int,
) -> None:
    try:
        send_password_reset_email(
            to_email=to_email,
            recipient_name=recipient_name,
            raw_token=raw_token,
            expires_minutes=expires_minutes,
        )
    except Exception:
        logger.exception("Password reset email delivery failed")


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordResponse,
    status_code=status.HTTP_200_OK,
    summary="Request password reset instructions",
)
def forgot_password_endpoint(
    payload: ForgotPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> ForgotPasswordResponse:
    try:
        clean_email = normalize_email(payload.email)
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err),
        )

    client_ip = _get_client_ip(request)
    _enforce_rate_limit(f"forgot_ip:{client_ip}", max_requests=10, window_seconds=900)
    _enforce_rate_limit(f"forgot_email:{clean_email}", max_requests=5, window_seconds=900)

    dev_reset_url: Optional[str] = None
    token_info = create_password_reset_token(clean_email)
    if token_info is not None:
        expires_minutes = max(1, RESET_TOKEN_TTL_SECONDS // 60)
        has_provider = bool(os.getenv("RESEND_API_KEY", "").strip() or os.getenv("SMTP_HOST", "").strip())
        is_dev_preview = (
            os.getenv("ECHOTRACE_ENV", "development").strip().lower() != "production"
            and os.getenv("ALLOW_DEV_RESET_PREVIEW", "false").strip().lower() in ("1", "true", "yes")
            and not has_provider
        )
        if is_dev_preview:
            try:
                delivery = send_password_reset_email(
                    to_email=token_info["email"],
                    recipient_name=token_info["name"],
                    raw_token=token_info["raw_token"],
                    expires_minutes=expires_minutes,
                )
                dev_reset_url = delivery.get("dev_reset_url")
            except Exception:
                logger.exception("Password reset email delivery failed")
        else:
            background_tasks.add_task(
                _safe_deliver_reset_email,
                token_info["email"],
                token_info["name"],
                token_info["raw_token"],
                expires_minutes,
            )

    return ForgotPasswordResponse(
        success=True,
        message=_GENERIC_FORGOT_PASSWORD_MSG,
        dev_reset_url=dev_reset_url,
    )


@router.get(
    "/verify-reset-token",
    response_model=VerifyResetTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Validate a password reset token before showing the reset form",
)
def verify_reset_token_endpoint(
    request: Request,
    token: str = Query(..., min_length=1, max_length=256),
) -> VerifyResetTokenResponse:
    client_ip = _get_client_ip(request)
    _enforce_rate_limit(f"verify_reset_ip:{client_ip}", max_requests=25, window_seconds=900)

    try:
        result = verify_password_reset_token(token)
        return VerifyResetTokenResponse(**result)
    except InvalidResetTokenError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(err),
        )


@router.post(
    "/reset-password",
    response_model=ResetPasswordResponse,
    status_code=status.HTTP_200_OK,
    summary="Reset password using a single-use reset token",
)
def reset_password_endpoint(
    payload: ResetPasswordRequest,
    request: Request,
    response: Response,
) -> ResetPasswordResponse:
    client_ip = _get_client_ip(request)
    _enforce_rate_limit(f"reset_submit_ip:{client_ip}", max_requests=15, window_seconds=900)

    try:
        result = reset_password_with_token(
            raw_token=payload.token,
            new_password=payload.new_password,
        )
    except InvalidResetTokenError as tok_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(tok_err),
        )
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err),
        )

    _clear_session_cookie(response)
    return ResetPasswordResponse(**result)


# ---------------------------------------------------------
# Optional Google OAuth 2.0 (YouTube Owner Captions)
# ---------------------------------------------------------
@router.get(
    "/youtube/status",
    status_code=status.HTTP_200_OK,
    summary="Check whether Google OAuth for owned YouTube captions is configured and connected",
)
def youtube_oauth_status_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return get_youtube_oauth_status(current_user["id"])


@router.get(
    "/youtube/authorize",
    status_code=status.HTTP_200_OK,
    summary="Generate Google OAuth 2.0 consent URL for YouTube Captions API (owned videos)",
)
def youtube_oauth_authorize_endpoint(
    next_path: str = Query("/settings"),
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, str]:
    try:
        authorize_url = build_youtube_authorize_url(
            user_id=current_user["id"],
            next_path=next_path,
        )
        return {"authorize_url": authorize_url}
    except RuntimeError as cfg_err:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(cfg_err),
        )


@router.get(
    "/youtube/callback",
    summary="Server-side Google OAuth 2.0 callback for YouTube Captions API",
    include_in_schema=False,
)
def youtube_oauth_callback_endpoint(
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
):
    if error:
        target = resolve_frontend_redirect_url("/settings", {"youtube_oauth": "error", "reason": str(error)[:120]})
        return RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)

    if not code or not state:
        target = resolve_frontend_redirect_url("/settings", {"youtube_oauth": "error", "reason": "missing_code"})
        return RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)

    try:
        res = exchange_youtube_oauth_callback(code=code, state=state)
        params: Dict[str, str] = {"youtube_oauth": "connected"}
        if res.get("channel_title"):
            params["channel"] = str(res["channel_title"])[:80]
        target = resolve_frontend_redirect_url(res.get("next_path") or "/settings", params)
        return RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)
    except Exception as exc:
        logger.warning("YouTube OAuth callback failed cleanly: %s", exc)
        target = resolve_frontend_redirect_url("/settings", {"youtube_oauth": "error", "reason": "authorization_failed"})
        return RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)


@router.post(
    "/youtube/disconnect",
    status_code=status.HTTP_200_OK,
    summary="Disconnect stored Google OAuth YouTube caption credentials for this user",
)
def youtube_oauth_disconnect_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    disconnected = disconnect_youtube_oauth(current_user["id"])
    return {"success": True, "disconnected": disconnected}
