from __future__ import annotations

from uuid import uuid4


def test_review_streams_and_is_saved(client, fake_llm):
    response = client.post("/api/review", json={"code": "x = 1"})

    assert response.status_code == 200
    assert "event: chunk" in response.text
    assert "event: done" in response.text

    [review] = client.get("/api/review/history").json()
    assert review["provider"] == "gemini"
    assert review["model"] == "gemini-3.5-flash-lite"
    assert review["explanation"] == "### [ISSUE-1] L1 · blocking · Bad name\nwhy"
    assert review["annotated_code"] == "x = 1  // [ISSUE-1] Bad name"
    assert client.get(f"/api/review/{review['id']}").json() == review


def test_identical_request_is_served_from_cache(client, fake_llm):
    client.post("/api/review", json={"code": "x = 1"})
    client.post("/api/review", json={"code": "x = 1"})

    assert len(fake_llm.calls) == 1


def test_content_blocks_are_reduced_to_text(client, fake_llm):
    """Gemini 3+ returns a list of blocks instead of a string."""
    fake_llm.chunks = [[{"type": "text", "text": "hola", "extras": {"signature": "s"}}]]

    client.post("/api/review", json={"code": "x = 1"})

    [review] = client.get("/api/review/history").json()
    assert review["explanation"] == "hola"


def test_delete_review(client):
    client.post("/api/review", json={"code": "x = 1"})
    [review] = client.get("/api/review/history").json()

    assert client.delete(f"/api/review/{review['id']}").status_code == 200
    assert client.get(f"/api/review/{review['id']}").status_code == 404
    assert client.delete(f"/api/review/{uuid4()}").status_code == 404


def test_blank_code_is_rejected(client):
    assert client.post("/api/review", json={"code": "   "}).status_code == 422


def test_large_body_is_rejected(client):
    response = client.post("/api/review", json={"code": "a" * 200_000})

    assert response.status_code == 413


def test_security_headers(client):
    headers = client.get("/api/review/history").headers

    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
