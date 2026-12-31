"""Authentication, and isolation between users. Supabase is simulated."""

from __future__ import annotations

import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app.config import settings
from app.infrastructure.auth.supabase import SupabaseAuth

ISSUER = "https://test.supabase.co/auth/v1"
PRIVATE_KEY = ec.generate_private_key(ec.SECP256R1())
JWK = {
    **json.loads(jwt.algorithms.ECAlgorithm.to_jwk(PRIVATE_KEY.public_key())),
    "kid": "k1",
    "alg": "ES256",
}


def token(user: str = "alice", *, key=PRIVATE_KEY, algorithm="ES256", kid="k1", **claims) -> str:
    payload = {
        "sub": user,
        "email": f"{user}@example.com",
        "aud": "authenticated",
        "iss": ISSUER,
        "exp": int(time.time()) + 3600,
        **claims,
    }
    return jwt.encode(payload, key, algorithm=algorithm, headers={"kid": kid})


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


class FakeSupabase:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.reply: tuple[int, dict] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("jwks.json"):
            return httpx.Response(200, json={"keys": [JWK]})
        if self.reply:
            return httpx.Response(self.reply[0], json=self.reply[1])
        if request.url.path.endswith("/logout"):
            return httpx.Response(204)
        return httpx.Response(
            200,
            json={
                "access_token": token(),
                "refresh_token": "refresh-1",
                "token_type": "bearer",
                "expires_in": 3600,
                "user": {"id": "alice", "email": "alice@example.com"},
            },
        )


@pytest.fixture
def supabase(client, monkeypatch) -> FakeSupabase:
    fake = FakeSupabase()
    auth = SupabaseAuth(
        url="https://test.supabase.co",
        publishable_key="sb_publishable_test",
        transport=httpx.MockTransport(fake.handler),
    )
    monkeypatch.setattr(client.app.state.resources, "auth", auth)
    client.headers.pop("X-API-Key")  # these tests choose their own credentials
    return fake


CREDENTIALS = {"email": "alice@example.com", "password": "a-long-password"}


# === who gets in ===


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/review"),
        ("get", "/api/review/history"),
        ("get", "/api/review/00000000-0000-0000-0000-000000000000"),
        ("delete", "/api/review/00000000-0000-0000-0000-000000000000"),
        ("get", "/api/auth/me"),
    ],
)
def test_routes_require_credentials(client, fake_llm, method, path):
    client.headers.pop("X-API-Key")

    response = client.request(method, path, json={"code": "x"} if method == "post" else None)

    assert response.status_code == 401
    assert fake_llm.calls == []


def test_wrong_api_key_is_rejected(client):
    response = client.get("/api/auth/me", headers={"X-API-Key": "wrong"})

    assert response.status_code == 401


def test_empty_api_key_setting_never_matches(client, monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", "")

    response = client.get("/api/auth/me", headers={"X-API-Key": ""})

    assert response.status_code == 401


def test_valid_token_identifies_the_user(client, supabase):
    response = client.get("/api/auth/me", headers=bearer(token()))

    assert response.json() == {"id": "alice", "email": "alice@example.com"}


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-jwt",
        token(exp=int(time.time()) - 60),
        token(iss="https://other.supabase.co/auth/v1"),
        token(aud="anon"),
        token(is_anonymous=True),
        token(kid="unknown"),
        token(key=ec.generate_private_key(ec.SECP256R1())),
        token(key="a-shared-secret-of-at-least-32-bytes!", algorithm="HS256"),
        token(key=None, algorithm="none"),
    ],
    ids=["garbage", "expired", "issuer", "audience", "anonymous", "kid",
         "signature", "hs256", "unsigned"],
)
def test_invalid_tokens_are_rejected(client, supabase, bad):
    assert client.get("/api/auth/me", headers=bearer(bad)).status_code == 401


def test_signing_keys_are_not_refetched_for_every_bad_token(client, supabase):
    for _ in range(5):
        client.get("/api/auth/me", headers=bearer(token(kid="unknown")))

    assert len(supabase.requests) == 1


# === each user sees only their reviews ===


def test_users_cannot_see_or_delete_each_others_reviews(client, supabase, fake_llm):
    alice, bob = bearer(token("alice")), bearer(token("bob"))
    client.post("/api/review", json={"code": "x = 1"}, headers=alice)
    [review] = client.get("/api/review/history", headers=alice).json()

    assert client.get("/api/review/history", headers=bob).json() == []
    assert client.get(f"/api/review/{review['id']}", headers=bob).status_code == 404
    assert client.delete(f"/api/review/{review['id']}", headers=bob).status_code == 404
    assert client.get(f"/api/review/{review['id']}", headers=alice).status_code == 200


def test_cache_is_not_shared_between_users(client, supabase, fake_llm):
    for user in ("alice", "bob"):
        headers = bearer(token(user))
        client.post("/api/review", json={"code": "x = 1"}, headers=headers)
        assert len(client.get("/api/review/history", headers=headers).json()) == 1

    assert len(fake_llm.calls) == 2


def test_deleted_review_does_not_come_back_from_cache(client, fake_llm):
    client.post("/api/review", json={"code": "x = 1"})
    [review] = client.get("/api/review/history").json()
    client.delete(f"/api/review/{review['id']}")

    client.post("/api/review", json={"code": "x = 1"})

    assert len(fake_llm.calls) == 2
    assert len(client.get("/api/review/history").json()) == 1


def test_history_is_paginated(client):
    for number in range(3):
        client.post("/api/review", json={"code": f"x = {number}"})

    page = client.get("/api/review/history", params={"limit": 2, "offset": 2}).json()

    assert [review["original_code"] for review in page] == ["x = 0"]
    assert client.get("/api/review/history", params={"limit": 101}).status_code == 422


def test_user_id_is_not_exposed(client):
    client.post("/api/review", json={"code": "x = 1"})

    assert "user_id" not in client.get("/api/review/history").json()[0]


# === account endpoints ===


def test_login_returns_tokens_usable_on_the_api(client, supabase):
    session = client.post("/api/auth/login", json=CREDENTIALS).json()

    request = supabase.requests[0]
    assert request.url.path == "/auth/v1/token"
    assert request.url.params["grant_type"] == "password"
    assert request.headers["apikey"] == "sb_publishable_test"
    assert session["refresh_token"] == "refresh-1"
    me = client.get("/api/auth/me", headers=bearer(session["access_token"]))
    assert me.status_code == 200


def test_signup_with_and_without_email_confirmation(client, supabase):
    signed_in = client.post("/api/auth/signup", json=CREDENTIALS).json()
    supabase.reply = (200, {"id": "alice", "email": "alice@example.com"})
    pending = client.post("/api/auth/signup", json=CREDENTIALS).json()

    assert signed_in["status"] == "signed_in"
    assert pending == {"status": "confirmation_required", "session": None}


@pytest.mark.parametrize(
    ("reply", "status", "message"),
    [
        ((400, {"error_code": "invalid_credentials"}), 401, "Invalid email or password"),
        ((400, {"error_code": "email_not_confirmed"}), 403, "Confirm your email"),
        ((429, {"msg": "slow down"}), 429, "Too many attempts"),
        ((500, {"msg": "internal detail"}), 503, "unavailable"),
    ],
)
def test_login_errors_are_translated(client, supabase, reply, status, message):
    supabase.reply = reply

    response = client.post("/api/auth/login", json=CREDENTIALS)

    assert response.status_code == status
    assert message in response.json()["detail"]
    assert "internal detail" not in response.text


def test_refresh_and_logout(client, supabase):
    refreshed = client.post("/api/auth/refresh", json={"refresh_token": "refresh-1"})
    logout = client.post("/api/auth/logout", headers=bearer(token()))

    assert refreshed.status_code == 200
    assert logout.status_code == 204
    assert supabase.requests[-1].headers["authorization"].startswith("Bearer ")


def test_weak_input_is_rejected_before_reaching_supabase(client, supabase):
    response = client.post("/api/auth/signup", json={"email": "no", "password": "short"})

    assert response.status_code == 422
    assert supabase.requests == []


def test_login_without_supabase_returns_503(client, monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_URL", "")

    assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 503


def test_tokens_are_not_cacheable(client, supabase):
    response = client.post("/api/auth/login", json=CREDENTIALS)

    assert response.headers["cache-control"] == "no-store"
