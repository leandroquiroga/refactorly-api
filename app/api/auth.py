from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials

from app.api.dependencies import get_supabase_auth
from app.api.limiter import limiter
from app.api.schemas import Credentials, RefreshRequest, SignUpResponse
from app.api.security import bearer_scheme, get_current_user, unauthorized
from app.config import settings
from app.domain import (
    AuthError,
    AuthProvider,
    AuthSession,
    AuthUser,
)
from app.infrastructure.auth.supabase import SupabaseAuth

router = APIRouter(prefix="/api/auth", tags=["auth"])


def get_auth_provider(
    provider: SupabaseAuth | None = Depends(get_supabase_auth),
) -> AuthProvider:
    if provider is None:
        raise HTTPException(503, detail="Login is not configured: set SUPABASE_URL")
    return provider


def _http_error(exc: AuthError) -> HTTPException:
    return HTTPException(exc.status_code, detail=str(exc))


@router.post("/signup", response_model=SignUpResponse)
@limiter.limit(settings.AUTH_RATE_LIMIT)
async def sign_up(request: Request, body: Credentials, auth: AuthProvider = Depends(get_auth_provider)) -> SignUpResponse:
    """Create an account"""
    try:
        session = await auth.sign_up(body.email, body.password)
    except AuthError as exc:
        raise _http_error(exc)
    if session is None:
        return SignUpResponse(status="confirmation_required")
    return SignUpResponse(status="signed_in", session=session)


@router.post("/login", response_model=AuthSession)
@limiter.limit(settings.AUTH_RATE_LIMIT)
async def login(request: Request, body: Credentials, auth: AuthProvider = Depends(get_auth_provider)) -> AuthSession:
    """Exchange email and password for tokens"""
    try:
        return await auth.sign_in(body.email, body.password)
    except AuthError as exc:
        raise _http_error(exc)


@router.post("/refresh", response_model=AuthSession)
@limiter.limit(settings.HISTORY_RATE_LIMIT)
async def refresh(request: Request, body: RefreshRequest, auth: AuthProvider = Depends(get_auth_provider)) -> AuthSession:
    """Get new tokens with a refresh token"""
    try:
        return await auth.refresh(body.refresh_token)
    except AuthError as exc:
        raise _http_error(exc)


@router.post("/logout", status_code=204)
@limiter.limit(settings.HISTORY_RATE_LIMIT)
async def logout(
    request: Request,
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    auth: AuthProvider = Depends(get_auth_provider),
) -> Response:
    """Revoke the refresh token. The access token stays valid until it expires"""
    if bearer is None:
        raise unauthorized()
    try:
        await auth.sign_out(bearer.credentials)
    except AuthError as exc:
        raise _http_error(exc)
    return Response(status_code=204)


@router.get("/me", response_model=AuthUser)
@limiter.limit(settings.HISTORY_RATE_LIMIT)
async def me(request: Request, user: AuthUser = Depends(get_current_user)) -> AuthUser:
    """The authenticated user"""
    return user
