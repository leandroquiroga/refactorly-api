from __future__ import annotations

import hmac

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from app.api.dependencies import get_supabase_auth
from app.config import settings
from app.domain import AuthError, AuthUser
from app.infrastructure.auth.supabase import SupabaseAuth

# Owner of the reviews made with the API key, and of those stored before auth.
LOCAL_USER = AuthUser(id="local")

bearer_scheme = HTTPBearer(auto_error=False)
api_key_scheme = APIKeyHeader(name="X-API-Key", auto_error=False)


def unauthorized(message: str = "Authentication required") -> HTTPException:
    return HTTPException(401, detail=message, headers={"WWW-Authenticate": "Bearer"})


async def get_current_user(
    request: Request,
    api_key: str | None = Depends(api_key_scheme),
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    verifier: SupabaseAuth | None = Depends(get_supabase_auth),
) -> AuthUser:
    """Resolve the caller from X-API-Key or a Supabase access token."""
    if api_key is not None:
        expected = settings.API_KEY
        if not expected or not hmac.compare_digest(api_key.encode(), expected.encode()):
            raise unauthorized("Invalid API key")
        user = LOCAL_USER
    else:
        if bearer is None or verifier is None:
            raise unauthorized()
        try:
            user = await verifier.verify(bearer.credentials)
        except AuthError as exc:
            if exc.status_code != 401:
                raise HTTPException(exc.status_code, detail=str(exc))
            raise unauthorized(str(exc))

    # Read by the rate limiter, which runs after the dependencies.
    request.state.user_id = user.id
    return user
