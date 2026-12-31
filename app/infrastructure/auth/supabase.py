from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import jwt
import structlog

from app.domain import AuthError, AuthProvider, AuthSession, AuthUser, TokenVerifier

logger = structlog.get_logger(__name__)

# Asymmetric only: tokens are verified with public keys, never a shared secret.
_ALGORITHMS = ("ES256", "RS256")
_JWKS_MIN_REFRESH_SECONDS = 60
_UNAVAILABLE = AuthError("Authentication service unavailable", 503)

# Supabase error_code -> (message for the client, status)
_ERRORS: dict[str, tuple[str, int]] = {
    "invalid_credentials": ("Invalid email or password", 401),
    "email_not_confirmed": ("Confirm your email before logging in", 403),
    "weak_password": ("The password is too weak", 400),
    "signup_disabled": ("Sign up is disabled", 403),
}


class SupabaseAuth(AuthProvider, TokenVerifier):
    """Supabase Auth over its REST API, and local verification of its tokens."""

    def __init__(
        self,
        url: str,
        publishable_key: str,
        audience: str = "authenticated",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = f"{url.rstrip('/')}/auth/v1"
        self._key = publishable_key
        self._audience = audience
        self._transport = transport
        self._keys: dict[str, jwt.PyJWK] = {}
        self._keys_fetched_at: float | None = None
        self._keys_lock = asyncio.Lock()

    # === account operations ===

    async def sign_up(self, email: str, password: str) -> AuthSession | None:
        body = await self._post(
            "/signup",
            json={"email": email, "password": password},
            fallback=("Could not register with those credentials", 400),
        )
        # With email confirmation on, Supabase returns a user and no tokens.
        return self._session(body) if "access_token" in body else None

    async def sign_in(self, email: str, password: str) -> AuthSession:
        body = await self._post(
            "/token",
            params={"grant_type": "password"},
            json={"email": email, "password": password},
            fallback=("Invalid email or password", 401),
        )
        return self._session(body)

    async def refresh(self, refresh_token: str) -> AuthSession:
        body = await self._post(
            "/token",
            params={"grant_type": "refresh_token"},
            json={"refresh_token": refresh_token},
            fallback=("Session expired, log in again", 401),
        )
        return self._session(body)

    async def sign_out(self, access_token: str) -> None:
        await self._post(
            "/logout",
            params={"scope": "local"},
            headers={"Authorization": f"Bearer {access_token}"},
            fallback=("Could not log out", 401),
        )

    async def _post(
        self,
        path: str,
        *,
        fallback: tuple[str, int],
        json: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        response = await self._request(
            "POST", path, json=json, params=params, headers=headers
        )
        if response.status_code == 429:
            raise AuthError("Too many attempts, try again later", 429)
        if response.status_code >= 500:
            raise _UNAVAILABLE
        if response.status_code >= 400:
            code = self._json(response).get("error_code")
            logger.info("auth_rejected", path=path, error_code=code)
            raise AuthError(*_ERRORS.get(str(code), fallback))
        return self._json(response)

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {"apikey": self._key, **(kwargs.pop("headers", None) or {})}
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, transport=self._transport, timeout=10
            ) as client:
                return await client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            logger.error("auth_service_error", error=str(exc))
            raise _UNAVAILABLE from exc

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    @staticmethod
    def _session(body: dict[str, Any]) -> AuthSession:
        user = body["user"]
        return AuthSession(
            access_token=body["access_token"],
            refresh_token=body["refresh_token"],
            expires_in=body["expires_in"],
            user=AuthUser(id=user["id"], email=user.get("email")),
        )

    # === token verification ===

    async def verify(self, access_token: str) -> AuthUser:
        invalid = AuthError("Invalid or expired token")
        try:
            key_id = jwt.get_unverified_header(access_token).get("kid")
        except jwt.PyJWTError as exc:
            raise invalid from exc
        key = await self._signing_key(str(key_id))
        if key is None or key.algorithm_name not in _ALGORITHMS:
            raise invalid
        try:
            claims = jwt.decode(
                access_token,
                key,
                algorithms=[key.algorithm_name],
                audience=self._audience,
                issuer=self._base_url,
                leeway=10,
                options={"require": ["exp", "sub", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise invalid from exc
        if claims.get("is_anonymous"):
            raise invalid
        return AuthUser(id=claims["sub"], email=claims.get("email"))

    async def _signing_key(self, key_id: str) -> jwt.PyJWK | None:
        async with self._keys_lock:
            # Refetch for unknown ids (key rotation), but not on every bad token.
            stale = (
                self._keys_fetched_at is None
                or time.monotonic() - self._keys_fetched_at > _JWKS_MIN_REFRESH_SECONDS
            )
            if key_id not in self._keys and stale:
                response = await self._request("GET", "/.well-known/jwks.json")
                if response.status_code != 200:
                    raise _UNAVAILABLE
                self._keys = {}
                for data in self._json(response).get("keys", []):
                    try:
                        self._keys[data["kid"]] = jwt.PyJWK(data)
                    except (KeyError, jwt.PyJWTError):
                        logger.warning("unsupported_signing_key")
                self._keys_fetched_at = time.monotonic()
            return self._keys.get(key_id)
