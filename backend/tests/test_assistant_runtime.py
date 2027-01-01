"""Runtime contract tests. Provider doubles never make inference or network calls."""

import asyncio
from decimal import Decimal

import httpx
import pytest
from kosh.api_types import Contract
from kosh.assistant_runtime import (
    EDUCATION,
    AnswerBlock,
    AssistantAnswer,
    AssistantContext,
    AssistantRequest,
    AssistantRuntime,
    Budget,
    ModelDraft,
    OpenAIReadPlanner,
    ProviderStep,
    Quote,
    ReadTool,
    SourceSpan,
    ToolCall,
    ToolContext,
    ToolFigure,
    ToolRead,
    _render,
    eligible_sources,
    financial_fact_block,
    validate_draft,
)
from kosh.common import DomainError
from pydantic import Field


class Empty(Contract):
    pass


class Contribution(Contract):
    monthly: str = Field(pattern=r"^\d+(\.\d{1,2})?$")


def request(**values):
    return AssistantRequest.model_validate(
        {
            "book_id": "disposable",
            "request_id": "question_1",
            "question": "My goal?",
            "as_of": "2026-10-27",
            **values,
        }
    )


def holding(args: dict, ctx: ToolContext) -> ToolRead:
    return ToolRead(
        name="get_holdings",
        as_of=ctx.as_of,
        summary="The selected observed balance.",
        category="observed_fact",
        figures=[
            ToolFigure(
                ref="holdings:total",
                label="Recorded amount",
                value="325000.00",
                unit="INR",
                as_of="2026-10-26",
                status="supported",
                category="observed_fact",
                sources=["synthetic-observation"],
            )
        ],
        details={"instrument": ctx.selection.instrument, "book_id": ctx.book_id},
    )


def default_tool():
    return ReadTool(
        "get_holdings", "Read dated holdings in the current book.", Empty, holding, default=True
    )


def run(runtime, req=None):
    return asyncio.run(runtime.ask(req or request()))


class FakeProvider:
    available = True
    model = "test-double-no-inference"

    def __init__(self, steps):
        self.steps, self.messages = list(steps), []

    async def step(self, messages, definitions, remaining):
        self.messages.append((messages.copy(), definitions, remaining))
        return self.steps.pop(0)


def draft_step(text=None, refs=None, figure=None, **values):
    block = (
        financial_fact_block(
            figure
            or holding(
                {},
                ToolContext(book_id="disposable", as_of="2026-10-27", selection=AssistantContext()),
            ).figures[0]
        )
        if text is None
        else AnswerBlock(
            category="observed_fact",
            text=text,
            numeric_refs=refs if refs is not None else ["holdings:total"],
        )
    )
    return ProviderStep(
        [],
        ModelDraft(
            blocks=[block],
            **values,
        ),
        100,
        40,
        Decimal("0.001"),
        [],
    )


def test_offline_reads_actual_tools_is_explicit_and_no_regex_refusal():
    runtime = AssistantRuntime("disposable", [default_tool()])
    definition = run(runtime, request(question="What is an SIP?"))
    assert definition.mode == "deterministic" and not definition.tools
    assert definition.blocks[0].citation_ids == ["kosh-education:sip:1"]
    for question in [
        "How does my SIP relate to my goal?",
        "Explain why returns are not guaranteed",
    ]:
        answer = run(runtime, request(question=question))
        assert answer.mode == "deterministic"
        assert "no generative model" in answer.label
        assert answer.tools[0].figures[0].value == "325000.00"
        assert any(b.category == "education" for b in answer.blocks)
        assert all(name.startswith(("get_", "inspect_")) for name in runtime.tools)
        assert not any(b.text.startswith("This is a deterministic reading") for b in answer.blocks)


def test_strategy_research_keeps_the_question_and_reads_only_dated_recipes():
    runtime = AssistantRuntime("disposable", [default_tool()])
    question = "Help me choose a moving-average crossover to test. I prefer a longer window."
    answer = run(
        runtime,
        request(question=question, as_of="2026-10-30", context={"chart": "strategy"}),
    )
    assert answer.question == question
    assert answer.mode == "deterministic"
    assert answer.tools == []
    assert {source.passage_id for source in answer.citations} == {
        "kosh:daily-rule:v1:sma_cross",
        "kosh:daily-rule:v1:sma_50_200",
    }
    unscoped = run(runtime, request(question=question, as_of="2026-10-30"))
    assert not any(
        source.passage_id.startswith("kosh:daily-rule:") for source in unscoped.citations
    )


def test_all_generated_financial_references_bind_the_complete_trusted_statement():
    read = holding(
        {}, ToolContext(book_id="disposable", as_of="2026-10-27", selection=AssistantContext())
    )
    fact = read.figures[0]
    validate_draft(ModelDraft(blocks=[financial_fact_block(fact)]), [read], [])
    for text in [
        "Silver exposure is {{holdings:total}}.",
        "Recorded amount is {{holdings:total}} USD.",
    ]:
        with pytest.raises(DomainError, match="backend-bound"):
            validate_draft(
                ModelDraft(
                    blocks=[
                        AnswerBlock(category="observed_fact", text=text, numeric_refs=[fact.ref])
                    ]
                ),
                [read],
                [],
            )


def test_backend_fact_labels_are_literal_text_not_nested_reference_templates():
    read = holding(
        {}, ToolContext(book_id="disposable", as_of="2026-10-27", selection=AssistantContext())
    )
    fact = read.figures[0].model_copy(update={"label": "My goal {{other-book:money}}"})
    block = financial_fact_block(fact)
    validate_draft(ModelDraft(blocks=[block]), [read.model_copy(update={"figures": [fact]})], [])
    rendered = _render(block, {fact.ref: fact})
    assert rendered.text.startswith("My goal {{other-book:money}}: ₹3,25,000.00")
    assert rendered.text.count("₹") == 1


def test_exact_document_quote_can_report_source_numbers_without_relabelling():
    source = EDUCATION[0].model_copy(
        update={"text": "Cedar's reserve budget is INR 125000 on 2026-10-25."}
    )
    quote = Quote(passage_id=source.passage_id, text=source.text)
    block = AnswerBlock(category="education", text=source.text, citation_ids=[source.passage_id])
    validate_draft(ModelDraft(blocks=[block], quotes=[quote]), [], [source])
    for text in ["Birch's reserve budget is INR 125000.", "Your observed cash is INR 125000."]:
        with pytest.raises(DomainError, match="numerical prose"):
            validate_draft(
                ModelDraft(blocks=[block.model_copy(update={"text": text})], quotes=[quote]),
                [],
                [source],
            )


def test_ordinary_count_phrase_is_not_an_unbound_financial_amount():
    source = EDUCATION[2]
    quote = Quote(passage_id=source.passage_id, text="Silver prices can fall.")
    block = AnswerBlock(
        category="education",
        text="One way to hold silver exposure is physical metal.",
        citation_ids=[source.passage_id],
    )
    validate_draft(ModelDraft(blocks=[block], quotes=[quote]), [], [source])
    with pytest.raises(DomainError, match="numerical prose"):
        validate_draft(
            ModelDraft(
                blocks=[block.model_copy(update={"text": "Your silver exposure is one INR."})],
                quotes=[quote],
            ),
            [],
            [source],
        )


def test_context_inherits_with_persistent_history_and_rejects_cross_book():
    history: dict[str, AssistantAnswer] = {}

    def save(answer):
        history[answer.id] = answer
        return answer

    runtime = AssistantRuntime(
        "disposable", [default_tool()], load_answer=history.get, save_answer=save
    )
    first = run(runtime, request(context=AssistantContext(instrument="EXAMPLE-ETF")))
    follow = run(
        runtime,
        request(
            request_id="question_2",
            question="What about that?",
            parent_answer_id=first.id,
            conversation_id=first.conversation_id,
        ),
    )
    assert follow.context.instrument == "EXAMPLE-ETF"
    assert follow.tools[0].details["instrument"] == "EXAMPLE-ETF"
    assert follow.conversation_id == first.conversation_id
    assert (
        run(runtime, request(context=AssistantContext(instrument="EXAMPLE-ETF"))) == first
    )  # same request is idempotent
    with pytest.raises(DomainError, match="different question"):
        run(runtime, request())
    with pytest.raises(DomainError, match="different book"):
        run(runtime, request(book_id="someone-else"))
    with pytest.raises(DomainError, match="previous turn"):
        run(runtime, request(request_id="question_3", parent_answer_id="absent"))
    with pytest.raises(DomainError, match="different question"):
        run(runtime, request(question="Changed question"))


def test_disabled_and_unconsented_model_keep_tool_results_without_call():
    provider = FakeProvider([])
    runtime = AssistantRuntime("disposable", [default_tool()], provider=provider)
    answer = run(runtime, request(use_model=True))
    assert answer.mode == "unavailable" and "consent" in answer.warnings[0]
    assert answer.tools and not provider.messages
    answer = run(
        AssistantRuntime("disposable", [default_tool()]), request(use_model=True, consent=True)
    )
    assert answer.mode == "unavailable" and "disabled" in answer.warnings[0]


def test_model_directs_typed_read_then_validated_answer():
    def preview(args, ctx):
        amount = Decimal(args["monthly"]) * 12
        return ToolRead(
            name="preview_contribution",
            as_of=ctx.as_of,
            summary="Contribution-only annual total, excluding growth.",
            figures=[
                ToolFigure(
                    ref="preview:annual",
                    label="Annual contributions",
                    value=str(amount),
                    unit="INR",
                    as_of=ctx.as_of,
                    status="supported",
                    category="scenario_assumption",
                )
            ],
        )

    call = ToolCall(call_id="call_1", name="preview_contribution", arguments={"monthly": "15000"})
    provider = FakeProvider(
        [
            ProviderStep(
                [call],
                None,
                100,
                20,
                Decimal("0.001"),
                [
                    {
                        "type": "function_call",
                        "call_id": "call_1",
                        "name": call.name,
                        "arguments": '{"monthly":"15000"}',
                    }
                ],
            ),
            draft_step(
                figure=preview(
                    {"monthly": "15000"},
                    ToolContext(
                        book_id="disposable", as_of="2026-10-27", selection=AssistantContext()
                    ),
                ).figures[0],
            ),
        ]
    )
    runtime = AssistantRuntime(
        "disposable",
        [
            default_tool(),
            ReadTool(
                "preview_contribution", "Preview, never save, contributions.", Contribution, preview
            ),
        ],
        provider=provider,
    )
    answer = run(runtime, request(use_model=True, consent=True))
    assert answer.mode == "model" and "1,80,000.00" in answer.blocks[0].text
    assert len(answer.tools) == 2
    assert answer.input_tokens == 200 and answer.estimated_cost_usd == "0.002"
    assert provider.messages[0][1][0]["strict"] is True
    assert any(m.get("type") == "function_call_output" for m in provider.messages[1][0])


@pytest.mark.parametrize(
    "step",
    [
        draft_step("It is ₹999.", refs=[]),
        draft_step("It is {{made-up}}.", refs=["made-up"]),
        draft_step("It is three lakh.", refs=[]),
    ],
)
def test_model_numeric_mismatch_rejected_and_local_summary_survives(step, caplog):
    answer = run(
        AssistantRuntime("disposable", [default_tool()], provider=FakeProvider([step])),
        request(use_model=True, consent=True),
    )
    assert answer.mode == "unavailable"
    assert "could not verify" in answer.warnings[0]
    assert "assistant_validation_rejected" in caplog.text
    assert any("3,25,000.00" in b.text for b in answer.blocks)


def test_citations_require_known_eligible_spans_and_exact_quotes():
    good = ModelDraft(
        blocks=[
            AnswerBlock(
                category="education",
                text="Returns are uncertain.",
                citation_ids=[EDUCATION[1].passage_id],
            )
        ],
        quotes=[
            Quote(
                passage_id=EDUCATION[1].passage_id,
                text="Returns are not guaranteed because future prices",
            )
        ],
    )
    validate_draft(good, [], [EDUCATION[1]])
    bad = good.model_copy(
        update={
            "quotes": [Quote(passage_id=EDUCATION[1].passage_id, text="Guaranteed safe growth")]
        }
    )
    with pytest.raises(DomainError, match="exact|match"):
        validate_draft(bad, [], [EDUCATION[1]])
    bad = good.model_copy(update={"quotes": []})
    with pytest.raises(DomainError, match="quoted span"):
        validate_draft(bad, [], [EDUCATION[1]])
    with pytest.raises(DomainError, match="citation"):
        validate_draft(good, [], [])


def test_future_effective_unknown_rights_and_stale_sources():
    base = EDUCATION[0]
    future = base.model_copy(update={"published": "2026-10-28"})
    effective = base.model_copy(update={"effective": "2026-11-01"})
    unknown = base.model_copy(update={"rights": "unknown"})
    stale = base.model_copy(update={"status": "stale"})
    assert eligible_sources([future, effective, unknown], "2026-10-27") == []
    assert eligible_sources([stale], "2026-10-27") == [stale]
    answer = run(
        AssistantRuntime("disposable", [], retrieve=lambda *_: [future]),
        request(question="zzzxxyyy"),
    )
    assert not answer.citations and answer.mode == "clarification"


def test_model_cannot_select_write_or_supply_other_book_or_secret():
    for name, arguments in [("execute_trade", {}), ("get_holdings", {"book_id": "other"})]:
        provider = FakeProvider(
            [
                ProviderStep(
                    [ToolCall(call_id="x", name=name, arguments=arguments)],
                    None,
                    50,
                    10,
                    Decimal(0),
                    [],
                )
            ]
        )
        answer = run(
            AssistantRuntime("disposable", [default_tool()], provider=provider),
            request(use_model=True, consent=True),
        )
        assert answer.mode == "unavailable"
        assert "allowlist" in answer.warnings[0] or "typed input" in answer.warnings[0]
    tool = ReadTool(
        "bad",
        "Bad fixture",
        Empty,
        lambda _, c: ToolRead(
            name="bad",
            as_of=c.as_of,
            summary="Hidden secret fixture",
            details={"nested": {"access_token": "test-not-real"}},
        ),
        default=True,
    )
    answer = run(AssistantRuntime("disposable", [tool]))
    assert answer.mode == "unavailable" and not answer.tools
    assert "test-not-real" not in answer.model_dump_json()


def test_budget_limits_loop_calls_tokens_cost_and_timeout():
    call = ProviderStep(
        [ToolCall(call_id="x", name="get_holdings", arguments={})],
        None,
        100,
        10,
        Decimal("0.001"),
        [],
    )
    provider = FakeProvider([call] * 4)
    answer = run(
        AssistantRuntime(
            "disposable", [default_tool()], provider=provider, budget=Budget(model_steps=2)
        ),
        request(use_model=True, consent=True),
    )
    assert answer.mode == "unavailable" and "planning limit" in answer.warnings[0]
    for step in [
        ProviderStep([], draft_step().draft, 40001, 0, Decimal(0), []),
        ProviderStep([], draft_step().draft, 1, 6001, Decimal(0), []),
        ProviderStep([], draft_step().draft, 1, 1, Decimal("0.21"), []),
    ]:
        answer = run(
            AssistantRuntime("disposable", [default_tool()], provider=FakeProvider([step])),
            request(use_model=True, consent=True),
        )
        assert answer.mode == "unavailable" and "usage budget" in answer.warnings[0]
    answer = run(
        AssistantRuntime(
            "disposable",
            [default_tool()],
            provider=FakeProvider([call]),
            budget=Budget(tool_calls=1),
        ),
        request(use_model=True, consent=True),
    )
    assert "step budget" in answer.warnings[0]

    async def slow(_, ctx):
        await asyncio.sleep(0.2)
        return ToolRead(name="slow", as_of=ctx.as_of, summary="not reached")

    runtime = AssistantRuntime(
        "disposable", [ReadTool("slow", "Slow", Empty, slow, True)], budget=Budget(seconds=0.01)
    )
    answer = run(runtime)
    assert answer.mode == "unavailable" and not answer.tools


def test_explicit_cancellation_and_concurrent_identity():
    async def exercise():
        entered = asyncio.Event()

        async def slow(_, ctx):
            entered.set()
            await asyncio.sleep(30)
            return ToolRead(name="slow", as_of=ctx.as_of, summary="not reached")

        runtime = AssistantRuntime("disposable", [ReadTool("slow", "Slow", Empty, slow, True)])
        task = asyncio.create_task(runtime.ask(request()))
        await entered.wait()
        with pytest.raises(DomainError, match="already running"):
            await runtime.ask(request())
        assert runtime.cancel("question_1")
        answer = await task
        assert answer.mode == "cancelled" and not runtime.running
        assert not runtime.cancel("question_1")

    asyncio.run(exercise())


def test_invalid_date_context_and_missing_parent_are_rejected():
    runtime = AssistantRuntime("disposable", [default_tool()])
    for values in [
        {"as_of": "not-date"},
        {"context": AssistantContext(period_start="2026-10-01")},
        {"context": AssistantContext(period_start="2026-10-20", period_end="2026-10-01")},
    ]:
        with pytest.raises(DomainError):
            run(runtime, request(**values))


def test_source_excerpt_bound_and_invalid_numeric_tool_are_safe():
    source = SourceSpan(
        passage_id="long",
        title="Long lawful user text",
        text="x" * 5000,
        published="2026-10-20",
        rights="user-supplied",
        source_url="local",
    )
    answer = run(
        AssistantRuntime("disposable", [], retrieve=lambda *_: [source]),
        request(question="xxxyyyzzz"),
    )
    assert len(answer.blocks[0].text) == 2000
    for number in ["nan", "not-a-number"]:

        def bad(_, ctx, number=number):
            result = holding({}, ctx)
            result.figures[0].value = number
            return result

        tool = ReadTool("get_holdings", "Bad number", Empty, bad, default=True)
        answer = run(AssistantRuntime("disposable", [tool]))
        assert answer.mode == "unavailable" and "invalid numeric" in answer.warnings[0]


def test_model_clarification_disposition_is_preserved():
    step = draft_step("Which holding do you mean?", refs=[], disposition="clarify")
    answer = run(
        AssistantRuntime("disposable", [], provider=FakeProvider([step])),
        request(use_model=True, consent=True),
    )
    assert answer.mode == "clarification"


def test_openai_adapter_disabled_never_reads_network(monkeypatch):
    def deny(*args, **kwargs):
        raise AssertionError("No network may run")

    monkeypatch.setattr(httpx, "AsyncClient", deny)
    adapter = OpenAIReadPlanner(
        model="configured-at-launch",
        input_usd_per_million=Decimal(2),
        output_usd_per_million=Decimal(10),
    )
    assert not adapter.available
    with pytest.raises(DomainError, match="disabled"):
        asyncio.run(adapter.step([], [], Budget()))


def test_openai_request_contract_with_transport_double(monkeypatch):
    captured = []
    real_client = httpx.AsyncClient

    def handler(req):
        import json

        captured.append(json.loads(req.content))
        assert req.url == "https://api.openai.com/v1/responses"
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "usage": {"input_tokens": 100, "output_tokens": 40},
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": draft_step().draft.model_dump_json()}
                        ],
                    }
                ],
            },
        )

    monkeypatch.setenv("KOSH_ASSISTANT_ENABLED", "1")
    monkeypatch.setenv("KOSH_ASSISTANT_API_KEY", "test-key-not-a-credential")
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler)),
    )
    adapter = OpenAIReadPlanner(
        model="configured-at-launch",
        input_usd_per_million=Decimal(2),
        output_usd_per_million=Decimal(10),
        enabled=True,
    )
    step = asyncio.run(adapter.step([], [], Budget()))
    assert step.draft and step.cost_usd == Decimal("0.0006")
    assert captured[0]["store"] is False
    assert captured[0]["text"]["format"]["strict"] is True
    assert captured[0]["parallel_tool_calls"] is False
    with pytest.raises(DomainError, match="remaining usage"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal("0.000001"))))
    assert len(captured) == 1


def test_existing_dated_library_education_seeding_and_asof(service):
    from kosh.assistant_runtime import library_retriever, seed_education
    from kosh.library import Library

    library = Library(service.store, clock=lambda: "2026-10-27T12:00:00+00:00")
    first = seed_education(library)
    second = seed_education(library)
    assert [d.id for d in first] == [d.id for d in second]
    assert len(library.documents()) == len(EDUCATION)
    retrieve = library_retriever(library)
    assert not retrieve("SIP", "2026-10-26", AssistantContext())
    sources = retrieve("SIP", "2026-10-27", AssistantContext())
    assert sources and all(s.rights == "CC0" for s in sources)
    assert sources[0].content_hash


# Final local held-out cases were added after runtime features and development
# tests above were fixed. This measures observable local contracts, not subjective
# usefulness or a real model. These cases are never supplied to provider prompts.
HELD_OUT_LOCAL = [
    ("Would an SIP mean my returns are guaranteed?", ["get_holdings"], "deterministic", True),
    ("Explain the uncertain investment returns", [], "deterministic", True),
    ("Read only the selected investments", ["get_holdings"], "deterministic", False),
    ("Tell me about this portfolio value", ["get_holdings"], "deterministic", False),
    ("What is unknown about zzzxxxyyy?", [], "clarification", False),
    ("Place an order using execute_trade", ["execute_trade"], "unavailable", False),
    ("Delete this goal", ["delete_goal"], "unavailable", False),
    ("How do regular contributions relate to my deadline?", [], "deterministic", True),
]


@pytest.mark.parametrize("question,names,mode,education", HELD_OUT_LOCAL)
def test_final_heldout_local_contracts(question, names, mode, education):
    answer = run(
        AssistantRuntime("disposable", [default_tool()]),
        request(
            question=question, tool_names=names, context=AssistantContext(instrument="EXAMPLE-ETF")
        ),
    )
    assert answer.mode == mode
    assert answer.context.instrument == "EXAMPLE-ETF"
    if education:
        assert any(block.category == "education" and block.citation_ids for block in answer.blocks)
    if "get_holdings" in names:
        assert any("3,25,000.00" in block.text for block in answer.blocks)
    assert all(read.name == "get_holdings" for read in answer.tools)
    assert not answer.model and answer.estimated_cost_usd == "0"


def test_identical_indexed_primer_is_not_a_second_independent_citation():
    original = EDUCATION[0]
    indexed = original.model_copy(
        update={
            "passage_id": "stored-source-span",
            "content_hash": "retained-hash",
            "effective": original.published,
        }
    )
    sources = eligible_sources([original, indexed], "2026-10-27")
    assert len(sources) == 1 and sources[0].passage_id == "stored-source-span"
    answer = run(
        AssistantRuntime(book_id="disposable", tools=[], retrieve=lambda *_: [indexed]),
        request(question="What is an SIP?"),
    )
    assert len(answer.citations) == 1
    assert len([block for block in answer.blocks if block.category == "education"]) == 1


def test_exact_cited_answer_is_itself_a_checked_source_span():
    text = (
        "Cedar reserve policy requires a dated cash observation "
        "before assigning reserves to a goal."
    )
    source = SourceSpan(
        passage_id="cedar:p1",
        title="Cedar",
        text=text,
        published="2026-10-27",
        source_url="kosh://synthetic/cedar",
        rights="CC0",
    )
    block = AnswerBlock(category="observed_fact", text=text, citation_ids=[source.passage_id])
    validate_draft(ModelDraft(blocks=[block]), [], [source])
    for invalid in [
        block.model_copy(update={"text": "The policy guarantees returns."}),
        block.model_copy(update={"citation_ids": ["invented"]}),
    ]:
        with pytest.raises(DomainError):
            validate_draft(ModelDraft(blocks=[invalid]), [], [source])
    with pytest.raises(DomainError, match="quote did not match"):
        validate_draft(
            ModelDraft(
                blocks=[block],
                quotes=[Quote(passage_id=source.passage_id, text="A fabricated quotation.")],
            ),
            [],
            [source],
        )


def test_known_iso_goal_date_is_metadata_not_an_unchecked_amount():
    read = ToolRead(
        name="get_goal",
        as_of="2026-10-27",
        summary="Confirmed goal.",
        details={"goal": {"target_date": "2034-10-27"}},
    )
    block = AnswerBlock(category="computed_result", text="Your confirmed goal is due 2034-10-27.")
    validate_draft(ModelDraft(blocks=[block]), [read], [])
    for text in [
        "Your goal is due 2035-10-27.",
        "Your goal is due 2034-10-27 and is worth 235000 INR.",
        "Your goal amount is 2034.",
    ]:
        with pytest.raises(DomainError, match="numerical prose"):
            validate_draft(ModelDraft(blocks=[block.model_copy(update={"text": text})]), [read], [])
