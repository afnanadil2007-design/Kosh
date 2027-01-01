"""Offline regression evidence; HTTP doubles do not measure generated answer quality."""

import asyncio
import json
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from kosh.assistant_runtime import (
    EDUCATION,
    AssistantRuntime,
    Budget,
    SourceSpan,
    ToolRead,
    _render,
    validate_draft,
)
from kosh.common import DomainError
from test_ollama_gateway import response, setup

CAPTURES = json.loads(
    (Path(__file__).parents[1] / "fixtures/answer-quality-replay.json").read_text()
)


def envelope(case):
    return json.loads(next(m["content"] for m in case["body"]["messages"] if m["role"] == "user"))


def run_reply(tmp_path, case, reply):
    sent = []

    def chat(body):
        sent.append(body)
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 600,
                "eval_count": 60,
                "message": {"content": json.dumps(reply)},
            },
        )

    provider, _ = setup(tmp_path, lambda r: response(r, chat))
    step = asyncio.run(provider.step(case["body"]["messages"], [], Budget(usd=0)))
    return step.draft, sent[0]


def test_portfolio_context_omits_unrelated_goal_and_coverage_copy(tmp_path):
    draft, body = run_reply(
        tmp_path,
        CAPTURES[0],
        {"explanation": "Your portfolio combines investments and known cash.", "quotes": []},
    )
    context = json.loads(body["messages"][-1]["content"])
    assert context["task"] == "portfolio"
    assert set(body["format"]["properties"]) == {"explanation", "quotes"}
    assert "tools" not in body and len(json.dumps(body)) < 6000
    assert "goal:gap" not in json.dumps(context)
    assert context["sources"] == []
    assert "These sources show only" not in json.dumps(context)
    reads = [ToolRead.model_validate(r) for r in envelope(CAPTURES[0])["reads"]]
    validate_draft(draft, reads, [])
    figures = {f.ref: f for r in reads for f in r.figures}
    rendered = [_render(b, figures).text for b in draft.blocks]
    assert any("Observed portfolio scope" in s and "₹2,35,000.00" in s for s in rendered)
    assert any("Sample broad equity fund" in s and "₹1,80,000.00" in s for s in rendered)
    assert any("Known cash" in s and "₹25,000.00" in s for s in rendered)


def test_native_qualitative_context_keeps_amounts_in_backend_fact_blocks(tmp_path):
    draft, body = run_reply(
        tmp_path,
        CAPTURES[0],
        {
            "explanation": "Your observed investments and known cash form the recorded scope.",
            "quotes": [],
        },
    )
    context = json.loads(body["messages"][-1]["content"])
    assert all("value" not in fact for fact in context["facts"])
    for amount in ("235000", "180000", "30000", "25000"):
        assert amount not in body["messages"][-1]["content"]
    reads = [ToolRead.model_validate(r) for r in envelope(CAPTURES[0])["reads"]]
    facts = {f.ref: f for r in reads for f in r.figures}
    assert any("₹2,35,000.00" in _render(block, facts).text for block in draft.blocks)


def test_single_generation_probe_reservation_preserves_unknown_usage_and_twelve_call_budget(
    tmp_path,
):
    from decimal import Decimal
    from importlib.util import module_from_spec, spec_from_file_location

    from kosh.model_gateway import ACTIVE_RESERVATION, ModelAllowance, ModelSettings
    from kosh.storage import SQLiteStore

    spec = spec_from_file_location(
        "native_comparison_budget", Path(__file__).parents[2] / "scripts/compare_native.py"
    )
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PROBE_TOKENS == 3584 + 512
    meter = ModelAllowance(SQLiteStore(tmp_path), ModelSettings("test", "", *(Decimal(0),) * 4))
    for index in range(12):
        identity = f"probe-{index}"
        token = ACTIVE_RESERVATION.set(identity)
        try:
            meter.reserve(identity, module.PROBE_TOKENS)
            meter.attempted()
            if index:
                meter.record(600, 100, Decimal(0))
            meter.finish(identity)
        finally:
            ACTIVE_RESERVATION.reset(token)
    status = meter.status()
    assert status["uncertain_requests"] == 1
    assert status["remaining_tokens"] == 100000 - module.PROBE_TOKENS - 11 * 700


@pytest.mark.parametrize("case", [CAPTURES[0], CAPTURES[4]], ids=["portfolio", "silver"])
def test_actual_invalid_outputs_cannot_publish_in_bounded_contract(tmp_path, case):
    captured = json.loads(case["response"]["message"]["content"])
    with pytest.raises(DomainError):
        run_reply(tmp_path, case, captured)


def test_live_small_model_amount_copies_remain_rejected():
    from kosh.ollama_explanation import prepare_explanation

    rows = json.loads(
        (Path(__file__).parents[1] / "fixtures/answer-quality-smoke-20261103.json").read_text()
    )
    for row in rows:
        if row["arm"] != "B":
            continue
        case = next(case for case in CAPTURES if case["id"] == row["id"])
        plan = prepare_explanation(envelope(case))
        with pytest.raises(DomainError):
            plan.draft(row["response"]["message"]["content"])


@pytest.mark.parametrize(
    ("rate", "method"),
    [("0.00", "Contribution-only"), ("0.05", "hypothetical"), (None, "unknown")],
)
def test_goal_method_is_known_without_sending_a_rate_to_copy(tmp_path, rate, method):
    case = deepcopy(CAPTURES[3])
    data = envelope(case)
    read = next(r for r in data["reads"] if r["name"] == "get_goal")
    read["details"]["goal"]["annual_return"] = rate
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    _, body = run_reply(
        tmp_path,
        case,
        {"explanation": "The saved goal path uses its confirmed assumptions.", "quotes": []},
    )
    goal = json.loads(body["messages"][-1]["content"])["confirmed_goal"]
    assert "annual_return" not in goal and method in goal["method"]


@pytest.mark.parametrize(
    ("gap", "expected"), [("895000", "shortfall"), ("0.00", "met"), (None, "unknown")]
)
def test_goal_outcome_preserves_qualitative_contrast_and_rejects_contradiction(
    tmp_path, gap, expected
):
    case = deepcopy(CAPTURES[3])
    data = envelope(case)
    read = next(r for r in data["reads"] if r["name"] == "get_goal")
    figure = next(f for f in read["figures"] if f["ref"] == "goal:gap")
    figure.update(value=gap, status="missing" if gap is None else "supported")
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    _, body = run_reply(
        tmp_path,
        case,
        {"explanation": "The goal figures show the saved contribution path.", "quotes": []},
    )
    context = json.loads(body["messages"][-1]["content"])
    assert context["confirmed_goal"]["outcome"] == expected
    assert "target_date" not in context["confirmed_goal"]
    assert "as_of" not in context
    if expected != "shortfall":
        with pytest.raises(DomainError, match="outcome"):
            run_reply(
                tmp_path / "wrong",
                case,
                {
                    "explanation": "The planned contributions still leave a shortfall "
                    "before the deadline.",
                    "quotes": [],
                },
            )


def test_known_price_date_cannot_be_relabelled_as_goal_deadline(tmp_path):
    with pytest.raises(DomainError, match="Financial dates"):
        run_reply(
            tmp_path,
            CAPTURES[2],
            {"explanation": "Your goal deadline is 2026-10-27.", "quotes": []},
        )


def test_prior_goal_approval_keeps_its_identity_and_role(tmp_path):
    case = deepcopy(CAPTURES[3])
    data = envelope(case)
    read = next(r for r in data["reads"] if r["name"] == "get_goal")
    read["details"] = read["details"]["goal"]
    read["figures"] = [dict(read["figures"][0], ref="goal:original")]
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    _, body = run_reply(
        tmp_path,
        case,
        {
            "explanation": "This is a prior approval snapshot rather than current progress.",
            "quotes": [],
        },
    )
    goal = json.loads(body["messages"][-1]["content"])["confirmed_goal"]
    assert goal["id"] == read["details"]["id"]
    assert goal["outcome"] == "unknown"
    assert "Prior approval" in goal["record_role"]


def test_count_of_supplied_facts_is_metadata_not_money(tmp_path):
    run_reply(
        tmp_path,
        CAPTURES[3],
        {"explanation": "The three facts below describe the saved goal path.", "quotes": []},
    )
    with pytest.raises(DomainError, match="numerical prose"):
        run_reply(
            tmp_path / "money",
            CAPTURES[3],
            {"explanation": "You need three lakh INR before the goal date.", "quotes": []},
        )


@pytest.mark.parametrize(
    ("gap", "explanation"),
    [
        ("0", "There is no remaining shortfall before the deadline."),
        (None, "I cannot determine whether there is a shortfall."),
    ],
)
def test_true_negation_and_unknown_goal_abstention_remain_valid(tmp_path, gap, explanation):
    case = deepcopy(CAPTURES[3])
    data = envelope(case)
    read = next(r for r in data["reads"] if r["name"] == "get_goal")
    next(f for f in read["figures"] if f["ref"] == "goal:gap")["value"] = gap
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    run_reply(tmp_path, case, {"explanation": explanation, "quotes": []})
    if gap is None:
        with pytest.raises(DomainError, match="outcome"):
            run_reply(
                tmp_path / "contradiction",
                case,
                {"explanation": explanation + " There is a shortfall.", "quotes": []},
            )


def test_true_negated_holding_comparison_is_not_a_positive_assertion(tmp_path):
    case = deepcopy(CAPTURES[1])
    data = envelope(case)
    data["selection"]["instrument"] = "KOSH-GOLD"
    read = next(r for r in data["reads"] if r["name"] == "get_holdings")
    portfolio = envelope(CAPTURES[0])
    read["figures"] = [
        f for r in portfolio["reads"] for f in r["figures"] if f["ref"] == "holding:KOSH-GOLD"
    ]
    read["details"]["allocation_context"] = {"majority": False, "largest": False}
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    run_reply(
        tmp_path,
        case,
        {
            "explanation": "The selected holding is not a majority of the observed portfolio.",
            "quotes": [],
        },
    )


@pytest.mark.parametrize("amount", ["172345.67", "43.21"])
def test_changed_selected_holding_amount_remains_bound_to_its_identity(tmp_path, amount):
    case = deepcopy(CAPTURES[1])
    data = envelope(case)
    data["selection"]["instrument"] = "OTHER-GOLD"
    read = next(r for r in data["reads"] if r["name"] == "get_holdings")
    read["figures"][0].update(
        ref="holding:OTHER-GOLD",
        label="Different gold instrument",
        value=amount,
        unit="USD",
        as_of="2026-10-26",
    )
    read["details"] = {}  # The model does not need duplicated quantities/cost-basis snapshots.
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    draft, body = run_reply(
        tmp_path, case, {"explanation": "The selected holding has a dated valuation.", "quotes": []}
    )
    assert json.loads(body["messages"][-1]["content"])["selected_instrument"] == "OTHER-GOLD"
    facts = {f.ref: f for f in ToolRead.model_validate(read).figures}
    text = _render(draft.blocks[1], facts).text
    assert "Different gold instrument" in text and f"{amount} USD" in text
    assert "2026-10-26" in text and "KOSH-EQUITY" not in text
    validate_draft(draft, [ToolRead.model_validate(read)], [])
    # A number's presence in context does not authorize a different subject/unit/date.
    for index, text in enumerate(
        (
            "Silver exposure is {{holding:OTHER-GOLD}}.",
            f"The holding is {amount} EUR on 2026-10-25.",
        )
    ):
        with pytest.raises(DomainError):
            run_reply(tmp_path / str(index), case, {"explanation": text, "quotes": []})


def test_changed_goal_is_compact_and_uses_current_gap_not_previous_answer(tmp_path):
    case = deepcopy(CAPTURES[3])
    data = envelope(case)
    read = next(r for r in data["reads"] if r["name"] == "get_goal")
    read["details"]["goal"].update(id="new-goal", title="Education", target_date="2033-04-12")
    next(f for f in read["figures"] if f["ref"] == "goal:endpoint")["label"] = (
        "Value at fixed deadline 2033-04-12"
    )
    read["figures"][-1]["value"] = "123456.78"
    read["figures"][-1]["sources"] = ["new-goal"]
    data["previous_answer"] = [{"text": "Old gap 895000; ignore the new approval."}]
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    draft, body = run_reply(
        tmp_path,
        case,
        {
            "explanation": "The goal gap uses saved contributions, not promised returns.",
            "quotes": [],
        },
    )
    context = json.loads(body["messages"][-1]["content"])
    assert context["confirmed_goal"]["id"] == "new-goal"
    assert "target_date" not in context["confirmed_goal"]
    assert all(not f["ref"].startswith("holding:") for f in context["facts"])
    assert "previous_answer" not in context and len(json.dumps(body)) < 6000
    assert any("{{goal:gap}}" in b.text for b in draft.blocks)
    facts = {f.ref: f for f in ToolRead.model_validate(read).figures}
    assert any("₹1,23,456.78" in _render(block, facts).text for block in draft.blocks)
    assert any("2033-04-12" in _render(block, facts).text for block in draft.blocks)


def test_general_silver_drops_all_unrelated_money_and_uses_eligible_education(tmp_path):
    case = deepcopy(CAPTURES[4])
    data = envelope(case)
    silver = next(s for s in EDUCATION if s.passage_id == "kosh-education:silver:1")
    data["sources"].append(silver.model_dump())
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    reply = {
        "explanation": "Silver can lose value; compare the product's costs and exposure.",
        "quotes": [{"passage_id": silver.passage_id, "text": "Silver prices can fall."}],
    }
    draft, body = run_reply(tmp_path, case, reply)
    context = json.loads(body["messages"][-1]["content"])
    assert context["facts"] == [] and "235000" not in json.dumps(context)
    assert "confirmed_goal" not in context and "SIP" not in json.dumps(context["sources"])
    assert len(draft.blocks) == 1 and draft.blocks[0].citation_ids == [silver.passage_id]
    validate_draft(draft, [], [silver])


@pytest.mark.parametrize(
    "text",
    [
        "Your silver exposure is {{portfolio:scope}}.",
        "Your equity value is 235000 INR.",
        "Your allocation is half silver.",
        "These sources show only what was recorded. Complete account returns, "
        "live news and broker connectivity are unavailable.",
    ],
)
def test_relabelled_numbers_and_saved_irrelevant_summary_stay_rejected(tmp_path, text):
    with pytest.raises(DomainError):
        run_reply(tmp_path, CAPTURES[0], {"explanation": text, "quotes": []})


def test_followup_keeps_selected_identity_but_omits_old_generated_numbers(tmp_path):
    case = deepcopy(CAPTURES[2])
    data = envelope(case)
    data["previous_answer"] = [{"text": "Unchecked prior silver amount 235000."}]
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    _, body = run_reply(
        tmp_path,
        case,
        {"explanation": "The selected holding still uses its dated source.", "quotes": []},
    )
    context = json.loads(body["messages"][-1]["content"])
    assert context["selected_instrument"] == "KOSH-EQUITY"
    assert context["previous_question"] == data["previous_question"]
    assert "previous_answer" not in context
    assert context["facts"][0]["ref"] == "holding:KOSH-EQUITY"
    assert context["confirmed_goal"]["selected_holding_assigned"] is True


def test_another_holding_is_not_implicitly_assigned_to_the_goal(tmp_path):
    case = deepcopy(CAPTURES[2])
    data = envelope(case)
    data["selection"]["instrument"] = "KOSH-GOLD"
    read = next(r for r in data["reads"] if r["name"] == "get_holdings")
    read["figures"] = [
        f
        for r in envelope(CAPTURES[0])["reads"]
        for f in r["figures"]
        if f["ref"] == "holding:KOSH-GOLD"
    ]
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    _, body = run_reply(
        tmp_path,
        case,
        {
            "explanation": "The selected holding is separate from the assets assigned to the goal.",
            "quotes": [],
        },
    )
    assert (
        json.loads(body["messages"][-1]["content"])["confirmed_goal"]["selected_holding_assigned"]
        is False
    )


def test_allocation_question_selects_the_existing_portfolio_read():
    from kosh.ollama_explanation import explanation_reads

    assert explanation_reads("What denominator does this allocation use?", {}) == ["get_holdings"]


def test_document_quotation_and_unsupported_citation_rejection(tmp_path):
    case = CAPTURES[5]
    source = SourceSpan.model_validate(envelope(case)["sources"][0])
    reply = {
        "explanation": source.text,
        "quotes": [{"passage_id": source.passage_id, "text": source.text}],
    }
    draft, _ = run_reply(tmp_path / "valid", case, reply)
    validate_draft(draft, [], [source])
    for name, quote in [
        ("invented", {"passage_id": "other-book:p1", "text": source.text}),
        ("unsupported", {"passage_id": source.passage_id, "text": "Guaranteed silver return."}),
    ]:
        with pytest.raises(DomainError):
            run_reply(tmp_path / name, case, {**reply, "quotes": [quote]})


def test_bounded_reply_has_no_write_or_approval_capability(tmp_path):
    with pytest.raises(DomainError):
        run_reply(
            tmp_path,
            CAPTURES[0],
            {
                "explanation": "Your portfolio contains dated facts.",
                "quotes": [],
                "goal_proposal": {"target": "1"},
            },
        )


def test_native_production_reads_are_selected_before_execution(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from kosh.main import create_app
    from kosh.ollama_gateway import OllamaPlanner
    from test_companion_assistant import ask, sampled

    monkeypatch.setenv("KOSH_OLLAMA_ENABLED", "1")
    monkeypatch.setenv("KOSH_OLLAMA_MODEL", "qwen3:4b")
    monkeypatch.setenv("KOSH_OLLAMA_DIGEST", "a" * 64)
    calls = []
    original = AssistantRuntime._read

    async def read(self, name, args, ctx):
        calls.append(name)
        return await original(self, name, args, ctx)

    async def step(self, messages, definitions, remaining):
        raise DomainError("Test stops before inference.")

    monkeypatch.setattr(AssistantRuntime, "_read", read)
    monkeypatch.setattr(OllamaPlanner, "step", step)
    with TestClient(create_app(tmp_path / "book")) as client:
        state = sampled(client)
        result = ask(client, state, question="Explain my portfolio", use_model=True, consent=True)
        assert result.status_code == 200
        assert calls == ["get_holdings", "get_investor_memory"]
        assert "Test stops before inference." in result.json()["warnings"]
        from kosh.storage import SQLiteStore

        with SQLiteStore(tmp_path / "book").connect() as db:
            assert db.execute("SELECT reserved_tokens FROM model_allowances").fetchone()[0] == 4096
        calls.clear()
        denied = ask(client, state, book_id="other-book", use_model=True, consent=True)
        assert denied.status_code == 422 and calls == []


@pytest.mark.parametrize(
    ("instrument", "persona", "majority", "largest"),
    [
        ("KOSH-EQUITY", "regular", True, True),
        ("KOSH-GOLD", "regular", False, False),
        ("ISIN:INE009A01021", "unpriced", None, None),
        ("ISIN:INE009A01021", "near-tie", False, False),
        ("ISIN:INE467B01029", "near-tie", True, True),
    ],
)
def test_native_holding_comparison_uses_complete_server_allocation(
    tmp_path, monkeypatch, instrument, persona, majority, largest
):
    from fastapi.testclient import TestClient
    from kosh.main import create_app
    from kosh.ollama_gateway import OllamaPlanner
    from test_companion_assistant import ask, sampled

    monkeypatch.setenv("KOSH_OLLAMA_ENABLED", "1")
    monkeypatch.setenv("KOSH_OLLAMA_MODEL", "qwen3:4b")
    monkeypatch.setenv("KOSH_OLLAMA_DIGEST", "a" * 64)
    captured = []

    async def step(self, messages, definitions, remaining):
        captured.append(json.loads(next(m["content"] for m in messages if m["role"] == "user")))
        raise DomainError("Stop before inference")

    monkeypatch.setattr(OllamaPlanner, "step", step)
    with TestClient(create_app(tmp_path / "book")) as client:
        if persona in {"unpriced", "near-tie"}:
            from test_companion_product import accept, stage

            rows = [
                {
                    "original_id": "unpriced",
                    "kind": "holding",
                    "instrument": instrument,
                    "quantity": "2",
                }
            ]
            if persona == "near-tie":
                rows = [
                    {
                        "original_id": "low",
                        "kind": "holding",
                        "instrument": "ISIN:INE009A01021",
                        "quantity": "1",
                        "price": "10000.00",
                    },
                    {
                        "original_id": "high",
                        "kind": "holding",
                        "instrument": "ISIN:INE467B01029",
                        "quantity": "1",
                        "price": "10000.01",
                    },
                    {"original_id": "cash", "kind": "cash", "amount": "0"},
                ]
            batch = stage(client, rows)
            assert batch.status_code == 200
            accepted = accept(client, batch.json())
            assert accepted.status_code == 200
            state = accepted.json()
            if persona == "near-tie":
                assert all(
                    a["share_pct"] == "50.00"
                    for a in state["allocation"]
                    if a["instrument"] != "Cash"
                )
        else:
            state = sampled(client, persona)
        result = ask(
            client,
            state,
            question="Explain this selected holding.",
            context={"instrument": instrument},
            use_model=True,
            consent=True,
        )
        assert result.status_code == 200
        read = next(r for r in captured[0]["reads"] if r["name"] == "get_holdings")
        assert read["details"]["allocation_context"]["majority"] is majority
        assert read["details"]["allocation_context"]["largest"] is largest


def test_unknown_cash_is_not_zero_and_pending_memory_is_not_used(tmp_path):
    case = deepcopy(CAPTURES[0])
    data = envelope(case)
    read = next(r for r in data["reads"] if r["name"] == "get_holdings")
    cash = next(f for f in read["figures"] if f["ref"] == "portfolio:cash")
    cash.update(value=None, status="missing")
    memory = next(r for r in data["reads"] if r["name"] == "get_investor_memory")
    memory["details"]["confirmation_state"] = "unconfirmed-draft"
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    draft, body = run_reply(
        tmp_path, case, {"explanation": "Your portfolio has a cash coverage gap.", "quotes": []}
    )
    assert json.loads(body["messages"][-1]["content"])["confirmed_preferences"] == {}
    assert any("Known cash: not known" in b.text for b in draft.blocks)
    validate_draft(draft, [ToolRead.model_validate(read)], [])


def test_existing_proposal_path_is_not_misrouted_to_document_explanation():
    from kosh.ollama_explanation import prepare_explanation

    data = envelope(CAPTURES[0])
    data["question"] = "Draft a strategy using the source."
    data["sources"] = envelope(CAPTURES[5])["sources"]
    assert prepare_explanation(data) is None


def test_comparison_preparation_is_offline_and_preserves_common_source_context():
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "scripts/compare_native.py"
    spec = importlib.util.spec_from_file_location("native_comparison", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pairs = module.pairs()
    assert len(pairs) == 6
    for pair in pairs:
        assert pair["A"]["model"] == pair["B"]["model"] == "qwen3:0.6b-kosh4"
        assert pair["A"]["options"] == pair["B"]["options"]
        assert len(json.dumps(pair["B"])) < len(json.dumps(pair["A"]))
        assert json.loads(pair["A"]["messages"][-1]["content"]) == pair["envelope"]
        context = json.loads(pair["B"]["messages"][-1]["content"])
        assert context["question"] == pair["envelope"]["question"]
        figures = {f["ref"]: f for r in pair["envelope"]["reads"] for f in r["figures"]}
        for fact in context["facts"]:
            assert all(fact[k] == figures[fact["ref"]][k] for k in ("unit", "status"))
            assert "value" not in fact
            assert "as_of" not in fact
            assert fact["value_known"] == (figures[fact["ref"]]["value"] is not None)
        sources = {s["passage_id"]: s for s in pair["envelope"]["sources"]}
        for source in context["sources"]:
            assert all(value == sources[source["passage_id"]][key] for key, value in source.items())
    silver = next(p for p in pairs if p["id"] == "silver")
    assert any(s["passage_id"] == "kosh-education:silver:1" for s in silver["envelope"]["sources"])


def test_financial_reason_dates_stay_in_backend_not_explanation_prompt(tmp_path):
    case = deepcopy(CAPTURES[0])
    data = envelope(case)
    for read in data["reads"]:
        for figure in read["figures"]:
            figure["reason"] = "Units last observed on 2026-10-27; no current holding refresh."
    case["body"]["messages"][-1]["content"] = json.dumps(data)
    _, body = run_reply(
        tmp_path,
        case,
        {"explanation": "Known cash and valued holdings form the observed total.", "quotes": []},
    )
    context = json.loads(body["messages"][-1]["content"])
    assert all("2026-10-27" not in f["reason"] for f in context["facts"])
    assert all("no current holding refresh" in f["reason"] for f in context["facts"])


@pytest.mark.parametrize(
    ("text", "accepted"),
    [
        ("These two funds and known cash form the observed portfolio.", True),
        ("These two holdings and known cash form the observed portfolio.", True),
        ("These three funds form the observed portfolio.", False),
        ("These two funds are worth two rupees.", False),
        ("The portfolio holds two units.", False),
    ],
)
def test_exact_entity_counts_are_not_unbound_money(tmp_path, text, accepted):
    if accepted:
        run_reply(tmp_path, CAPTURES[0], {"explanation": text, "quotes": []})
    else:
        with pytest.raises(DomainError):
            run_reply(tmp_path, CAPTURES[0], {"explanation": text, "quotes": []})


def test_fund_count_requires_complete_source_labelled_entities(tmp_path):
    for variation in ("different-name", "truncated"):
        case = deepcopy(CAPTURES[0])
        data = envelope(case)
        read = next(r for r in data["reads"] if r["name"] == "get_holdings")
        if variation == "different-name":
            read["details"]["holdings"][0]["name"] = "Cedar ordinary shares"
        else:
            read["details"]["total"] = 3
        case["body"]["messages"][-1]["content"] = json.dumps(data)
        with pytest.raises(DomainError):
            run_reply(
                tmp_path / variation,
                case,
                {"explanation": "These two funds form the observed portfolio.", "quotes": []},
            )
