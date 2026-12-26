import asyncio

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app.core import limits
from app.core.config import load_secret_key
from app.core.limits import LoginLimiter
from app.main import app
from app.services import llm_provider

client = TestClient(app, base_url="https://testserver")
OLD_DEFAULT_KEY = "research-reader-secret-key-super-secure-change-in-prod-2026"
PRIVATE_URL = "http://169.254.169.254/latest"


@pytest.fixture
def requested_urls(monkeypatch):
    """Record every outgoing request instead of sending it."""
    urls = []

    async def fake_send(self, request, **kwargs):
        urls.append(str(request.url))
        return httpx.Response(200, json={"models": [], "message": {"content": "hi"}}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)
    return urls


@pytest.mark.parametrize(
    "value", [None, "", "short", OLD_DEFAULT_KEY, "change-this-in-production-to-a-random-secret"]
)
def test_prod_refuses_a_missing_or_published_key(value):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        load_secret_key(value, is_local=False)


def test_local_mode_makes_a_random_key_but_refuses_a_published_one():
    assert load_secret_key(None, is_local=True) != load_secret_key(None, is_local=True)
    with pytest.raises(RuntimeError):
        load_secret_key(OLD_DEFAULT_KEY, is_local=True)


def test_token_signed_with_the_old_default_key_is_rejected():
    user = client.post(
        "/api/auth/signup",
        json={"email": "forge@test.com", "username": "Forge", "password": "password123"},
    ).json()["user"]
    forged = jwt.encode({"sub": user["id"]}, OLD_DEFAULT_KEY, algorithm="HS256")
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401


def test_ai_endpoints_refuse_an_unapproved_ollama_address(requested_urls):
    token = client.post(
        "/api/auth/signup",
        json={"email": "ssrf@test.com", "username": "Ssrf", "password": "password123"},
    ).cookies["reader_session"]
    headers = {
        "Authorization": f"Bearer {token}",
        "X-AI-Provider": "ollama",
        "X-Ollama-Url": PRIVATE_URL,
    }
    body = {"provider": "ollama", "ollama_url": PRIVATE_URL}

    client.get("/api/ai/providers", headers=headers)
    assert client.post("/api/ai/test-connection", json=body).json()["success"] is False
    client.post("/api/ai/fetch-models", json=body)
    client.post("/api/ai/deep-dive", json={"selected_text": "attention"}, headers=headers)
    client.post("/api/ai/chat", json={"question": "What is this?"}, headers=headers)
    assert requested_urls == []


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434@evil.test",
        "http://localhost:11434.evil.test",
        "http://localhost:11434/../admin",
        "http://127.0.0.1:8000",
        "file:///etc/passwd",
    ],
)
def test_lookalike_ollama_addresses_are_refused(url):
    with pytest.raises(llm_provider.LLMProviderError):
        llm_provider.resolve_ollama_url(url)


def test_approved_ollama_address_still_works(monkeypatch, requested_urls):
    monkeypatch.setattr(llm_provider, "OLLAMA_ALLOWED_URLS", {"http://gpu-box:11434"})
    asyncio.run(llm_provider.get_ollama_models("http://gpu-box:11434/"))
    asyncio.run(llm_provider.get_ollama_models("http://localhost:11434"))
    assert requested_urls == [
        "http://gpu-box:11434/api/tags",
        f"{llm_provider.OLLAMA_BASE_URL}/api/tags",
    ]


@pytest.mark.parametrize(
    "origin, allowed",
    [("https://evil.test", False), ("https://research-reader-psi.vercel.app", True)],
)
def test_only_known_websites_may_call_the_api(origin, allowed):
    response = client.get("/health", headers={"Origin": origin})
    assert (response.headers.get("access-control-allow-origin") == origin) is allowed
    assert "access-control-allow-credentials" not in response.headers


def sign_up(email):
    """Return a client with its own cookies, signed in as a new user."""
    session = TestClient(app, base_url="https://testserver")
    response = session.post(
        "/api/auth/signup", json={"email": email, "username": "User", "password": "password123"}
    )
    assert response.status_code == 201
    return session, response


def test_login_uses_a_cookie_that_scripts_cannot_read():
    session, response = sign_up("cookie@test.com")
    cookie = response.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=strict", "path=/api"))
    assert session.cookies["reader_session"] not in response.text
    assert session.get("/api/auth/me").json()["email"] == "cookie@test.com"

    assert session.post("/api/auth/logout").status_code == 204
    assert session.get("/api/auth/me").status_code == 401


def test_logins_pause_after_too_many_wrong_passwords():
    sign_up("locked@test.com")
    sign_up("other@test.com")

    def login(email, password):
        return client.post("/api/auth/login", json={"email": email, "password": password})

    for _ in range(9):
        assert login("locked@test.com", "wrong").status_code == 401
    assert login("locked@test.com", "password123").status_code == 200  # success clears the count
    for _ in range(10):
        assert login("LOCKED@test.com", "wrong").status_code == 401
    blocked = login("locked@test.com", "password123")
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["retry-after"]) <= 15 * 60 + 1
    assert login("other@test.com", "password123").status_code == 200


def test_login_pause_ends_and_memory_stays_bounded(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    limiter = LoginLimiter(max_failures=1, window_seconds=60, max_accounts=3)
    limiter.start_attempt("a")
    with pytest.raises(limits.HTTPException):
        limiter.start_attempt("a")
    now[0] += 61
    limiter.start_attempt("a")
    for name in "bcdefg":
        limiter.start_attempt(name)
    assert len(limiter._attempts) == 3


def test_upload_refuses_files_that_are_not_pdfs():
    session, _ = sign_up("notpdf@test.com")
    response = session.post("/api/documents/upload", files={"file": ("a.pdf", b"<html>", "application/pdf")})
    assert response.status_code == 400
    assert session.get("/api/documents").json() == []


def test_upload_refuses_large_files(monkeypatch):
    session, _ = sign_up("large@test.com")
    monkeypatch.setattr(limits, "MAX_UPLOAD_BYTES", 100)
    response = session.post(
        "/api/documents/upload", files={"file": ("a.pdf", b"%PDF-1.4" + b"x" * 100, "application/pdf")}
    )
    assert response.status_code == 413


@pytest.mark.parametrize("declare_size", [True, False])
def test_oversized_requests_are_refused(declare_size):
    session, _ = sign_up(f"body{declare_size}@test.com")
    chunk = b"x" * (1024 * 1024)

    def body():
        yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n\r\n%PDF-'
        for _ in range(limits.MAX_UPLOAD_MB + 5):
            yield chunk
        yield b"\r\n--b--\r\n"

    headers = {"Content-Type": "multipart/form-data; boundary=b", "Origin": "http://localhost:5173"}
    if declare_size:
        headers["Content-Length"] = str(limits.MAX_BODY_BYTES + 1)
    response = session.post("/api/documents/upload", content=body(), headers=headers)
    assert response.status_code == 413
    assert "too large" in response.json()["detail"]
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
