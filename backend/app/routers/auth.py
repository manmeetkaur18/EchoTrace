"""Authentication endpoints for signup, login, logout, and current session inspection."""

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.dependencies.auth import (
    SESSION_COOKIE_NAME,
    extract_session_token,
    get_current_user,
)
from app.services.auth_service import (
    SESSION_TTL_SECONDS,
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    login_user,
    revoke_session_token,
    signup_user,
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


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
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
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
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
