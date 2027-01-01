"""Paper Practice in the chat: it costs orders and fills in the form, and never trades."""

from decimal import Decimal

import pytest
from conversation import Chat, intents, words
from fastapi.testclient import TestClient
from kosh.common import format_inr
from kosh.main import create_app
from test_companion_assistant import HEADERS, sampled
from test_paper_report import FUND, GOLD, Practice


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "book"), headers=HEADERS)


@pytest.fixture
def practice(client):
    return Practice(client)


@pytest.fixture
def chat(practice):
    return Chat(practice.client, "paper")


def draft(answer: dict) -> dict:
    return next(i for i in answer["agent"]["intents"] if i["kind"] == "draft_order")


def test_an_order_is_costed_changed_and_filled_in_but_never_placed(practice, chat):
    asked = chat.ask("what would 10 units cost?")
    assert "Which investment?" in words(asked) and asked["agent"]["intents"] == []
    chat.ask("gold")
    costed = chat.ask("what about 20?")
    check = practice.check("buy", "20", GOLD)
    assert format_inr(Decimal(check["total"])) in words(costed)
    assert costed["agent"]["intents"] == []
    filled = draft(chat.ask("fill it in"))
    assert (filled["side"], filled["instrument"], filled["units"]) == ("buy", GOLD, "20")
    account = practice.read()
    assert account["orders"] == [] and account["cash"] == "10000.00"


@pytest.mark.parametrize(
    ("question", "side", "instrument", "units"),
    [
        ("buy 3 gold", "buy", GOLD, "3"),
        ("practise buying 4 units of the broad equity fund", "buy", FUND, "4"),
        ("sell half my equity", "sell", FUND, "5"),
        ("sell everything", "sell", FUND, "10"),
    ],
)
def test_ordinary_requests_fill_in_the_form(practice, chat, question, side, instrument, units):
    practice.order("buy", "10")
    practice.update()
    filled = draft(chat.ask(question))
    assert (filled["side"], filled["instrument"], filled["units"]) == (side, instrument, units)
    assert len(practice.read()["orders"]) == 1


def test_an_order_that_cannot_be_afforded_is_not_filled_in(practice, chat):
    asked = chat.ask("can I buy 1000 units of gold?")
    assert words(asked).startswith("No.")
    most = practice.check("buy", "1", GOLD)["most"]
    assert asked["agent"]["suggestions"][0]["ask"] == f"What about {most} units?"
    assert chat.ask("buy 1000 gold")["agent"]["intents"] == []


@pytest.mark.parametrize(
    "question", ["what happened to my last order?", "what hapened to my last order", "is it filled"]
)
def test_the_last_order_is_explained_from_its_record(practice, chat, question):
    practice.order("buy", "4", "partial")
    practice.update()
    told = words(chat.ask(question))
    assert "part done: 2 units so far" in told and practice.read()["orders"][0]["note"] in told


def test_cancelling_is_left_to_the_person(practice, chat):
    practice.order("buy", "4", "partial")
    order = practice.update()["orders"][0]
    asked = chat.ask("cancel my order")
    assert "I can’t cancel" in words(asked)
    assert asked["agent"]["intents"][0]["entity"] == order["id"]
    assert practice.read()["orders"][0]["open"] and not practice.read()["orders"][0]["cancelling"]


def test_a_real_order_is_refused_and_can_be_practised_instead(practice):
    chat = Chat(practice.client, "overview")
    refused = chat.ask("buy 5 units of gold")
    assert "never places real orders" in words(refused) and refused["agent"]["intents"] == []
    offered = refused["agent"]["suggestions"][0]["ask"]
    assert draft(chat.ask(offered))["units"] == "5"
    assert practice.read()["orders"] == []


def test_pretend_money_and_recorded_money_are_not_mixed_up(practice):
    chat = Chat(practice.client, "overview")
    recorded = words(chat.ask("how much money do I have left?"))
    assert "recorded total" in recorded and "pretend" not in recorded
    pretend = words(chat.ask("how much pretend money is left?"))
    assert "₹10,000 of pretend cash" in pretend


@pytest.mark.parametrize("question", ["what can I do here?", "buy 10 gold", "how do I start?"])
def test_without_an_account_it_says_what_has_to_come_first(client, question):
    sampled(client)
    asked = Chat(client, "paper").ask(question)
    assert "There is no practice account in this book yet" in words(asked)
    assert intents(asked) == ["focus_element:paper.account"]


def test_an_order_from_elsewhere_cannot_be_pointed_at(practice, chat):
    body = {"route": "paper", "practice": {"account": "missing", "order": "not-an-order"}}
    asked = chat.ask("cancel my order", workspace=body)
    assert "No practice order is open" in words(asked) and asked["agent"]["intents"] == []


@pytest.mark.parametrize("question", ["will the market crash?", "will my investments go up"])
def test_a_forecast_is_declined_with_something_it_can_do(practice, question):
    asked = Chat(practice.client).ask(question)
    assert "Nobody can know that" in words(asked) and asked["agent"]["intents"] == []


@pytest.mark.parametrize("question", ["pause new orders", "how do I pause orders?"])
def test_pausing_is_shown_and_left_to_the_person(practice, chat, question):
    chat.route = "overview"
    answer = chat.ask(question)
    assert "Pause new orders" in words(answer)
    assert intents(answer) == ["focus_element:paper.account"]
    assert not practice.read()["paused"]
