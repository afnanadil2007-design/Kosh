"""Which holdings a question means, and what Kosh says when that isn't settled."""

import pytest
from conversation import BOOKS, Chat, words
from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import HEADERS

pytestmark = pytest.mark.usefixtures("december")

EQUITY, GOLD = "Sample broad equity fund", "Sample gold fund"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """One book for the whole file. A question never changes it."""
    book = TestClient(create_app(tmp_path_factory.mktemp("pointing") / "book"), headers=HEADERS)
    BOOKS["regular"](book)
    return book


def moved(answer):
    return {
        row["name"]
        for card in answer["agent"]["cards"]
        for row in card["cases"][0]["rows"]
        if row["percent"] not in {"0", None}
    }


@pytest.mark.parametrize(
    ("question", "phrase", "holding"),
    [
        ("what if the shaky half of my holdings fell 10%", "the shaky half", EQUITY),
        ("what if the risky part of my portfolio lost 20%?", "the risky part", EQUITY),
        ("suppose the steadier part gained 5%", "the steadier part", GOLD),
        ("what if my safer stuff dropped 5%?", "my safer stuff", GOLD),
        ("what if the metal one fell by 8%", "the metal one", GOLD),
    ],
)
def test_a_description_is_answered_as_a_guess(client, question, phrase, holding):
    answer = Chat(client, "overview").ask(question)
    told = words(answer)
    assert told.startswith(f"If by “{phrase}” you mean {holding}")
    assert "Did you mean that, or something else?" in told
    assert moved(answer) == {holding}


def test_a_share_that_doesnt_match_the_records_is_pointed_out(client):
    chat = Chat(client, "overview")
    assert "76.6% of your total, though, not half" in words(
        chat.ask("what if the shaky half of my holdings fell 10%")
    )
    gold = words(Chat(client, "overview").ask("suppose the gold half fell by 10%"))
    assert "12.77% of your total, though, not half" in gold


@pytest.mark.parametrize(
    ("question", "holdings"),
    [
        ("what if everything except gold fell by 12%", {EQUITY}),
        ("what if everything apart from cash fell 10%", {EQUITY, GOLD}),
        ("what if my two smallest holdings fell 10%", {EQUITY, GOLD}),
        ("what if the shares part went down 15%", {EQUITY}),
        ("what if gold fell by 10% and equity by 20%", {EQUITY, GOLD}),
        ("what if my whole portfolio fell 10%", {EQUITY, GOLD}),
    ],
)
def test_words_that_settle_it_are_used_without_asking(client, question, holdings):
    answer = Chat(client, "overview").ask(question)
    assert moved(answer) == holdings and "Did you mean" not in words(answer)


@pytest.mark.parametrize(
    "question",
    [
        "what if half of my portfolio fell 10%",
        "what if 30% of my portfolio fell 10%",
        "if the boring bit went up 10% what happens",
        "what if silver fell 10%",
        "what if my Infosys shares fell 10%",
    ],
)
def test_nothing_is_calculated_when_no_holding_fits(client, question):
    answer = Chat(client, "overview").ask(question)
    assert not answer["agent"]["cards"]
    offered = [item["label"] for item in answer["agent"]["suggestions"]]
    assert offered == [EQUITY, GOLD, "All of them"]


@pytest.mark.parametrize(
    ("question", "told"),
    [
        ("what if silver fell 10%", "You haven’t recorded any silver."),
        ("what if my Infosys shares fell 10%", "You haven’t recorded Infosys."),
    ],
)
def test_something_not_held_is_said_to_be_missing(client, question, told):
    assert words(Chat(client, "overview").ask(question)).startswith(told)


def test_the_guess_can_be_confirmed_or_corrected(client):
    chat = Chat(client, "overview")
    chat.ask("what if the risky part of my portfolio lost 20%?")
    told = words(chat.ask("yes"))
    assert told.startswith(f"{EQUITY} would go from ₹1,80,000 to ₹1,44,000")
    chat = Chat(client, "overview")
    chat.ask("what if the risky part of my portfolio lost 20%?")
    assert moved(chat.ask("no, the gold one")) == {GOLD}


@pytest.mark.parametrize(
    ("question", "gold"),
    [
        ("what if my gold lost a tenth of its value", "27000.00"),
        ("what if gold lost a quarter", "22500.00"),
        ("what if gold lost half its value", "15000.00"),
        ("suppose gold fell to a tenth of its price", "3000.00"),
    ],
)
def test_a_fraction_of_the_value_is_the_size_of_the_change(client, question, gold):
    answer = Chat(client, "overview").ask(question)
    (card,) = answer["agent"]["cards"]
    assert len(card["cases"]) == 1 and "didn’t give a size" not in words(answer)
    assert [row["after"] for row in card["cases"][0]["rows"] if row["name"] == GOLD] == [gold]


@pytest.mark.parametrize(
    ("question", "gold"),
    [
        # None of these verbs is on Kosh's list, so each is read by meaning.
        ("suppose gold soared 20%", "36000.00"),
        ("say gold surged by 10 percent", "33000.00"),
        ("imagine gold shrank 10%", "27000.00"),
        ("pretend gold slipped 5%", "28500.00"),
    ],
)
def test_an_unlisted_verb_still_has_a_direction(client, question, gold):
    answer = Chat(client, "overview").ask(question)
    (card,) = answer["agent"]["cards"]
    assert len(card["cases"]) == 1
    assert [row["after"] for row in card["cases"][0]["rows"] if row["name"] == GOLD] == [gold]


@pytest.mark.parametrize(
    "question", ["what if I had 60% in the equity fund?", "What if cash was 30%?"]
)
def test_a_share_is_not_read_as_a_move(client, question):
    answer = Chat(client, "overview").ask(question)
    assert [card["kind"] for card in answer["agent"]["cards"]] == ["mix"]


def test_two_changes_without_percent_signs_keep_their_own_direction(client):
    answer = Chat(client, "overview").ask("if gold went up 10 and equity went down 10 what then")
    (card,) = answer["agent"]["cards"]
    after = {row["name"]: row["after"] for row in card["cases"][0]["rows"]}
    assert after[GOLD] == "33000.00" and after[EQUITY] == "162000.00"


def test_a_book_without_every_price_still_gets_an_answer(tmp_path):
    """No share of the total is known here, so nothing can be listed by its share."""
    from beginner_book import seed

    csv = (
        "version,original_id,account_id,effective_at,kind,instrument,quantity,amount,fee,currency,"
        "basis,price\n"
        "kosh-observation-v1,h1,manual,2026-12-24,holding,ISIN:INE002A01018,5,,,INR,,1300\n"
        "kosh-observation-v1,h2,manual,2026-12-24,holding,ISIN:INE009A01021,4,,,INR,,\n"
    )
    book = TestClient(create_app(tmp_path / "book"), headers=HEADERS)
    seed(book, csv)
    chat = Chat(book, "overview")
    assert "no recorded price" in words(chat.ask("What if Infosys fell by 10%?"))
    for question in ("what if half of my portfolio fell 10%", "if the boring bit went up 10%"):
        answer = chat.ask(question)
        assert answer["mode"] == "clarification" and not answer["agent"]["cards"], question


# Found by asking a set of everyday questions that nobody had tuned for.
SAID = (
    (("Which is my biggest holding?", "knock 20% off it"), "₹1,99,000", "₹2,71,000"),
    (("imagine everything i own is worth 12% less tomorrow",), "₹2,09,800", "ai is off"),
    (("suppose the equity fund loses a fifth of its price",), "₹1,99,000", "not a fifth"),
    (("what if the gold one dropped 5%", "nah the other one", "double that"), "₹2,17,000", "rise"),
    (("what if gold doubled",), "₹2,65,000", "fall"),
    (("will gold double",), "Nobody can know that", "₹"),
    (("could i get away with 12000 a month",), "₹13,08,000", "₹15,90,000"),
    (("what if i start paying in 18000 from now on",), "₹18,72,000", "₹33,000"),
    (("what if i chipped in another 4000",), "₹19,66,000", "₹4,000 a month gets"),
    (("what if i took 5000 off my monthly",), "₹10,000 a month", "₹5,000 a month"),
    (("what if i only need 20 lakhs",), "₹20,00,000 around February 2037", "more each month"),
    (("put the goal off by three years",), "27 October 2037", "How old"),
    (("who can see what i type here",), "stay on this computer", "₹"),
    (("What if gold fell 10%?", "thanks thats clear"), "You’re welcome", "How old"),
)


@pytest.mark.parametrize(("asked", "says", "never"), SAID, ids=[one[0][-1] for one in SAID])
def test_everyday_wording_moves_the_right_thing(client, asked, says, never):
    chat = Chat(client, "overview")
    for question in asked:
        told = words(chat.ask(question))
    assert says in told and never not in told
