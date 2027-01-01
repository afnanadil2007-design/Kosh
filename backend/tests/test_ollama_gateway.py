"""Native protocol doubles verify boundaries, not live model quality."""

import asyncio
import json
from decimal import Decimal

import httpx
import pytest
from kosh.assistant_runtime import Budget
from kosh.common import DomainError
from kosh.model_gateway import ACTIVE_RESERVATION, ModelAllowance, ModelSettings
from kosh.ollama_gateway import OllamaPlanner, local_endpoint
from kosh.storage import SQLiteStore

DIGEST = "a" * 64


def setup(tmp_path, handler):
    settings = ModelSettings(
        "qwen3:4b", "", *(Decimal(0),) * 4, endpoint="http://127.0.0.1:11434", digest=DIGEST
    )
    meter = ModelAllowance(SQLiteStore(tmp_path), settings)
    meter.reserve("native-test", 46000)
    ACTIVE_RESERVATION.set("native-test")
    return OllamaPlanner(settings, meter, httpx.MockTransport(handler)), meter


def response(request, chat):
    assert request.url.host == "127.0.0.1"
    assert "authorization" not in request.headers
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "qwen3:4b", "digest": DIGEST}]})
    if request.url.path == "/api/show":
        return httpx.Response(200, json={"capabilities": ["completion", "tools", "thinking"]})
    if request.url.path == "/api/version":
        return httpx.Response(200, json={"version": "0.40.13"})
    assert request.url.path == "/api/chat"
    return chat(json.loads(request.content))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:443",
        "http://169.254.169.254:80",
        "http://127.0.0.1:11434/x",
        "http://127.0.0.1:11435",
        "http://localhost:11435/",
        "http://user:secret@localhost:11434",
        "http://localhost",
    ],
)
def test_refuses_remote_or_credentialed_endpoints(url):
    with pytest.raises(DomainError):
        local_endpoint(url)


def test_native_tool_result_mapping_schema_usage_and_no_thinking(tmp_path):
    bodies = []

    def chat(body):
        bodies.append(body)
        assert body["think"] is False and body["stream"] is False
        assert body["options"]["num_ctx"] == 4096
        assert body["truncate"] is False and body["shift"] is False
        if len(bodies) == 1:
            assert body["tools"][0]["function"]["name"] == "get_holdings"
            message = {"tool_calls": [{"function": {"name": "get_holdings", "arguments": {}}}]}
        else:
            assert body["messages"][-1]["role"] == "tool"
            assert body["messages"][-1]["tool_name"] == "get_holdings"
            assert "properties" in body["format"] and "tools" not in body
            message = {
                "content": json.dumps(
                    {
                        "blocks": [
                            {
                                "category": "limitation",
                                "text": "A local explanation.",
                                "numeric_refs": [],
                                "citation_ids": [],
                            }
                        ]
                    }
                )
            }
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": message,
                "prompt_eval_count": 100,
                "eval_count": 20,
            },
        )

    provider, meter = setup(tmp_path, lambda r: response(r, chat))

    async def run():
        assert await provider.ready()
        definitions = [{"name": "get_holdings", "description": "Read only", "parameters": {}}]
        first = await provider.step([{"role": "user", "content": "Explain"}], definitions, Budget())
        messages = first.continuation + [
            {"type": "function_call_output", "call_id": "local-0", "output": "{}"}
        ]
        second = await provider.step(messages, definitions, Budget())
        assert second.draft.blocks[0].text == "A local explanation."
        assert second.input_tokens == 100 and second.cost_usd == 0

    asyncio.run(run())
    meter.finish("native-test")
    assert meter.status()["remaining_tokens"] == 99760


def test_readiness_digest_failure_never_generates(tmp_path):
    def wrong(request):
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": "qwen3:4b", "digest": "b" * 64}]})

    provider, _ = setup(tmp_path, wrong)
    assert not asyncio.run(provider.ready())
    with pytest.raises(DomainError, match="digest"):
        asyncio.run(provider.step([], [], Budget()))


def test_missing_usage_holds_reservation_and_never_retries(tmp_path):
    calls = []

    def chat(body):
        calls.append(body)
        return httpx.Response(200, json={"done": True, "message": {"content": "{}"}})

    provider, meter = setup(tmp_path, lambda r: response(r, chat))
    with pytest.raises(DomainError, match="structured response"):
        asyncio.run(provider.step([], [], Budget()))
    meter.finish("native-test")
    assert len(calls) == 1 and meter.status()["uncertain_requests"] == 1
    assert meter.status()["remaining_tokens"] == 54000


def test_local_configuration_wins_and_requires_digest(monkeypatch):
    monkeypatch.setenv("KOSH_OLLAMA_ENABLED", "1")
    monkeypatch.setenv("KOSH_OLLAMA_MODEL", "qwen3:4b")
    with pytest.raises(DomainError, match="digest"):
        ModelSettings.environment()
    monkeypatch.setenv("KOSH_OLLAMA_DIGEST", DIGEST)
    settings = ModelSettings.environment()
    assert settings.key == "" and settings.endpoint == "http://127.0.0.1:11434"
    monkeypatch.setenv("KOSH_OLLAMA_URL", "http://evil.example:11434")
    with pytest.raises(DomainError, match="loopback"):
        ModelSettings.environment()


def test_actual_runtime_developer_instruction_maps_to_native_system(tmp_path):
    from kosh.assistant_runtime import AssistantContext, AssistantRequest, AssistantRuntime

    request = AssistantRequest(
        book_id="book", request_id="native-runtime-role", question="Explain", as_of="2026-11-01"
    )
    messages = AssistantRuntime._messages(request, AssistantContext(), None, [], [])
    native = OllamaPlanner.messages(messages)
    assert native[0]["role"] == "system"
    assert "Never approve" in native[0]["content"]
    assert native[1]["role"] == "user"


def test_native_context_overflow_is_refused_without_retry(tmp_path):
    sent = []

    def refuse(request):
        if request.url.path == "/api/chat":
            body = json.loads(request.content)
            sent.append(body)
            assert body["truncate"] is False and body["shift"] is False
            return httpx.Response(400, json={"error": "input exceeds context window"})
        return response(request, lambda body: None)

    provider, meter = setup(tmp_path, refuse)
    with pytest.raises(DomainError, match="unavailable"):
        asyncio.run(provider.step([{"role": "user", "content": "x" * 4000}], [], Budget()))
    assert len(sent) == 1
    meter.finish("native-test")
    assert meter.status()["uncertain_requests"] == 1


def test_actual_minimal_runtime_envelope_can_generate_under_local_bound(tmp_path):
    from kosh.assistant_runtime import (
        EDUCATION,
        AssistantContext,
        AssistantRequest,
        AssistantRuntime,
    )

    generated = []

    def chat(body):
        generated.append(body)
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "explanation": "Silver prices can fall.",
                            "quotes": [
                                {
                                    "passage_id": "kosh-education:silver:1",
                                    "text": "Silver prices can fall.",
                                }
                            ],
                        }
                    )
                },
                "prompt_eval_count": 1000,
                "eval_count": 30,
            },
        )

    provider, _ = setup(tmp_path, lambda r: response(r, chat))
    request = AssistantRequest(
        book_id="book",
        request_id="actual-runtime-envelope",
        question="Explain silver investing",
        as_of="2026-11-01",
    )
    messages = AssistantRuntime._messages(request, AssistantContext(), None, [], [EDUCATION[2]])
    result = asyncio.run(provider.step(messages, [], Budget()))
    assert result.draft.blocks[0].text == "Silver prices can fall."
    assert generated[0]["messages"][0]["role"] == "system"


def test_schema_compaction_keeps_title_data_fields():
    from kosh.assistant_runtime import ModelDraft
    from kosh.ollama_gateway import compact_schema

    schema = compact_schema(ModelDraft.model_json_schema())
    goal = schema["$defs"]["GoalChange"]
    assert "title" in goal["properties"] and "title" in goal["required"]
    assert "title" not in goal["properties"]["title"]  # Annotation only is removed.


def test_cloud_backed_alias_cannot_receive_private_prompt(tmp_path):
    paths = []

    def respond(request):
        paths.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "qwen3:4b",
                        "digest": DIGEST,
                        "remote_host": "https://ollama.com",
                        "remote_model": "qwen3:4b-cloud",
                    }
                ]
            },
        )

    provider, _ = setup(tmp_path, respond)
    with pytest.raises(DomainError, match="Cloud-backed"):
        asyncio.run(
            provider.step([{"role": "user", "content": "private synthetic data"}], [], Budget())
        )
    assert paths == ["/api/tags"]


def test_unverified_native_version_never_receives_prompt(tmp_path):
    paths = []

    def respond(request):
        paths.append(request.url.path)
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.1.0"})
        return response(request, lambda body: None)

    provider, _ = setup(tmp_path, respond)
    with pytest.raises(DomainError, match="verified Ollama release"):
        asyncio.run(
            provider.step([{"role": "user", "content": "private synthetic data"}], [], Budget())
        )
    assert paths == ["/api/tags", "/api/version"]


def test_exhausted_read_capacity_uses_final_schema_not_unusable_tools(tmp_path):
    def chat(body):
        assert "tools" not in body
        assert "format" in body
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 20,
                "message": {
                    "content": '{"blocks":[{"category":"limitation","text":"Dated facts only."}]}'
                },
            },
        )

    provider, _ = setup(tmp_path, lambda r: response(r, chat))
    result = asyncio.run(
        provider.step(
            [{"role": "user", "content": "Explain"}],
            [{"name": "get_holdings", "parameters": {}}],
            Budget(tool_calls=0),
        )
    )
    assert result.draft.blocks[0].text == "Dated facts only."


@pytest.mark.parametrize("valid_repair", [True, False])
def test_plain_tool_planning_gets_at_most_one_bounded_schema_conversion(tmp_path, valid_repair):
    bodies = []

    def chat(body):
        bodies.append(body)
        if len(bodies) == 1:
            assert "tools" in body
            content = "Unvalidated planning text with 999; never publish this."
        else:
            assert len(bodies) == 2 and "format" in body and "tools" not in body
            assert body["messages"][-1]["role"] == "assistant"
            content = (
                '{"blocks":[{"category":"limitation","text":"Dated facts only."}]}'
                if valid_repair
                else "still invalid"
            )
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 20,
                "message": {"content": content},
            },
        )

    provider, meter = setup(tmp_path, lambda r: response(r, chat))
    turn = provider.step(
        [{"role": "user", "content": "Explain"}],
        [{"name": "get_holdings", "parameters": {}}],
        Budget(),
    )
    if valid_repair:
        result = asyncio.run(turn)
        assert result.draft.blocks[0].text == "Dated facts only."
        assert result.input_tokens == 200 and result.output_tokens == 40
    else:
        with pytest.raises(DomainError, match="answer schema"):
            asyncio.run(turn)
    assert len(bodies) == 2
    meter.finish("native-test")
    assert meter.status()["remaining_tokens"] == 99760


def test_native_provenance_aliases_are_lossless_and_preserve_financial_facts():
    digest = "a" * 64
    envelope = {
        "selection": {},
        "question": "Explain holdings",
        "reads": [
            {
                "figures": [
                    {
                        "ref": "holding:sample",
                        "value": "235000.00",
                        "unit": "INR",
                        "as_of": "2026-11-01",
                        "status": "partial",
                        "sources": [digest, digest],
                    },
                    {"ref": "cash", "value": None, "unit": "INR", "sources": [digest]},
                ],
                "details": {"mark": {"value": "0", "sources": [digest]}},
            }
        ],
        "sources": [{"passage_id": digest, "content_hash": digest, "text": "Dated evidence."}],
    }
    result = json.loads(
        OllamaPlanner.messages([{"role": "user", "content": json.dumps(envelope)}])[0]["content"]
    )
    hashes = result.pop("source_hashes")
    assert list(hashes.values()) == [digest]
    assert result["sources"][0]["passage_id"] == digest

    def expand(value):
        if isinstance(value, dict):
            return {k: expand(v) for k, v in value.items()}
        if isinstance(value, list):
            return [expand(v) for v in value]
        return hashes.get(value, value) if isinstance(value, str) else value

    assert expand(result) == envelope
    assert len(json.dumps(result)) < len(json.dumps(envelope))


def test_preloaded_authorized_reads_skip_redundant_model_planning(tmp_path):
    from kosh.assistant_runtime import (
        AssistantContext,
        AssistantRequest,
        AssistantRuntime,
        ToolFigure,
        ToolRead,
        validate_draft,
    )

    read = ToolRead(
        name="get_holdings",
        as_of="2026-11-02",
        summary="Dated synthetic portfolio value.",
        figures=[
            ToolFigure(
                ref="total",
                label="Value",
                value="235000.00",
                unit="INR",
                as_of="2026-11-02",
                status="supported",
            )
        ],
    )
    request = AssistantRequest(
        book_id="synthetic",
        request_id="preloaded-reads",
        question="Explain my portfolio",
        as_of="2026-11-02",
    )
    messages = AssistantRuntime._messages(request, AssistantContext(), None, [read], [])

    def chat(body):
        assert "tools" not in body  # Reads already passed service authorization and validation.
        assert "format" in body
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 200,
                "eval_count": 30,
                "message": {
                    "content": json.dumps(
                        {
                            "explanation": "Your portfolio value is based on dated observations.",
                            "quotes": [],
                        }
                    )
                },
            },
        )

    provider, _ = setup(tmp_path, lambda r: response(r, chat))
    step = asyncio.run(
        provider.step(messages, [{"name": "get_holdings", "parameters": {}}], Budget())
    )
    validate_draft(step.draft, [read], [])
    for invalid in [
        {"text": "Your portfolio value is 235000."},
        {"citation_ids": ["invented"]},
    ]:
        block = step.draft.blocks[0].model_copy(update=invalid)
        with pytest.raises(DomainError):
            validate_draft(step.draft.model_copy(update={"blocks": [block]}), [read], [])


@pytest.mark.parametrize(
    "failure,expected",
    [
        ("timeout", "timed out"),
        ("transport", "transport failed"),
        ("empty", "no final answer content"),
        ("null", "no final answer content"),
        ("schema", "answer schema"),
    ],
)
def test_native_failure_boundaries_are_distinct_without_private_content(
    tmp_path, failure, expected
):
    def chat(body):
        if failure == "timeout":
            raise httpx.ReadTimeout("private provider content")
        if failure == "transport":
            raise httpx.ConnectError("private endpoint")
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 50,
                "eval_count": 20,
                "message": {
                    "content": None
                    if failure == "null"
                    else ""
                    if failure == "empty"
                    else "invalid private content",
                    "thinking": "hidden reasoning must never become final content",
                },
            },
        )

    provider, _ = setup(tmp_path, lambda r: response(r, chat))
    with pytest.raises(DomainError, match=expected) as exc:
        asyncio.run(provider.step([{"role": "user", "content": "Explain"}], [], Budget()))
    assert "private" not in str(exc.value) and "reasoning" not in str(exc.value)


def test_missing_selected_read_keeps_native_tool_roundtrip_available(tmp_path):
    envelope = {
        "question": "Explain this scenario",
        "selection": {"scenario_id": "saved"},
        "reads": [{"name": "get_holdings"}],
    }

    def chat(body):
        assert body["tools"][0]["function"]["name"] == "get_scenario"
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 20,
                "message": {
                    "tool_calls": [{"function": {"name": "get_scenario", "arguments": {}}}]
                },
            },
        )

    provider, _ = setup(tmp_path, lambda r: response(r, chat))
    result = asyncio.run(
        provider.step(
            [{"role": "user", "content": json.dumps(envelope)}],
            [{"name": "get_scenario", "parameters": {}}],
            Budget(),
        )
    )
    assert result.calls[0].name == "get_scenario"


@pytest.mark.parametrize("with_sources", [False, True])
def test_native_schema_limits_reference_ids_to_authorized_context(tmp_path, with_sources):
    envelope = {
        "question": "Explain the dated portfolio.",
        "selection": {},
        "reads": [{"name": "get_holdings", "figures": [{"ref": "portfolio:scope"}]}],
        "sources": [{"passage_id": "policy:page:1"}] if with_sources else [],
    }
    tool_result = {"figures": [{"ref": "goal:gap"}], "citations": []}

    def chat(body):
        schema = body["format"]
        block = schema["$defs"]["AnswerBlock"]["properties"]
        assert block["numeric_refs"]["items"]["enum"] == ["goal:gap", "portfolio:scope"]
        if with_sources:
            assert block["citation_ids"]["items"]["enum"] == ["policy:page:1"]
            assert schema["$defs"]["Quote"]["properties"]["passage_id"]["enum"] == ["policy:page:1"]
        else:
            assert block["citation_ids"]["maxItems"] == 0
            assert schema["properties"]["quotes"]["maxItems"] == 0
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 20,
                "message": {
                    "content": '{"blocks":[{"category":"limitation","text":"Dated context only."}]}'
                },
            },
        )

    provider, _ = setup(tmp_path, lambda r: response(r, chat))
    messages = [
        {"role": "user", "content": json.dumps(envelope)},
        {"type": "function_call", "call_id": "read", "name": "get_goal", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "read", "output": json.dumps(tool_result)},
    ]
    assert asyncio.run(provider.step(messages, [], Budget())).draft is not None
