import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import httpx
import pytest
from kosh.assistant_runtime import Budget
from kosh.common import DomainError
from kosh.model_gateway import ACTIVE_RESERVATION, ModelAllowance, ModelSettings, ResponsesPlanner
from kosh.storage import SQLiteStore


@pytest.fixture(autouse=True)
def configured_transport(monkeypatch):
    monkeypatch.setenv("KOSH_ASSISTANT_ENABLED", "1")
    monkeypatch.setenv("KOSH_ASSISTANT_API_KEY", "never-a-real-key")


def settings():
    return ModelSettings(
        "configured-test-model",
        "never-a-real-key",
        Decimal("1"),
        Decimal("2"),
        Decimal(".05"),
        Decimal(".05"),
    )


def test_atomic_reservation_and_unknown_usage_stays_held(tmp_path):
    meter = ModelAllowance(SQLiteStore(tmp_path), settings())

    def reserve(i):
        try:
            meter.reserve(str(i), 46000)
            return True
        except DomainError:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(reserve, range(2))) == 1
    ACTIVE_RESERVATION.set("0")
    assert meter.status()["remaining_usd"] == "0"


def test_transport_calls_and_structured_answer_with_real_usage_contract(tmp_path):
    meter = ModelAllowance(SQLiteStore(tmp_path), settings())
    meter.reserve("transport", 46000)

    async def run():
        ACTIVE_RESERVATION.set("transport")
        calls = []

        def response(request):
            body = json.loads(request.content)
            calls.append(body)
            assert request.url == "https://api.openai.com/v1/responses"
            assert body["store"] is False and body["parallel_tool_calls"] is False
            output = (
                [
                    {
                        "type": "function_call",
                        "call_id": "c1",
                        "name": "get_holdings",
                        "arguments": "{}",
                    }
                ]
                if len(calls) == 1
                else [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {
                                        "blocks": [
                                            {
                                                "category": "limitation",
                                                "text": "I can explain selected holdings.",
                                                "numeric_refs": [],
                                                "citation_ids": [],
                                            }
                                        ],
                                        "disposition": "answer",
                                        "quotes": [],
                                    }
                                ),
                            }
                        ],
                    }
                ]
            )
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": output,
                    "usage": {"input_tokens": 100, "output_tokens": 50},
                },
            )

        provider = ResponsesPlanner(settings(), meter, httpx.MockTransport(response))
        first = await provider.step([], [], Budget(usd=Decimal(".05")))
        assert first.calls[0].name == "get_holdings"
        second = await provider.step(first.continuation, [], Budget(usd=Decimal(".05")))
        assert second.draft.blocks[0].text == "I can explain selected holdings."

    asyncio.run(run())
    meter.finish("transport")
    assert meter.status()["used_or_held_usd"] == "0.0004"


def test_missing_usage_holds_full_bound_and_no_retry(tmp_path):
    meter = ModelAllowance(SQLiteStore(tmp_path), settings())
    meter.reserve("unknown", 46000)

    async def run():
        ACTIVE_RESERVATION.set("unknown")
        provider = ResponsesPlanner(
            settings(),
            meter,
            httpx.MockTransport(
                lambda r: httpx.Response(200, json={"status": "completed", "output": []})
            ),
        )
        with pytest.raises(DomainError, match="structured response"):
            await provider.step([], [], Budget(usd=Decimal(".05")))

    asyncio.run(run())
    meter.finish("unknown")
    assert Decimal(meter.status()["used_or_held_usd"]) == Decimal(".05")
    assert meter.status()["uncertain_requests"] == 1


def test_production_route_runs_typed_tool_loop_with_confirmed_memory_and_dsl(
    tmp_path, monkeypatch, mock_groq
):
    from fastapi.testclient import TestClient
    from kosh.main import create_app
    from kosh.strategy_dsl import builtins
    from test_companion_assistant import approve, ask, sampled

    for key, value in {
        "KOSH_FREE_MODEL_ENABLED": "1",
        "KOSH_FREE_MODEL_PLAN": "free-no-billing",
        "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
        "GROQ_API_KEY": "test-double-no-credentials",
    }.items():
        monkeypatch.setenv(key, value)
    calls = []
    confirmed = {}

    def handler(request):
        payload = json.loads(request.content)
        assert b"Private synthetic note, keep local" not in request.content
        calls.append(payload)
        assert str(request.url) == "https://api.groq.com/openai/v1/responses"
        assert "store" not in payload
        if len(calls) == 1:
            assert "text" not in payload and payload["tool_choice"] == "required"
            context = json.loads(payload["input"][1]["content"])
            assert '"account_id"' not in json.dumps(context["reads"])
            memory = next(r for r in context["reads"] if r["name"] == "get_investor_memory")
            assert memory["details"]["profile_version"] == context["selection"]["profile_version"]
            assert memory["details"]["confirmed_profile"]["interests"] == "diversification"
            assert memory["details"]["confirmed_profile"]["note"] == ""
            confirmed.update(memory["details"]["confirmed_profile"])
            assert all(t["name"].startswith(("get_", "inspect_")) for t in payload["tools"])
            output = [
                {
                    "type": "function_call",
                    "call_id": "read_public",
                    "name": "get_portfolio_research",
                    "arguments": "{}",
                }
            ]
        else:
            assert payload["tools"] == [] and payload["text"]["format"]["type"] == "json_schema"
            read = json.loads(
                next(
                    i["output"] for i in payload["input"] if i.get("type") == "function_call_output"
                )
            )
            source = read["citations"][0]
            output = [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {
                                    "blocks": [
                                        {
                                            "category": "observed_fact",
                                            "text": "Sample broad equity fund: "
                                            "{{holding:KOSH-EQUITY}} · INR, as of 2026-10-27.",
                                            "numeric_refs": ["holding:KOSH-EQUITY"],
                                            "citation_ids": [],
                                        },
                                        {
                                            "category": "education",
                                            "text": "Fund costs reduce invested capital.",
                                            "numeric_refs": [],
                                            "citation_ids": [source["passage_id"]],
                                        },
                                    ],
                                    "quotes": [
                                        {"passage_id": source["passage_id"], "text": source["text"]}
                                    ],
                                    "disposition": "answer",
                                    "strategy_json": json.dumps(builtins()["sma_cross"]),
                                    "profile_proposal": {**confirmed, "interests": "costs"},
                                    "goal_proposal": {
                                        "title": "Revised goal",
                                        "target": "2500000",
                                        "monthly": "18000",
                                        "target_date": "2034-10-27",
                                    },
                                }
                            ),
                        }
                    ],
                }
            ]
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": output,
                "usage": {"input_tokens": 500, "output_tokens": 300},
            },
        )

    mock_groq(lambda request: handler(request))
    client = TestClient(create_app(tmp_path))
    sample = sampled(client)
    sample["setup"]["profile"]["note"] = "Private synthetic note, keep local"
    state = approve(client, sample)
    response = ask(
        client,
        state,
        question="Draft a strategy and propose changes using selected research.",
        use_model=True,
        consent=True,
        context={"instrument": "KOSH-EQUITY"},
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["mode"] == "model" and len(calls) == 2
    assert "₹1,80,000" in answer["blocks"][0]["text"]
    assert json.loads(answer["strategy_proposal"]) == builtins()["sma_cross"]
    assert client.get("/api/companion/strategies/versions").json() == []
    assert answer["profile_proposal"]["interests"] == "costs"
    assert answer["profile_proposal"]["note"] == "Private synthetic note, keep local"
    assert answer["goal_proposal"]["monthly"] == "18000"
    assert client.get("/api/companion/memory").json()["proposals"] == []
    assert client.get("/api/companion").json()["setup"]["profile"]["interests"] == "diversification"
    assert answer["input_tokens"] == 1000 and answer["output_tokens"] == 600
    assert Decimal(
        client.get("/api/companion/model-status").json()["budget"]["used_or_held_usd"]
    ) == Decimal("0")
    assert client.get("/api/companion").json()["goals"] == state["goals"]
    cached = ask(
        client,
        state,
        question="Draft a strategy and propose changes using selected research.",
        use_model=True,
        consent=True,
        context={"instrument": "KOSH-EQUITY"},
        request_id="repeat_model_explanation",
    ).json()
    assert cached["cache_hit"] and cached["blocks"] == answer["blocks"]
    assert cached["input_tokens"] == cached["output_tokens"] == 0
    assert len(calls) == 2


def test_legacy_library_cannot_bypass_production_model_allowance(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from kosh.desk import DeskService
    from kosh.library import Library
    from kosh.main import create_app
    from kosh.research_service import ResearchService

    monkeypatch.setenv("KOSH_MODEL_ENABLED", "1")
    monkeypatch.setenv("KOSH_MODEL_API_KEY", "not-a-real-key")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/library").json()["model_available"] is False
    store = SQLiteStore(tmp_path)
    assert ResearchService(DeskService(store), Library(store)).provider.available is False
