"""Where a price or figure came from, what the goal is for, and what a follow-up points back at."""

import pytest
from conversation import BOOKS, Chat, words
from fastapi.testclient import TestClient
from kosh.agent.language import correct
from kosh.main import create_app
from test_companion_assistant import HEADERS

pytestmark = pytest.mark.usefixtures("december")
RECORD = "from the record “Synthetic regular example”, dated 27 October 2026, 61 days ago"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with TestClient(create_app(tmp_path_factory.mktemp("origins")), headers=HEADERS) as made:
        BOOKS["regular"](made)
        yield made


def said(client, *questions: str) -> str:
    chat = Chat(client)
    for question in questions:
        answer = chat.ask(question)
    return words(answer)


@pytest.mark.parametrize(
    "asked",
    [
        "where did that price come from",
        "Who says it's worth that much?",
        "what's the source of that price",
        "how old is it",
        "when was that price recorded",
        "how current is that price",
    ],
)
def test_a_price_is_traced_to_its_record_and_date(client, asked):
    told = said(client, "What’s my biggest holding?", asked)
    assert "₹600 for Sample broad equity fund" in told and RECORD in told
    assert "Sample gold fund" not in told  # only the one just named
    assert "no live prices" in told


def test_a_named_holding_beats_the_one_being_discussed(client):
    told = said(client, "What’s my biggest holding?", "where did the gold price come from")
    assert "₹1,000 for Sample gold fund" in told and "₹600" not in told


def test_with_nothing_to_point_at_every_price_is_given(client):
    told = said(client, "where did that price come from")
    assert "₹600 for Sample broad equity fund and ₹1,000 for Sample gold fund" in told


@pytest.mark.parametrize(
    "asked", ["what's the price of silver", "source of the silver price", "how much is bitcoin now"]
)
def test_a_price_nobody_recorded_is_never_made_up(client, asked):
    told = said(client, asked)
    assert "I have no price for it" in told and "₹" not in told


def test_a_figure_is_explained_and_not_just_pointed_at(client):
    goal = said(client, "How far short is my goal?", "where did that number come from")
    assert "add ₹15,000 each month" in goal and RECORD in goal
    drop = said(client, "What if gold fell 10%?", "where does that figure come from")
    assert "₹30,000 × (100% − 10%) = ₹27,000" in drop
    total = said(client, "Explain my portfolio", "where did that total come from")
    assert "add your recorded cash" in total


@pytest.mark.parametrize(
    "asked",
    [
        "is my kids education covered",
        "are we okay for college",
        "will I be able to pay for my daughter's wedding",
        "am I going to be able to retire",
        "is my house deposit on track",
    ],
)
def test_a_purpose_the_book_never_mentions_is_not_assumed(client, asked):
    told = said(client, asked)
    assert "“My investment goal”, and it doesn’t say what it is for" in told
    assert "₹9,10,000 short" in told


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        ("is my kids education covered", "This is your goal “College fees”"),
        ("is there enough for university", "This is your goal “College fees”"),
        ("am I covered for my retirement", "Your one goal is “College fees”, and I see none"),
    ],
)
def test_a_goal_that_says_what_it_is_for_is_recognised(client, monkeypatch, asked, expected):
    from kosh.agent.toolbox import Toolbox

    state = Toolbox.state.fget

    def titled(self):
        found = state(self)
        return found | {"active_goal": found["active_goal"] | {"title": "College fees"}}

    monkeypatch.setattr(Toolbox, "state", property(titled))
    assert expected in said(client, asked)


@pytest.mark.parametrize(
    "asked", ["how is the weather for travel looking", "is my insurance covered by my car", "ok"]
)
def test_other_questions_are_not_taken_for_the_goal(client, asked):
    assert "Your one goal" not in said(client, asked)


def test_what_follows_a_comparison_is_about_the_one_it_named(client):
    start = ("What if my biggest holding fell 10%?", "what about 20%", "now show me both")
    why = said(client, *start, "which is worse", "why is that happening")
    assert "(100% − 20%)" in why
    assert "lose ₹36,000" in said(client, *start, "which is worse", "make it simpler")


def test_the_first_bit_is_the_first_plan(client):
    told = said(
        client, "compare 20000 a month with two years later", "what if I did only the first bit"
    )
    assert told.startswith("₹20,000 a month gets you to")


def test_half_and_half_is_a_mix(client):
    told = said(client, "change the mix to half gold half equity")
    assert told.count("₹1,17,500") == 2
    assert "₹1,17,500" in said(client, "what if I had half equity and half gold")


@pytest.mark.parametrize("asked", ["make it dark", "can you switch to light", "go dark please"])
def test_colours_open_the_control(client, asked):
    assert "Light, Dark or Match device" in said(client, asked)


def test_a_moving_average_has_a_meaning_and_an_example(client):
    assert "average price over the last" in said(client, "what is a moving average")
    # (102 + 104 + 106) / 3
    assert "becomes ₹104" in said(client, "what is a moving average", "give me an example")


# Following on in other words ------------------------------------------------------------


def test_a_drop_in_that_is_a_drop_in_what_was_just_named(client):
    for asked in (
        "show me what a 15% drop in that looks like in explore",
        "what would a 15% drop in that look like",
    ):
        told = said(client, "which of my holdings would hurt the most in a crash", asked)
        assert "₹1,80,000 to ₹1,53,000" in told
    # A description is still questioned and not guessed at.
    told = said(client, "What’s my biggest holding?", "what would a 15% drop in the dodgy bit do")
    assert "₹1,53,000" not in told or "dodgy bit" in told


def test_also_keeps_the_fall_that_came_before(client):
    start = ("what if equity drops 20%", "how does that change my goal")
    told = said(client, *start, "and if I also add 5000 a month")
    # 1,44,000 left of the 1,80,000 set aside, then 94 payments of 20,000
    assert "falling 20%" in told and "₹20,24,000" in told
    # A new question about the plan alone leaves the fall out.
    alone = said(client, *start, "how is my goal going")
    assert "₹15,90,000" in alone


def test_two_plans_tried_one_after_the_other_can_be_ranked(client):
    told = said(client, "what if I put in 20k", "or push it back two years", "which gets me closer")
    assert told.startswith("The second ends ₹4,80,000 higher.")  # 24 more payments of 20,000


def test_nothing_to_compare_is_said_plainly(client):
    assert "aren’t two what-ifs to compare yet" in said(client, "compare those two")


@pytest.mark.parametrize("asked", ["what are you assuming", "what are the assumptions here"])
def test_assumptions_are_those_of_the_last_answer(client, asked):
    goal = said(client, "How is my goal going?", asked)
    assert "same amount every month and no growth" in goal and "27 October 2026" in goal
    drop = said(client, "What if gold fell 10%?", asked)
    assert "isn’t a forecast" in drop and "₹27,000" in drop


def test_assumptions_after_a_fall_and_a_plan_cover_the_plan(client):
    told = said(
        client, "what if equity drops 20%", "how does that change my goal", "what are you assuming"
    )
    assert "same amount goes in every month" in told and "no growth" in told
    assert "Nothing else moves" not in told


def test_what_kosh_is_has_the_same_answer_as_before(client):
    assert "not a person" in said(client, "what are you")


def test_a_long_question_reads_each_word_once(client):
    """Fourteen sentences once took 22 seconds, because every word was checked in every part."""
    correct.cache_clear()
    asked = "I have been wondring about this for a while and want to be sure. " * 14
    assert "₹2,35,000" in said(client, f"{asked}How is my portfolio doing?")
    assert correct.cache_info().misses < 200
