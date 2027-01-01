import asyncio
import json
from decimal import Decimal

import httpx
from fastapi.testclient import TestClient
from kosh.assistant_runtime import Budget
from kosh.main import create_app
from kosh.model_gateway import ACTIVE_RESERVATION, GroqFreePlanner, ModelAllowance, ModelSettings
from kosh.storage import SQLiteStore
from test_companion_assistant import approve, ask, post, sampled


def test_paid_flags_cannot_enable_and_free_plan_requires_explicit_consent(monkeypatch):
    monkeypatch.setenv("KOSH_ASSISTANT_ENABLED", "1")
    monkeypatch.setenv("KOSH_ASSISTANT_API_KEY", "never-real")
    assert ModelSettings.environment() is None
    for k, v in {
        "KOSH_FREE_MODEL_ENABLED": "1",
        "KOSH_FREE_MODEL_PLAN": "free-no-billing",
        "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
        "GROQ_API_KEY": "fake",
    }.items():
        monkeypatch.setenv(k, v)
    settings = ModelSettings.environment()
    assert (
        settings.turn_usd == settings.daily_usd == settings.input_rate == settings.output_rate == 0
    )
    monkeypatch.setenv("KOSH_FREE_MODEL_PLAN", "developer")
    assert ModelSettings.environment() is None


def test_free_transport_fixed_host_no_store_or_paid_tools_and_zero_allowance(tmp_path, monkeypatch):
    for k, v in {
        "KOSH_FREE_MODEL_ENABLED": "1",
        "KOSH_FREE_MODEL_PLAN": "free-no-billing",
        "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
        "GROQ_API_KEY": "fake",
    }.items():
        monkeypatch.setenv(k, v)
    settings = ModelSettings.environment()
    meter = ModelAllowance(SQLiteStore(tmp_path), settings)
    meter.reserve("free-test", 46000)
    ACTIVE_RESERVATION.set("free-test")

    def response(request):
        assert str(request.url) == "https://api.groq.com/openai/v1/responses"
        body = json.loads(request.content)
        assert "store" not in body and body["tools"] == []
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [],
                "usage": {"input_tokens": 1, "output_tokens": 0},
            },
        )

    step = asyncio.run(
        GroqFreePlanner(settings, meter, httpx.MockTransport(response)).step(
            [], [], Budget(usd=Decimal(0))
        )
    )
    assert step.cost_usd == 0
    meter.finish("free-test")
    assert meter.status()["used_or_held_usd"] == "0"


def test_context_cache_reuses_unchanged_answer_and_invalidates_after_memory_change(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    first = ask(client, state).json()
    second = ask(client, state, request_id="same_context_new_request").json()
    assert second["cache_hit"] and second["blocks"] == first["blocks"]
    assert second["input_tokens"] == 0
    state = post(
        client,
        "/profile",
        {
            "expected_revision": state["setup"]["revision"],
            "profile": {**state["setup"]["profile"], "depth": "detailed"},
        },
    ).json()
    third = ask(client, state, request_id="changed_memory_request").json()
    assert third["cache_hit"] is False
    assert third["context"]["profile_version"] != first["context"]["profile_version"]


def test_free_allowance_still_reserves_concurrent_calls_and_tokens(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from kosh.common import DomainError

    settings = ModelSettings(
        "openai/gpt-oss-20b", "fake", Decimal(0), Decimal(0), Decimal(0), Decimal(0)
    )
    meter = ModelAllowance(SQLiteStore(tmp_path), settings)

    def reserve(i):
        try:
            meter.reserve(str(i), 46000)
            return True
        except DomainError:
            return False

    with ThreadPoolExecutor(3) as pool:
        assert sum(pool.map(reserve, range(3))) == 2
    assert meter.status()["remaining_tokens"] == 8000
    assert meter.status()["used_or_held_usd"] == "0"
