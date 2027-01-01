"""Owner walkthrough regressions through the same Ask route as the browser."""

import pytest
from test_dialogue import dialogue, narrative  # noqa: F401
from test_iq_quota import session  # noqa: F401
from test_routing import preview_input


@pytest.mark.parametrize(
    ("question", "screen", "expected"),
    [
        ("Who are you and what can you do for me?", "overview", "Kosh"),
        ("Who are you and what can you do for me?", "scenario", "Kosh"),
        ("What is this tab for?", "overview", "recorded value"),
        ("What is this tab for?", "scenario", "assumptions"),
        ("What is a SIP?", "scenario", "systematic investment plan"),
    ],
)
def test_guide_questions_do_not_resolve_financial_attachments(dialogue, question, screen, expected):  # noqa: F811
    _, state, turn = dialogue
    answer = turn(
        question,
        {"screen": screen},
        **({"scenario_draft": preview_input(state)} if screen == "scenario" else {}),
    )
    assert answer["mode"] == "deterministic"
    assert expected in narrative(answer)
    assert not answer["tools"]
    assert not answer["context"]["scenario_snapshot"]


def test_feedback_does_not_repeat_captured_exploration(dialogue):  # noqa: F811
    _, state, turn = dialogue
    draft = preview_input(state)
    context = {"screen": "scenario"}
    original = turn("Explain this result", context, scenario_draft=draft)
    answer = turn(
        "Why are you repeating the same information?",
        context,
        previous=original,
        scenario_draft=draft,
    )
    assert original["tools"]
    assert not answer["tools"]
    assert not answer["context"]["scenario_snapshot"]
    assert narrative(answer) != narrative(original)


@pytest.mark.parametrize("screen", ["overview", "scenario"])
def test_unknown_local_conversation_does_not_read_finances(dialogue, screen):  # noqa: F811
    _, state, turn = dialogue
    answer = turn(
        "Could you be a little less formal?",
        {"screen": screen},
        **({"scenario_draft": preview_input(state)} if screen == "scenario" else {}),
    )
    assert not answer["tools"]
    assert not answer["context"]["scenario_snapshot"]
    assert "₹" not in narrative(answer)


def test_contextless_tab_guide_preserves_only_navigation(dialogue):  # noqa: F811
    _, state, turn = dialogue
    before = turn(
        "Explain this result", {"screen": "scenario"}, scenario_draft=preview_input(state)
    )
    after = turn("What is this tab for?", {}, previous=before, navigation_screen="scenario")
    assert not after["tools"] and not after["context"]["scenario_snapshot"]
    assert "assumptions" in narrative(after)


def test_navigation_help_cache_distinguishes_workspace_from_attachment(dialogue):  # noqa: F811
    _, _, turn = dialogue
    attachment = {"screen": "scenario"}
    try_explore = turn("What is this tab for?", attachment, navigation_screen="scenario")
    try_ai = turn("What is this tab for?", attachment, navigation_screen="ai")
    try_overview = turn("What is this tab for?", attachment, navigation_screen="overview")
    assert "assumptions" in narrative(try_explore)
    assert "New chat" in narrative(try_ai)
    assert "recorded value" in narrative(try_overview)
    assert all(
        not reply["tools"] and not reply["cache_hit"]
        for reply in (try_explore, try_ai, try_overview)
    )


@pytest.mark.parametrize(
    "false_reply",
    [
        "Kosh never uses the cloud and I can execute broker orders.",
        "Your broker account is connected and trades are available through this chat.",
        "This app does not use a cloud service. Real orders can be submitted here.",
        "Running a strategy automates trade execution and keeps you invested.",
        "The rules automatically submit buy and sell orders for you.",
        "Your information never leaves this device.",
    ],
)
def test_conversation_rejects_invented_capabilities_and_accepts_checked_guide(false_reply):
    import json

    from kosh.assistant_runtime import AssistantContext, ModelEvidenceError, validate_draft
    from kosh.iq_agent import draft_from_reply, iq_conversation_messages
    from test_assistant_runtime import request

    messages = iq_conversation_messages(
        request(question="How do I use this page?"), AssistantContext(screen="scenario"), None
    )
    with pytest.raises(ModelEvidenceError, match="Unverified product"):
        draft_from_reply(
            json.dumps({"guide": "none", "reply": false_reply}),
            messages,
        )
    draft = draft_from_reply('{"guide":"tab","reply":""}', messages)
    validate_draft(draft, [], [])
    assert "Explore can compare allocations" in draft.blocks[0].text


def test_strategy_benefits_explain_research_without_reads(dialogue):  # noqa: F811
    _, _, turn = dialogue
    answer = turn("What are the benefits of running a strategy?", {"screen": "overview"})
    assert answer["mode"] == "deterministic"
    assert answer["tools"] == []
    assert "buy-and-hold" in narrative(answer)
    assert "cannot predict" in narrative(answer)
    assert "never places real trades" in narrative(answer)


def test_default_consent_requires_a_pinned_walkthrough_and_observed_headroom(
    tmp_path,
    monkeypatch,
    session,  # noqa: F811
):
    import json

    from fastapi.testclient import TestClient
    from kosh.iq_quota import IQQuota, fixture_digest
    from kosh.main import create_app
    from kosh.provider_config import GROQ_POLICY
    from test_companion_assistant import approve, ask, sampled
    from test_iq_quota import HEADERS, PAYLOAD, USAGE

    manifest, _ = session
    book = tmp_path / "walkthrough"
    with TestClient(create_app(book)) as offline:
        state = approve(offline, sampled(offline))
    config = json.loads(manifest.read_text())
    config["fixtures"]["qualification"] = {
        "path": str(book),
        "book": state["setup"]["book_id"],
        "digest": fixture_digest(state),
    }
    manifest.write_text(json.dumps(config))
    for key, value in GROQ_POLICY.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GROQ_API_KEY", "offline-test-credential")
    monkeypatch.setenv("KOSH_SYNTHETIC_WALKTHROUGH_RUN", config["run_id"])
    quota = IQQuota(manifest)
    with TestClient(create_app(book, iq=(quota, "qualification"))) as app:
        status_url = "/api/companion/model-status"
        assert not app.get(status_url).json()["synthetic_session_consent"]
        receipt = quota.reserve("arena", "model-probe", PAYLOAD, probe=True)
        quota.settle(receipt, status=200, headers=HEADERS, data=USAGE)
        info = app.get(status_url).json()
        assert info["synthetic_session_consent"]
        assert info["session_expires_at"] == quota.deadline
        assert info["unavailable_reason"] is None
        assert "fictional" in info["sharing"].lower()
        result = ask(
            app,
            state,
            question="Who are you?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=False,
        ).json()
        assert result["mode"] == "deterministic" and not result["tools"]
        monkeypatch.setenv("KOSH_SYNTHETIC_WALKTHROUGH_RUN", "different-walkthrough")
        assert not app.get(status_url).json()["synthetic_session_consent"]
        denied = ask(
            app,
            state,
            request_id="unscoped-model-request",
            question="Tell me something interesting.",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=False,
        )
        assert not denied.is_success
        assert "no longer authorized" in denied.text


def test_qwen_education_requests_json_and_still_validates_every_sentence():
    import json

    from kosh.assistant_runtime import EDUCATION, ModelEvidenceError, validate_draft
    from kosh.iq_agent import draft_from_reply
    from kosh.model_gateway import qwen_chat_body

    note = EDUCATION[0]
    messages = [
        {"role": "developer", "content": "Quote the supplied note."},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "task": "iq_financial",
                    "reads": [],
                    "question": "What is a SIP?",
                    "education": [note.passage_id, note.text],
                }
            ),
        },
    ]
    shaped = qwen_chat_body({"input": messages, "max_output_tokens": 400})
    assert shaped["response_format"] == {"type": "json_object"}
    assert "sentences" in shaped["messages"][0]["content"]
    assert "tools" not in shaped
    sentence = note.text.split(". ", 1)[0] + "."
    draft = draft_from_reply(json.dumps({"sentences": [sentence]}), messages)
    validate_draft(draft, [], [note])
    with pytest.raises(ModelEvidenceError):
        draft_from_reply('{"sentences":["A SIP guarantees profit."]}', messages)


def test_simplification_keeps_cited_education_caveat_in_prior_context():
    import json

    from kosh.assistant_runtime import EDUCATION, AssistantContext, AssistantRuntime
    from kosh.iq_agent import iq_conversation_messages
    from test_assistant_runtime import request, run

    source = EDUCATION[0]
    earlier = run(AssistantRuntime("disposable", []), request(question="What is a SIP?"))
    portions = source.text.rstrip(".").split(". ")
    cited = ". ".join([portions[0], portions[2], portions[3]]) + "."
    assert 240 < len(cited) <= 320
    earlier.blocks[0].text = cited
    payload = iq_conversation_messages(
        request(question="Can you explain that more simply?"), AssistantContext(), earlier
    )
    prior = json.loads(payload[1]["content"])["prior"]
    assert prior["answer"][0].endswith("Regular investing does not guarantee a return.")


def test_bounded_turn_admits_two_calls_without_releasing_older_uncertain_holds(tmp_path):
    from decimal import Decimal

    from kosh.common import DomainError
    from kosh.model_gateway import ACTIVE_RESERVATION, ModelAllowance, ModelSettings
    from kosh.storage import SQLiteStore

    store = SQLiteStore(tmp_path)
    policy = ModelSettings("test", "", *([Decimal(0)] * 4), daily_calls=5)
    normal = ModelAllowance(store, policy)
    preview = ModelAllowance(store, policy, turn_calls=2)
    normal.reserve("earlier", 46000)
    token = ACTIVE_RESERVATION.set("earlier")
    try:
        normal.attempted()
        with pytest.raises(DomainError, match="Daily model allowance"):
            preview.reserve("too-soon", 46000)
        for _ in range(3):
            normal.record(1, 1, Decimal(0))
        normal.finish("earlier")
    finally:
        ACTIVE_RESERVATION.reset(token)
    assert normal.status()["turn_calls"] == 4
    assert preview.status()["turn_calls"] == preview.status()["remaining_calls"] == 2
    preview.reserve("bounded", 46000)
    # A lost response still keeps the conservative legacy-sized hold.
    assert preview.status()["remaining_calls"] == 0
    with pytest.raises(DomainError, match="Daily model allowance"):
        normal.reserve("competing", 46000)
