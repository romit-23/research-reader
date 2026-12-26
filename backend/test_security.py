import asyncio

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app.core.config import load_secret_key
from app.main import app
from app.services import llm_provider

client = TestClient(app)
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
    ).json()["access_token"]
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
