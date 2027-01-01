"""A conversation that moves around the app, from the first question to a summary of it."""

import pytest
from conversation import BOOKS, Chat, intents, words
from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import HEADERS

EQUITY, GOLD = "Sample broad equity fund", "Sample gold fund"


@pytest.fixture(scope="module")
def client(tmp_path_factory, december):
    book = TestClient(create_app(tmp_path_factory.mktemp("journey") / "book"), headers=HEADERS)
    BOOKS["regular"](book)
    return book


@pytest.mark.parametrize(
    "asked",
    [
        [
            "Explain my portfolio to me simply.",
            "Which asset am I most exposed to?",
            "What happens if that asset falls by 15%?",
            "Show me.",
            "Now compare it with a 25% decline.",
            "Open Explore with the scenario configured.",
            "Explain the chart I am looking at.",
            "What if I contribute ₹5,000 more every month?",
            "Compare that with changing my goal date.",
            "Return me to Overview and summarize what we learned.",
        ],
        [
            "give me the simple version of what i own",
            "whats my biggest holding",
            "what if it dropped 15%",
            "bring it up on screen",
            "put that next to a 25% drop",
            "show me",
            "what am i looking at here?",
            "what if i put in 5000 more a month",
            "compare it with waiting longer",
            "take me home and recap what we did",
        ],
    ],
)
def test_ten_steps_keep_the_thread_and_really_move_the_page(client, asked):
    chat = Chat(client, "overview")
    own, largest, fall, shown, both, opened, chart, more, ways, last = [
        (chat.ask(question), chat.route, chat.preview) for question in asked
    ]
    assert "₹2,35,000" in words(own[0]) and EQUITY in words(largest[0])
    assert "₹2,08,000" in words(fall[0])
    assert (
        shown[1] == "scenario"
        and shown[2]["moves"] == {"ISIN:SAMPLE-EQUITY": "-15"}
        or (list(shown[2]["moves"].values()) == ["-15"])
    )
    # Both falls are kept, side by side, and the page has the one that was just asked for.
    (card,) = both[0]["agent"]["cards"]
    assert [case["total_after"] for case in card["cases"]] == ["208000.00", "190000.00"]
    assert opened[1] == "scenario" and list(opened[2]["moves"].values()) == ["-25"]
    assert "₹1,90,000" in words(chart[0]) and "two bars" in words(chart[0])
    assert "₹20,000 a month" in words(more[0])
    (card,) = ways[0]["agent"]["cards"]
    assert card["proposed"]["monthly"] == "20000.00" and card["beside"]["monthly"] == "15000.00"
    assert last[1] == "overview" and intents(last[0]) == ["navigate:overview"]
    told = words(last[0])
    assert "₹2,08,000" in told and "₹1,90,000" in told and "₹20,000 a month" in told


def test_half_of_a_double_request_is_never_done_in_silence(client):
    chat = Chat(client, "overview")
    chat.ask("what if gold fell 10%")
    answer = chat.ask("put me on the moon and give me the short version")
    assert answer["agent"]["frame"] == "unmatched" and chat.route == "overview"


def test_a_choice_is_left_to_the_person_with_the_trade_off(client):
    chat = Chat(client, "overview")
    chat.ask("if i added 2000 a month where do i land")
    chat.ask("stack that up against what i've got planned now")
    told = words(chat.ask("which would you go for"))
    assert told.startswith("I can’t choose for you") and "₹17,000 a month" in told


def test_a_recap_needs_something_to_look_back_on(client):
    answer = Chat(client, "overview").ask("summarise what we learned")
    assert answer["agent"]["frame"] != "recap"


def test_a_goal_date_gives_the_amount_it_would_take(client):
    told = words(Chat(client, "overview").ask("i want to get there by 2032, what would it take"))
    assert "₹32,223 a month would reach ₹25,00,000 by 31 December 2032" in told


def test_a_question_from_outside_never_opens_a_page_or_runs_a_sum(client):
    for question in ("should i take a home loan", "what happens to my money if i die"):
        answer = Chat(client, "overview").ask(question)
        assert not answer["agent"]["cards"] and not answer["agent"]["intents"], question
