"""An explicit new subject beats the pinned one, and follow-ups explain the previous answer."""

import pytest
from kosh import assistant_runtime as runtime
from test_companion_assistant import ask
from test_dialogue import dialogue, narrative, visible  # noqa: F401

STRATEGY = "Run a sample strategy and compare buy-and-hold."
WHAT_IF = "What if I add ₹5,000 more per month?"
PINNED = (
    "screen",
    "instrument",
    "goal_id",
    "scenario_id",
    "experiment_id",
    "strategy_family",
    "strategy_view",
    "chart",
    "selected_date",
)


def carried(answer):
    """The context the browser sends with the next question in a conversation."""
    return {key: answer["context"][key] for key in PINNED if answer["context"].get(key)}


def reads(answer):
    return [tool["name"] for tool in answer["tools"]]


# A. Follow-ups that ask for a simpler version of the previous answer.
SIMPLER = [
    "Explain that more simply",
    "I don't understand, can you explain that more simply?",
    "Sorry, I didn't get that. Could you put it in plain English?",
    "I'm lost. What does that mean?",
    "Can you break that down for me?",
    "Say it again in simpler words please",
    "Simplify this for me",
    "Make that easier to understand",
    "Give me a simpler explanation",
    "Explain it like I'm new to investing",
    "That's confusing",
]


@pytest.mark.parametrize("question", SIMPLER)
def test_strategy_answer_is_simplified_in_its_own_context(dialogue, question):  # noqa: F811
    _, state, turn = dialogue
    first = turn(STRATEGY, {"screen": "overview", "goal_id": state["active_goal"]["id"]})
    for context in (carried(first), {"screen": "overview"}):
        simple = turn(question, context, previous=first)
        assert reads(simple) == ["get_experiment"]
        assert simple["context"]["experiment_id"] == first["context"]["experiment_id"]
        assert "Select a holding" not in narrative(simple)
        assert len(narrative(simple)) < len(narrative(first))


@pytest.mark.parametrize("question", SIMPLER[:3])
@pytest.mark.parametrize(
    "opener",
    [
        WHAT_IF,
        "How is my education goal doing?",
        "What is my allocation?",
        "Which holding is largest?",
        "What is my portfolio worth?",
        "How is my portfolio performing?",
    ],
)
def test_other_answers_are_simplified_in_their_own_context(dialogue, opener, question):  # noqa: F811
    client, state, turn = dialogue
    first = turn(opener, {"screen": "overview"})
    previous = first
    for _ in range(2):  # Asking again must not lose the subject.
        simple = turn(question, carried(previous), previous=previous)
        assert reads(simple) == reads(first), narrative(simple)
        assert narrative(simple) != narrative(first)
        assert len(narrative(simple)) < len(narrative(first))
        assert visible(simple) <= visible(first)
        known = {f["ref"]: f["value"] for tool in first["tools"] for f in tool["figures"]}
        figures = [f for tool in simple["tools"] for f in tool["figures"]]
        assert all(known[f["ref"]] == f["value"] for f in figures if f["ref"] in known)
        previous = simple
    after = client.get("/api/companion").json()
    assert after["plan"] == state["plan"] and after["portfolio"] == state["portfolio"]


def test_simpler_request_after_selecting_something_else_asks_which(dialogue):  # noqa: F811
    _, state, turn = dialogue
    first = turn("Which holding is largest?", {"screen": "overview"})
    other = {"screen": "overview", "goal_id": state["active_goal"]["id"]}
    reply = turn("Explain that more simply", other, previous=first)
    assert not reads(reply) and "Tell me which part" in narrative(reply)


def test_journal_answer_is_simplified(dialogue):  # noqa: F811
    _, _, turn = dialogue
    first = turn("Can Kosh AI read my Journal?", {"screen": "overview"})
    for _ in range(2):
        reply = turn("Explain that more simply", carried(first), previous=first)
        assert narrative(reply).startswith("The assistant can’t read your Journal")
        assert not reads(reply)
        first = reply


@pytest.mark.parametrize(
    "question",
    [
        "Explain drawdown in simpler words",
        "What does that value mean?",
        "I don't understand my portfolio",
        "Break down my allocation",
        "Is there a simpler strategy?",
    ],
)
def test_a_named_topic_is_not_a_request_about_the_previous_answer(question):
    assert runtime.explanation_request(question) is None


# B. What the assistant can reach in the Journal.
JOURNAL = [
    "Can Kosh AI read my Journal?",
    "Do you have access to my journal entries?",
    "Can you see what I have written in my journal?",
    "Does the assistant read my journal?",
    "Is my journal private?",
    "Who can see my journal entries?",
    "Summarise my journal",
    "Will you send my journal to Groq?",
    "Do you read my journal?",
    "Could the AI look through what I wrote in the journal?",
    "Can you read my private entries?",
]


@pytest.mark.parametrize("question", JOURNAL)
def test_journal_access_answer_is_the_same_everywhere(dialogue, question):  # noqa: F811
    client, state, turn = dialogue
    secret = "Synthetic private sentence about marigolds."
    saved = client.post(
        "/api/companion/journal",
        json={"title": "Private", "text": secret},
        headers={"X-Kosh-Local": "1"},
    )
    assert saved.status_code == 200
    state = saved.json()
    replies = set()
    for index, context in enumerate(
        ({"screen": "overview", "goal_id": state["active_goal"]["id"]}, {"screen": "journal"})
    ):
        response = ask(
            client,
            state,
            request_id=f"journal_access_{index}",
            question=question,
            context=context,
        )
        assert response.status_code == 200, response.text
        answer = response.json()
        assert answer["mode"] == "deterministic" and not answer["tools"]
        assert "marigolds" not in response.text
        replies.add(narrative(answer))
    assert len(replies) == 1
    assert replies.pop().startswith("Ask Kosh cannot open, search or summarise your Journal")


def test_journal_claim_matches_the_data_the_assistant_receives(dialogue):  # noqa: F811
    """The answer says Ask Kosh cannot read entries. Hold the implementation to it."""
    from kosh.companion_service import CompanionService

    client, _, _ = dialogue
    seen = []
    original = CompanionService.state

    def spy(self, **kwargs):
        value = original(self, **kwargs)
        if kwargs.get("assistant"):
            seen.append(value["journal"])
        return value

    client.post(
        "/api/companion/journal",
        json={"title": "Private", "text": "Synthetic private sentence."},
        headers={"X-Kosh-Local": "1"},
    )
    state = client.get("/api/companion").json()
    assert state["journal"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(CompanionService, "state", spy)
        ask(client, state, request_id="journal_scope_1", question="What is my allocation?")
    assert seen and all(entries == [] for entries in seen)


@pytest.mark.parametrize(
    "question", ["How do I write a journal entry?", "Where can I add a journal note?"]
)
def test_how_to_use_the_journal_is_not_answered_as_an_access_question(dialogue, question):  # noqa: F811
    _, _, turn = dialogue
    assert not narrative(turn(question, {"screen": "overview"})).startswith("Ask Kosh cannot")


# C. A new explicit subject replaces the earlier one.
LARGEST = [
    "Which holding is largest?",
    "What is my largest holding?",
    "What's my biggest investment?",
    "Which of my investments is the biggest?",
]


@pytest.mark.parametrize("question", LARGEST)
@pytest.mark.parametrize("opener", [WHAT_IF, "How is my education goal doing?", STRATEGY, None])
def test_largest_holding_answers_from_the_portfolio(dialogue, opener, question):  # noqa: F811
    client, state, turn = dialogue
    first = turn(opener, {"screen": "overview"}) if opener else None
    answer = turn(question, carried(first) if first else {"screen": "overview"}, previous=first)
    assert reads(answer) == ["get_holdings"]
    largest = max(state["allocation"], key=lambda row: float(row["share_pct"]))
    assert largest["name"] in narrative(answer)
    assert visible(answer) == {
        f"holding:{largest['instrument']}",
        f"holding:{largest['instrument']}:share",
    }
    assert not any(answer["context"][key] for key in ("goal_id", "experiment_id", "chart"))
    after = client.get("/api/companion").json()
    assert after["plan"] == state["plan"] and after["portfolio"] == state["portfolio"]


@pytest.mark.parametrize(
    ("opener", "question", "expected"),
    [
        # goals and holdings
        (WHAT_IF, "What holdings do I have?", ["get_holdings"]),
        ("What is my allocation?", "How is my education goal doing?", ["get_goal"]),
        # holdings and simulations
        ("Which holding is largest?", STRATEGY, ["run_strategy_comparison"]),
        (STRATEGY, "What holdings do I have?", ["get_holdings"]),
        # simulations and portfolio overview
        (STRATEGY, "What is my portfolio worth?", ["get_holdings"]),
        (STRATEGY, "How is my portfolio performing?", ["get_holdings"]),
        (STRATEGY, "How is my education goal doing?", ["get_goal"]),
        # financial explanations and what the application can do
        (WHAT_IF, "What can you do?", []),
        (STRATEGY, "Can Kosh AI read my journal?", []),
        (STRATEGY, "Can Kosh place real orders?", []),
        ("Can Kosh AI read my journal?", "What is my portfolio worth?", ["get_holdings"]),
    ],
)
def test_topic_change_follows_the_question(dialogue, opener, question, expected):  # noqa: F811
    _, _, turn = dialogue
    first = turn(opener, {"screen": "overview"})
    answer = turn(question, carried(first) or {"screen": "overview"}, previous=first)
    assert reads(answer) == expected
    assert "Select a" not in narrative(answer)


def test_a_goal_question_is_not_answered_from_the_strategy_screen(dialogue):  # noqa: F811
    _, _, turn = dialogue
    previous, context = None, {"screen": "overview"}
    for question, expected in (
        (STRATEGY, ["run_strategy_comparison"]),
        ("Which holding is largest?", ["get_holdings"]),
        ("How is my portfolio performing?", ["get_holdings"]),
        ("How is my education goal doing?", ["get_goal"]),
        ("What holdings do I have?", ["get_holdings"]),
    ):
        previous = turn(question, context, previous=previous)
        assert reads(previous) == expected, question
        context = carried(previous)


@pytest.mark.parametrize("key", ["goal_id", "experiment_id", "scenario_id", "instrument"])
def test_a_foreign_selection_is_refused_even_when_the_subject_changes(dialogue, key):  # noqa: F811
    client, state, _ = dialogue
    for index, question in enumerate(
        ("What holdings do I have?", "How is my education goal doing?")
    ):
        response = ask(
            client,
            state,
            request_id=f"foreign_{key}_{index}",
            question=question,
            context={"screen": "overview", key: "not-owned"},
        )
        assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    ("question", "names"),
    [("Does this close the gap?", ["get_scenario"]), ("Why does that matter?", None)],
)
def test_a_question_about_this_keeps_the_earlier_subject(dialogue, question, names):  # noqa: F811
    _, _, turn = dialogue
    first = turn(WHAT_IF, {"screen": "overview"})
    answer = turn(question, carried(first), previous=first)
    assert names is None or reads(answer) == names
    assert "get_holdings" not in reads(answer)


@pytest.mark.parametrize(
    ("question", "subject"),
    [
        ("Which holding is largest?", "portfolio"),
        ("How is my education goal doing?", "goal"),
        ("What did the backtest assume?", "strategy"),
        ("Why does this holding matter?", None),
        ("How does my portfolio help my goal?", None),
        ("What information is missing?", None),
    ],
)
def test_named_subject_is_only_used_when_it_is_clear(question, subject):
    assert runtime.named_subject(question) == subject
