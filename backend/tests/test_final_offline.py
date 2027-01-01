"""No network or implied account approval when a profile is merely configured."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient
from kosh.assistant_runtime import IQTransport
from kosh.common import DomainError
from kosh.iq_quota import IQQuota
from kosh.main import create_app
from kosh.provider import GDELTDiscovery, OpenAIExplanation, ReviewedArticleFetcher
from kosh.provider_config import GROQ_CHAT, GROQ_POLICY, GROQ_RESPONSES
from test_companion_assistant import ask, sampled
from test_iq_quota import PAYLOAD
from test_iq_quota import session as session


def test_environment_alone_cannot_authorize_inference(tmp_path, monkeypatch):
    for k, v in GROQ_POLICY.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-only-placeholder")
    client = TestClient(create_app(tmp_path))
    book = sampled(client)
    status = client.get("/api/companion/model-status").json()
    assert status["status"] == "generation_disabled" and not status["available"]

    def forbidden(*args, **kwargs):
        pytest.fail("unapproved dispatch")

    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    reply = ask(client, book, question="Explain my portfolio", use_model=True, consent=True)
    assert not reply.json()["actual_model"]
    assert not client.get("/api/companion/model-status").json()["budget"]["uncertain_requests"]


def test_dispatch_boundary_checks_offline_and_endpoint_before_admission(monkeypatch, session):
    manifest, _ = session
    quota = IQQuota(manifest)
    transport = IQTransport(quota, "development", lambda _: pytest.fail("unexpected admission"))
    with pytest.raises(DomainError):
        asyncio.run(
            transport.handle_async_request(httpx.Request("POST", GROQ_CHAT, content=PAYLOAD))
        )
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    with pytest.raises(DomainError, match="Offline"):
        asyncio.run(
            transport.handle_async_request(httpx.Request("POST", GROQ_RESPONSES, content=PAYLOAD))
        )


def test_offline_blocks_legacy_and_public_discovery_before_client_creation(monkeypatch):
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    monkeypatch.setenv("KOSH_MODEL_ENABLED", "1")
    monkeypatch.setenv("KOSH_MODEL_API_KEY", "placeholder")
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: pytest.fail("offline request"))
    assert not OpenAIExplanation().available
    with pytest.raises(DomainError, match="Offline"):
        asyncio.run(GDELTDiscovery().search("Infosys"))
    with pytest.raises(DomainError, match="Offline"):
        asyncio.run(ReviewedArticleFetcher().read("https://example.invalid"))
