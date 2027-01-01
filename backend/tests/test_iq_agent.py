"""IQ regressions through the production Ask endpoint and bounded provider seam."""

import json
from decimal import Decimal

import pytest
from kosh.assistant_runtime import AssistantRuntime, ProviderStep, ReadTool, ToolCall, ToolContext
from kosh.iq_agent import draft_from_reply, synthesis_messages
from test_assistant_runtime import Empty, default_tool, holding, request, run
from test_companion_assistant import ask, post
from test_dialogue import dialogue, narrative  # noqa: F401
from test_routing import preview_input, result_figures

pytestmark = pytest.mark.usefixtures("december")


def test_compound_question_preserves_the_authoritative_selected_draft(dialogue):  # noqa: F811
    client, state, turn = dialogue
    journey = turn("How are things going with my investments?", {"screen": "overview"})
    draft = preview_input(state)
    draft["plan"]["monthly"] = str(Decimal(state["plan"]["monthly"]) + Decimal("5000"))
    preview = post(client, "/goals/preview", {**draft, "compare_saved": True}).json()
    point = preview["points"][-2]
    selected_date = point["date"]
    saved_point = next(row for row in preview["saved_path"] if row["date"] == selected_date)
    response = ask(
        client,
        state,
        question=(
            "Which issue should I address first? Compare contributing ₹5,000 more each month "
            "with my saved plan at this date."
        ),
        context={"screen": "scenario", "chart": "goal-path", "selected_date": selected_date},
        scenario_draft=draft,
        conversation_id=journey["conversation_id"],
        parent_answer_id=journey["id"],
        tool_names=["get_scenario"],
    )
    assert response.is_success, response.text
    answer = response.json()
    facts = result_figures(answer)
    assert answer["conversation_id"] == journey["conversation_id"]
    assert answer["context"]["scenario_snapshot"]
    assert answer["mode"] == "deterministic"
    assert "factsheet" not in narrative(answer)
    assert Decimal(facts["scenario:point_delta"]["value"]) == (
        Decimal(point["scenario"]) - Decimal(saved_point["scenario"])
    )
    after = client.get("/api/companion").json()
    assert all(after[k] == state[k] for k in ("portfolio", "plan", "active_goal", "scenarios"))


@pytest.mark.parametrize("failure", [None, "arbitrary_tool", "extra_round", "bad_number"])
def test_iq_bounds_native_reads_and_preserves_facts_on_failed_synthesis(failure):
    requests = []
    reads = []

    def read(args: dict, ctx: ToolContext):
        reads.append((args, ctx.book_id))
        return holding(args, ctx)

    class Provider:
        model = "test-double"
        available = True

        async def step(self, messages, definitions, remaining):
            requests.append((list(messages), list(definitions)))
            if len(requests) == 1:
                assert "eligible_insights" not in json.loads(messages[1]["content"])
                calls = [
                    ToolCall(call_id=identity, name="get_holdings", arguments={})
                    for identity in ("read_first", "read_second")
                ]
                if failure == "arbitrary_tool":
                    calls[1] = calls[1].model_copy(update={"name": "read_journal"})
                return ProviderStep(calls, None, 100, 30, Decimal(0), [])
            if failure == "extra_round":
                call = ToolCall(call_id="read_again", name="get_holdings", arguments={})
                return ProviderStep([call], None, 100, 30, Decimal(0), [])
            _, user = synthesis_messages(messages)
            assert json.loads(user["content"])["eligible_insights"] == ["check_records"]
            draft = draft_from_reply(
                json.dumps(
                    {
                        "insights": ["check_records"] if failure != "bad_number" else ["profit"],
                        "refs": ["holdings:total"],
                    }
                ),
                messages,
            )
            return ProviderStep([], draft, 90, 25, Decimal(0), [], self.model)

    runtime = AssistantRuntime(
        "disposable",
        [
            ReadTool("get_holdings", "Read dated held amounts", Empty, read),
            ReadTool("read_journal", "Private test sentinel", Empty, read),
        ],
        provider=Provider(),
        model_first=True,
    )
    answer = run(
        runtime,
        request(
            question="Where might I start with my holdings?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
        ),
    )
    assert {definition["name"] for definition in requests[0][1]} == {"get_holdings"}
    assert json.loads(requests[0][0][1]["content"])["task"] == "iq_financial"
    if failure == "arbitrary_tool":
        assert len(requests) == 1 and not reads and not answer.tools
    else:
        assert len(requests) == 2 and not requests[1][1]
        assert reads == [({}, "disposable")]
        assert answer.tools[0].figures[0].value == "325000.00"
        assert any("₹3,25,000.00" in block.text for block in answer.blocks)
        serialized = json.dumps(requests[1][0])
        assert "book_id" not in serialized and "disposable" not in serialized
        assert "read_first" in serialized and "read_second" in serialized
    assert answer.mode == ("unavailable" if failure else "model")
    assert answer.actual_model == (None if failure else "test-double")
    assert all("25%" not in block.text for block in answer.blocks)


def test_iq_carries_checked_interpretation_without_forwarding_local_question():
    previous_runtime = AssistantRuntime("disposable", [default_tool()])
    previous = run(previous_runtime, request(question="Review my portfolio"))
    assert previous.tools and not previous.actual_model
    previous = previous.model_copy(
        update={
            "blocks": [
                previous.blocks[0].model_copy(
                    update={
                        "category": "limitation",
                        "text": "This balance does not establish historical performance.",
                        "numeric_refs": [],
                    },
                ),
            ],
        },
    )

    class Provider:
        model = "test-double"
        available = True

        async def step(self, messages, definitions, remaining):
            envelope = json.loads(messages[1]["content"])
            assert envelope["prior"]["question"] is None
            assert envelope["prior"]["answer"] == [
                "This balance does not establish historical performance."
            ]
            reply = draft_from_reply(
                '{"insights":["check_records"],"refs":["holdings:total"]}',
                messages,
            )
            return ProviderStep([], reply, 110, 24, Decimal(0), [], self.model)

    runtime = AssistantRuntime(
        "disposable",
        [default_tool()],
        provider=Provider(),
        model_first=True,
        load_answer=lambda identity: previous if identity == previous.id else None,
    )
    result = run(
        runtime,
        request(
            request_id="question_2",
            question="Why does that matter?",
            parent_answer_id=previous.id,
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
        ),
    )
    assert result.mode == "model"
    assert "Check the dates and missing records" in result.blocks[0].text


def test_iq_binds_known_subtotal_separately_from_missing_cash():
    def read(args: dict, ctx: ToolContext):
        result = holding(args, ctx)
        figure = result.figures[0]
        return result.model_copy(
            update={
                "figures": [
                    figure.model_copy(
                        update={
                            "ref": "portfolio:subtotal",
                            "label": "Known portfolio subtotal",
                            "status": "partial",
                        }
                    ),
                    figure.model_copy(
                        update={
                            "ref": "portfolio:cash",
                            "label": "Known cash",
                            "value": None,
                            "status": "missing",
                        }
                    ),
                ],
            }
        )

    class Provider:
        model = "test-double"
        available = True

        async def step(self, messages, definitions, remaining):
            reply = draft_from_reply(
                '{"insights":[],"refs":["portfolio:subtotal","portfolio:cash"]}', messages
            )
            return ProviderStep([], reply, 110, 24, Decimal(0), [], self.model)

    runtime = AssistantRuntime(
        "disposable",
        [ReadTool("get_holdings", "Read dated holdings in the current book.", Empty, read)],
        provider=Provider(),
        model_first=True,
    )
    answer = run(
        runtime,
        request(
            question="How much can we actually verify here?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
            tool_names=["get_holdings"],
        ),
    )
    assert answer.mode == "model"
    assert answer.blocks[0].text.startswith("Known portfolio subtotal: ₹3,25,000.00 (partial)")
    assert answer.blocks[1].text.startswith("Known cash: not known")


@pytest.mark.parametrize("insight", ["contribution_effect", "goal_shortfall", "unknown_returns"])
def test_iq_synthesis_only_advertises_insights_supported_by_the_comparison(insight):
    ref = "comparison:sample:difference"

    def compare(args, ctx):
        result = holding(args, ctx)
        figure = result.figures[0].model_copy(
            update={
                "ref": ref,
                "label": "Projection difference",
                "category": "scenario_assumption",
                "value": "470000.00",
            }
        )
        return result.model_copy(update={"name": "compare_contribution", "figures": [figure]})

    class Provider:
        model = "test-double"
        available = True

        async def step(self, messages, definitions, remaining):
            developer, user = synthesis_messages(messages)
            assert "eligible_insights" in developer["content"]
            assert set(json.loads(user["content"])["eligible_insights"]) == {
                "contribution_effect",
                "contribution_direction",
                "projection_limits",
            }
            reply = draft_from_reply(json.dumps({"insights": [insight], "refs": [ref]}), messages)
            return ProviderStep([], reply, 100, 25, Decimal(0), [], self.model)

    runtime = AssistantRuntime(
        "disposable",
        [ReadTool("compare_contribution", "Compare monthly amounts.", Empty, compare)],
        provider=Provider(),
        model_first=True,
    )
    answer = run(
        runtime,
        request(
            question="What changes between these projections?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
            tool_names=["compare_contribution"],
        ),
    )
    assert answer.mode == ("model" if insight == "contribution_effect" else "unavailable")
    assert any("₹4,70,000.00" in block.text for block in answer.blocks)


@pytest.mark.parametrize("with_comparison", [False, True])
def test_iq_result_labels_saved_goal_figures_next_to_alternative_projection(with_comparison):
    gap = "goal:gap"
    endpoint = "goal:endpoint"
    alternative = "comparison:sample:new_value"

    def read(name, facts):
        def checked(args, ctx):
            result = holding(args, ctx)
            return result.model_copy(
                update={
                    "name": name,
                    "figures": [
                        result.figures[0].model_copy(
                            update={
                                "ref": ref,
                                "label": label,
                                "value": amount,
                                "category": "scenario_assumption",
                            }
                        )
                        for ref, label, amount in facts
                    ],
                }
            )

        return ReadTool(name, "Read checked projection results.", Empty, checked)

    class Provider:
        model = "test-double"
        available = True

        async def step(self, messages, definitions, remaining):
            refs = ([alternative] if with_comparison else []) + [gap, endpoint]
            reply = draft_from_reply(json.dumps({"insights": [], "refs": refs}), messages)
            return ProviderStep([], reply, 100, 25, Decimal(0), [], self.model)

    tools = [
        read(
            "get_goal",
            [
                (gap, "Gap at the deadline", "910000.00"),
                (endpoint, "Value at fixed deadline 2034-10-27", "1590000.00"),
            ],
        ),
    ]
    if with_comparison:
        tools.append(
            read(
                "compare_contribution",
                [(alternative, "Alternative projection on 2034-10-27", "2060000.00")],
            )
        )
    runtime = AssistantRuntime(
        "disposable",
        tools,
        provider=Provider(),
        model_first=True,
    )
    answer = run(
        runtime,
        request(
            question="Explain the goal figures.",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
            tool_names=["get_goal"] + (["compare_contribution"] if with_comparison else []),
        ),
    )
    prefix = "Saved plan · " if with_comparison else ""
    rendered = {block.numeric_refs[0]: block.text for block in answer.blocks if block.numeric_refs}
    assert answer.mode == "model"
    assert rendered[gap].startswith(f"{prefix}Gap at the deadline: ₹9,10,000.00")
    assert rendered[endpoint].startswith(
        f"{prefix}Value at fixed deadline 2034-10-27: ₹15,90,000.00"
    )
    if with_comparison:
        assert rendered[alternative].startswith(
            "Alternative projection on 2034-10-27: ₹20,60,000.00"
        )
    assert answer.tools[0].figures[0].label == "Gap at the deadline"


def test_iq_resolved_monthly_change_calculates_before_one_hosted_step():
    from kosh.companion_assistant import ContributionRead

    ref = "comparison:sample:difference"
    calls = []

    def compare(args, ctx):
        calls.append(args)
        result = holding(args, ctx)
        figure = result.figures[0].model_copy(update={"ref": ref, "value": "470000.00"})
        return result.model_copy(update={"name": "compare_contribution", "figures": [figure]})

    class Provider:
        model = "test-double"
        available = True

        async def step(self, messages, definitions, remaining):
            assert not definitions
            assert len(calls) == 1 and calls[0]["baseline"] == "confirmed"
            assert Decimal(calls[0]["monthly_delta"]) == Decimal("5000")
            reply = draft_from_reply(
                json.dumps({"insights": ["contribution_effect"], "refs": [ref]}), messages
            )
            return ProviderStep([], reply, 100, 25, Decimal(0), [], self.model)

    result = run(
        AssistantRuntime(
            "disposable",
            [ReadTool("compare_contribution", "Compare plans.", ContributionRead, compare)],
            provider=Provider(),
            model_first=True,
        ),
        request(
            question="What if I add ₹5,000 more per month?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
        ),
    )
    assert result.mode == "model"
    assert len(result.tools) == 1
    assert any("₹4,70,000.00" in block.text for block in result.blocks)


@pytest.mark.parametrize(
    "explanation",
    [
        "An SIP, or systematic investment plan, is an arrangement "
        "to invest a chosen amount regularly.",
        "A fixed contribution guarantees returns.",
        "Regular investing does not guarantee a return.",
    ],
)
def test_iq_general_education_synthesizes_once_without_book_reads(explanation):
    calls = []

    class Provider:
        model = "test-double"
        available = True

        async def step(self, messages, definitions, remaining):
            calls.append(1)
            assert not definitions
            assert "holdings:total" not in json.dumps(messages)
            reply = draft_from_reply(json.dumps({"sentences": [explanation]}), messages)
            return ProviderStep([], reply, 100, 25, Decimal(0), [], self.model)

    result = run(
        AssistantRuntime("disposable", [default_tool()], provider=Provider(), model_first=True),
        request(
            question="What is a SIP?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
        ),
    )
    assert calls == [1]
    assert not result.tools
    if not explanation.startswith("An SIP"):
        assert result.mode == "unavailable"
        assert all(block.text != explanation for block in result.blocks)
    else:
        assert result.mode == "model"
        assert result.blocks[0].text == explanation
        assert result.blocks[0].citation_ids
