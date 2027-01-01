"""Groq transport contracts use synthetic HTTP doubles, never live quality evidence."""

import asyncio
import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from kosh.assistant_runtime import Budget, ToolRead, _render, validate_draft
from kosh.common import DomainError
from kosh.model_gateway import ACTIVE_RESERVATION, GroqFreePlanner, ModelAllowance, ModelSettings
from kosh.storage import SQLiteStore

CAPTURE = json.loads(
    (Path(__file__).parents[1] / "fixtures/answer-quality-replay.json").read_text()
)[0]


def provider(tmp_path, monkeypatch, handler):
    for name, value in {
        "KOSH_OLLAMA_ENABLED": "0",
        "KOSH_FREE_MODEL_ENABLED": "1",
        "KOSH_FREE_MODEL_PLAN": "free-no-billing",
        "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
        "GROQ_API_KEY": "synthetic-http-double",
    }.items():
        monkeypatch.setenv(name, value)
    settings = ModelSettings.environment()
    meter = ModelAllowance(SQLiteStore(tmp_path), settings)
    meter.reserve("groq-test", 46000)
    ACTIVE_RESERVATION.set("groq-test")
    return GroqFreePlanner(settings, meter, httpx.MockTransport(handler)), meter


def response(content, **kwargs):
    return httpx.Response(
        200,
        json={
            "status": "completed",
            "usage": {"input_tokens": 300, "output_tokens": 80},
            "output": [
                {"type": "reasoning", "content": [{"text": "must never enter history"}]},
                {"type": "message", "content": [{"type": "output_text", "text": content}]},
            ],
        },
        **kwargs,
    )


def test_120b_uses_existing_responses_transport_and_backend_bound_facts(tmp_path, monkeypatch):
    def handler(request):
        body = json.loads(request.content)
        assert str(request.url) == "https://api.groq.com/openai/v1/responses"
        assert body["model"] == "openai/gpt-oss-120b"
        assert body["reasoning"] == {"effort": "low"}
        assert body["tools"] == [] and "store" not in body
        assert body["text"]["format"]["strict"] is True
        assert set(body["text"]["format"]["schema"]["properties"]) == {"explanation", "quotes"}
        return response(
            json.dumps(
                {"explanation": "Your scope includes investments and known cash.", "quotes": []}
            )
        )

    adapter, meter = provider(tmp_path, monkeypatch, handler)
    messages = CAPTURE["body"]["messages"]
    step = asyncio.run(adapter.step(messages, [], Budget(usd=Decimal(0))))
    reads = [ToolRead.model_validate(r) for r in json.loads(messages[-1]["content"])["reads"]]
    validate_draft(step.draft, reads, [])
    figures = {f.ref: f for r in reads for f in r.figures}
    assert any("₹2,35,000.00" in _render(b, figures).text for b in step.draft.blocks)
    assert "must never enter history" not in json.dumps(step.continuation)
    meter.finish("groq-test")
    assert meter.status()["remaining_tokens"] == 99620


@pytest.mark.parametrize(
    "reply",
    [
        {"explanation": "Silver is worth ₹1,80,000 in your portfolio.", "quotes": []},
        {
            "explanation": "The holdings are safe.",
            "quotes": [{"passage_id": "other-book:p1", "text": "guaranteed"}],
        },
        {"explanation": "The value is {{portfolio:scope}}.", "quotes": []},
        {"explanation": "Your cash is available to invest.", "quotes": []},
    ],
)
def test_groq_keeps_financial_and_citation_rejections(tmp_path, monkeypatch, reply):
    adapter, _ = provider(tmp_path, monkeypatch, lambda request: response(json.dumps(reply)))
    with pytest.raises(DomainError):
        asyncio.run(adapter.step(CAPTURE["body"]["messages"], [], Budget(usd=Decimal(0))))


def test_rate_limit_is_bounded_no_retry_and_holds_unknown_usage(tmp_path, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(429, headers={"retry-after": "120"}, text="private provider detail")

    adapter, meter = provider(tmp_path, monkeypatch, handler)
    with pytest.raises(DomainError, match="rate limit.*120"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
    with pytest.raises(DomainError, match="rate limit"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
    meter.finish("groq-test")
    assert len(requests) == 1
    assert meter.status()["uncertain_requests"] == 1


@pytest.mark.parametrize(
    "status, message", [(401, "credentials"), (403, "permission"), (503, "unavailable")]
)
def test_provider_failure_is_explicit_and_redacted(tmp_path, monkeypatch, status, message):
    adapter, _ = provider(
        tmp_path, monkeypatch, lambda request: httpx.Response(status, text="sensitive body")
    )
    with pytest.raises(DomainError, match=message) as failure:
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
    assert "sensitive body" not in str(failure.value)
    assert (
        adapter.status
        == {401: "invalid_key", 403: "model_not_allowed", 503: "provider_error"}[status]
    )


def test_incomplete_response_is_not_a_generated_answer(tmp_path, monkeypatch):
    adapter, _ = provider(
        tmp_path, monkeypatch, lambda request: httpx.Response(200, json={"status": "incomplete"})
    )
    with pytest.raises(DomainError, match="incomplete"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))


def test_provider_builtin_tools_are_never_enabled(tmp_path, monkeypatch):
    requests = []
    adapter, _ = provider(tmp_path, monkeypatch, lambda request: requests.append(request))
    with pytest.raises(DomainError, match="registered local read"):
        asyncio.run(adapter.step([], [{"type": "web_search"}], Budget(usd=Decimal(0))))
    assert requests == []


def test_cancellation_during_quota_pacing_sends_no_request(tmp_path, monkeypatch):
    import time

    requests = []
    adapter, meter = provider(tmp_path, monkeypatch, lambda request: requests.append(request))
    adapter.next_request = time.monotonic() + 10

    async def cancel():
        task = asyncio.create_task(adapter.step([], [], Budget(usd=Decimal(0))))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    meter.finish("groq-test")
    assert requests == [] and meter.status()["uncertain_requests"] == 0


def test_successful_quota_headers_prevent_immediate_oversubmission(tmp_path, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return response(
            json.dumps({"blocks": [{"category": "education", "text": "General explanation."}]}),
            headers={"x-ratelimit-remaining-tokens": "0"},
        )

    adapter, _ = provider(tmp_path, monkeypatch, handler)
    asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
    with pytest.raises(DomainError, match="rate limit"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
    assert len(requests) == 1


@pytest.mark.parametrize("remaining", ["0", "invalid"])
def test_organization_daily_request_exhaustion_stops_before_another_call(
    tmp_path, monkeypatch, remaining
):
    requests = []

    def handler(request):
        requests.append(request)
        return response(
            json.dumps({"blocks": [{"category": "education", "text": "General explanation."}]}),
            headers={"x-ratelimit-remaining-requests": remaining},
        )

    adapter, _ = provider(tmp_path, monkeypatch, handler)
    assert asyncio.run(adapter.step([], [], Budget(usd=Decimal(0)))).draft is not None
    with pytest.raises(DomainError, match="daily request limit"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
    assert len(requests) == 1


def test_free_explanation_contract_keeps_number_words_and_dates_in_bound_facts(
    tmp_path, monkeypatch
):
    """Exercise the actual Responses parser, scoped schema and final financial rendering."""

    def handler(request):
        body = json.loads(request.content)
        context = json.loads(body["input"][-1]["content"])
        policy = body["input"][0]["content"]
        schema = body["text"]["format"]["schema"]["properties"]["explanation"]
        assert "number words" in policy and "number words" in schema["description"]
        assert "missing values are not zero" not in context["valuation_method"].lower()
        assert "portfolio:scope" in {fact["ref"] for fact in context["facts"]}
        assert all("value" not in fact and "as_of" not in fact for fact in context["facts"])
        return response(
            json.dumps(
                {
                    "explanation": "Known cash is included. Missing values stay unknown.",
                    "quotes": [],
                }
            )
        )

    adapter, _ = provider(tmp_path, monkeypatch, handler)
    messages = CAPTURE["body"]["messages"]
    step = asyncio.run(adapter.step(messages, [], Budget(usd=Decimal(0))))
    reads = [ToolRead.model_validate(r) for r in json.loads(messages[-1]["content"])["reads"]]
    validate_draft(step.draft, reads, [])
    facts = {f.ref: f for r in reads for f in r.figures}
    rendered = [_render(block, facts).text for block in step.draft.blocks]
    assert sum("₹2,35,000.00" in block for block in rendered) == 1
    assert any("stale" in block for block in rendered)


@pytest.mark.parametrize(
    "text",
    [
        "Missing values are not zero.",
        "Worth ₹२,३५,०००.",
        "Gained −7%.",
        "Observed on 2030-01-01.",
        "The value is {{unknown:scope}}.",
    ],
)
def test_groq_rejects_unbound_financial_prose_before_interpolation(tmp_path, monkeypatch, text):
    adapter, _ = provider(
        tmp_path,
        monkeypatch,
        lambda request: response(json.dumps({"explanation": text, "quotes": []})),
    )
    with pytest.raises(DomainError):
        asyncio.run(adapter.step(CAPTURE["body"]["messages"], [], Budget(usd=Decimal(0))))


@pytest.mark.parametrize("recipe", ["sma_cross", "invalid"])
@pytest.mark.parametrize(
    "question",
    [
        "Help me choose a moving-average crossover to test. I prefer a longer window.",
        "Research a daily crossover using the supported rule definitions.",
    ],
)
def test_guided_strategy_is_a_closed_recipe_selection(tmp_path, monkeypatch, recipe, question):
    from kosh.assistant_runtime import strategy_recipe_sources
    from kosh.strategy_dsl import builtins

    sources = strategy_recipe_sources()

    def handler(request):
        body = json.loads(request.content)
        assert body["tools"] == []
        assert "private-marker" not in request.content.decode()
        assert json.loads(body["input"][-1]["content"])["question"] == question
        schema = body["text"]["format"]["schema"]["properties"]
        assert schema["recipe"]["enum"] == ["sma_cross", "sma_50_200"]
        return response(json.dumps({"recipe": recipe}))

    adapter, _ = provider(tmp_path, monkeypatch, handler)
    messages = [
        {
            "role": "user",
            "content": json.dumps(
                {
                    "question": question,
                    "selection": {"chart": "strategy"},
                    "sources": [source.model_dump() for source in sources],
                    "reads": [{"value": "private-marker"}],
                }
            ),
        }
    ]
    if recipe == "invalid":
        with pytest.raises(DomainError, match="Invalid guided strategy"):
            asyncio.run(adapter.step(messages, [], Budget(usd=Decimal(0))))
    else:
        step = asyncio.run(adapter.step(messages, [], Budget(usd=Decimal(0))))
        validate_draft(step.draft, [], sources)
        assert json.loads(step.draft.strategy_json) == builtins()[recipe]
        assert step.draft.quotes[0].passage_id == "kosh:daily-rule:v1:sma_cross"


def test_iq_synthesis_posts_only_checked_facts_without_tool_protocol(tmp_path, monkeypatch):
    user = {
        "role": "user",
        "content": '{"task":"iq_financial","question":"What if I save more?","reads":[]}',
    }
    read = {
        "read": "get_goal",
        "facts": [["goal:gap", "Gap", "910000", "INR", "2034-10-27", "stale"]],
    }
    calls = [
        {"type": "function_call", "call_id": "read_goal", "name": "get_goal", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "read_goal", "output": json.dumps(read)},
    ]

    def handler(request):
        body = json.loads(request.content)
        assert body["text"]["format"]["strict"] is True
        assert {"tools", "tool_choice", "parallel_tool_calls"}.isdisjoint(body)
        assert [message["role"] for message in body["input"]] == ["developer", "user"]
        assert json.loads(body["input"][1]["content"])["reads"] == [read]
        assert b"read_goal" not in request.content
        return response('{"insights":["goal_shortfall"],"refs":["goal:gap"]}')

    adapter, _ = provider(tmp_path, monkeypatch, handler)
    messages = [{"role": "developer", "content": "Planning instructions"}, user, *calls]
    step = asyncio.run(adapter.step(messages, [], Budget(usd=Decimal(0))))
    assert step.draft.blocks[-1].numeric_refs == ["goal:gap"]

    with pytest.raises(DomainError, match="sequence"):
        asyncio.run(adapter.step(messages[:-1], [], Budget(usd=Decimal(0))))


def test_qwen_chat_uses_separate_planning_and_schema_and_drops_reasoning():
    from kosh.model_gateway import qwen_chat_body, qwen_chat_response

    original = {
        "input": [{"role": "developer", "content": "Use checked facts."}],
        "max_output_tokens": 420,
        "model": "qwen/qwen3.8-27b",
        "tools": [{"type": "function", "name": "compare_contribution", "parameters": {}}],
        "tool_choice": "auto",
    }
    planning = qwen_chat_body(original)
    assert planning["messages"][0]["role"] == "system"
    assert planning["reasoning_effort"] == "none"
    assert planning["max_completion_tokens"] == 420
    assert planning["tools"][0]["function"]["name"] == "compare_contribution"
    assert "response_format" not in planning and "input" not in planning

    schema = {"type": "json_schema", "name": "checked", "schema": {}, "strict": True}
    synthesis = qwen_chat_body({**original, "tools": [], "text": {"format": schema}})
    assert "tools" not in synthesis and "tool_choice" not in synthesis
    assert synthesis["response_format"]["json_schema"]["strict"] is True

    message = {
        "content": "ignore this commentary",
        "reasoning": "must stay private",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "compare_contribution", "arguments": "{}"},
            },
        ],
    }
    response = {
        "model": "qwen/qwen3.8-27b",
        "choices": [{"finish_reason": "tool_calls", "message": message}],
        "usage": {"prompt_tokens": 30, "completion_tokens": 7},
    }
    checked = qwen_chat_response(response)
    assert checked["output"] == [
        {"type": "function_call", "call_id": "call_1", **message["tool_calls"][0]["function"]}
    ]
    assert "stay private" not in json.dumps(checked)
    response["choices"][0]["finish_reason"] = "length"
    with pytest.raises(DomainError, match="incomplete"):
        qwen_chat_response(response)
