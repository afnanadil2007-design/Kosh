"""Conversations that lean on what was said before.

Each case is a whole conversation. A step gives the question, text its answer must contain and,
after a bar, text it must not contain.
"""

import pytest
from conversation import Chat, _regular, intents, words
from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import HEADERS

pytestmark = pytest.mark.usefixtures("december")

CONVERSATIONS = {
    "a price move carried to the goal": [
        ("what if the big one dropped like 15%", "₹1,53,000"),
        ("and what would that do to my goal", "₹27,000 off what you’ve set aside"),
        ("ok and if it was the gold one instead", "₹25,500"),
        ("go back to the first one", "₹1,53,000"),
        ("so which hurts more", "Sample broad equity fund falling 15% takes more off"),
    ],
    "a size that stands alone": [
        ("if equity dips 12% and i do nothing", "₹1,58,400"),
        ("how about 30", "₹1,26,000"),
        ("how long would it take to recover", "has to rise 42.9%"),
    ],
    "two ways and a choice": [
        ("compare adding 20k a month with waiting two more years", "₹35,000 a month"),
        ("which one gets me closer", "The first ends ₹15,20,000 higher"),
        ("ok do the second", "27 October 2036"),
        ("what if i did both", "₹43,10,000"),
    ],
    "a pause is not an end": [
        ("can i skip a payment", "Skipping one payment"),
        ("what about three months", "Skipping 3 payments|₹3 a month"),
        ("does it ruin the plan", "₹45,000 less than your plan"),
    ],
    "a job lost for a while": [
        ("what happens if i lose my job for 6 months", "Skipping 6 payments|Which investment"),
        ("and a year?", "Skipping 12 payments"),
    ],
    "an amount already saved": [
        ("how long til i hit 25 lakh", "November 2039"),
        ("at 20k a month?", "₹20,60,000"),
        ("and if i start with 3 lakh", "₹21,80,000|₹3,00,000 a month"),
    ],
    "thousands left out": [
        ("make my goal 18k a month", "₹18,000 a month"),
        ("make it 25", "I read that as ₹25,000|₹25 a month"),
        ("and til 2036", "31 December 2036"),
    ],
    "a year is not money": [
        ("how is my goal going", "₹15,90,000"),
        ("can i move that to 2032", "31 December 2032|₹2,032"),
    ],
    "rising prices are not growth": [
        ("what if stuff costs 6% more every year", "₹39,46,111|with 6% yearly growth"),
        ("and 4?", "₹33,99,130|₹4,000"),
        ("so do i need to save more", "₹34,247 a month"),
    ],
    "an amount by a date": [
        ("how much do i need to save for 40 lakh", "takes ₹40,639 a month"),
        ("by 2036", "Reaching ₹40,00,000 by 31 December 2036|changes your goal"),
    ],
    "a new goal corrected before it is approved": [
        ("i want to save 10 lakh for a bike by 2030", "₹10,00,000 by 31 December 2030"),
        ("make that 8 lakh", "₹8,00,000 by 31 December 2030|₹8,00,000 a month"),
    ],
    "what a figure is": [
        ("what does the 76.6% mean", "Sample broad equity fund is 76.6% of your recorded total"),
        ("what's 15,90,000", "what your plan adds up to"),
        ("and the 9,10,000", "below the target"),
        ("how do i get rid of it", "₹24,681 a month"),
    ],
    "another split": [
        ("what would 50 50 look like", "₹1,05,000"),
        ("how much would i have to move", "You would move ₹75,000"),
    ],
    "a split in one breath": [("put 60% in equity 40% gold", "₹1,41,000")],
    "money moved without a unit": [("shift 20000 from equity to gold", "₹50,000")],
    "a fall and a payment together": [
        ("what if both drop 10 and i add 5k a month", "₹20,000 a month"),
    ],
    "kinds of investment": [
        ("is crypto a good idea", "won’t tell you to buy it"),
        (
            "what about fixed deposits vs mutual funds",
            "The main difference: fixed deposits pay a rate",
        ),
        ("which is safer", "fixed deposits usually swing less"),
    ],
    "an apology before the question": [
        ("you're not very smart are you", "Sorry, I missed"),
        ("sorry. what's my biggest risk", "76.6%"),
    ],
    "an earlier drop after another subject": [
        ("what if the big one dropped like 15%", "₹1,53,000"),
        ("whats a mutual fund", "pools money"),
        ("what would that 15% drop do to my goal", "₹27,000"),
    ],
    "chatter around a question": [
        ("whats a mutual fund btw", "pools money from many people|₹"),
        ("haha ok by the way what do i own tho", "You hold 2 investments"),
    ],
    "a what-if, another page, then the same what-if": [
        ("what if equity drops 20%", "₹1,99,000"),
        ("open sources", "Sources holds"),
        ("make it 30%", "₹1,81,000|Which investment"),
        ("open my journal", "can’t read"),
        ("compare it with 10%", "₹2,17,000"),
        ("what did we compare earlier", "With Sample broad equity fund falling 30%|test"),
    ],
    "a holding, another page, then it": [
        ("what's my biggest holding", "Sample broad equity fund"),
        ("open explore", "Explore answers"),
        ("what if it fell 10%", "₹2,17,000|Which investment"),
        ("what about the other one", "Sample gold fund"),
    ],
    "back to an earlier page": [
        ("open sources", "Sources holds"),
        ("can we go back to where I was", "Overview shows|hosted AI"),
        ("take me to settings", "Settings covers"),
        ("go back to what we were looking at", "Overview shows|made-up"),
    ],
    "enough each month": [
        ("is 15000 a month enough", "₹9,10,000 short|hosted AI"),
        ("what would be enough", "₹24,681 a month"),
        ("is 20000 a month enough", "₹20,000 a month"),
    ],
    "one kind of investment against another": [
        ("what is an index fund", "spreads your money"),
        ("compared to fds", "The main difference: mutual funds rise and fall|hosted AI"),
        ("which is safer", "fixed deposits usually swing less"),
    ],
    "the same in other words": [
        ("what is gold", "Gold pays no income"),
        ("how is that different from a fixed deposit", "The main difference: gold pays nothing"),
    ],
    "a recorded payment": [
        ("what's a sip", "fixed amount"),
        ("do i have one", "₹15,000 into Sample broad equity fund"),
    ],
}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    book = TestClient(create_app(tmp_path_factory.mktemp("book")), headers=HEADERS)
    _regular(book)
    return book


@pytest.mark.parametrize("name", CONVERSATIONS)
def test_a_conversation_keeps_its_thread(client, name):
    chat = Chat(client)
    for question, expected in CONVERSATIONS[name]:
        said = words(chat.ask(question))
        wanted, _, unwanted = expected.partition("|")
        assert wanted in said, f"{question}: {said}"
        assert not unwanted or unwanted not in said, f"{question}: {said}"


def test_two_what_ifs_go_on_the_page_together(client):
    chat = Chat(client)
    chat.ask("if gold crashed 30% would i even notice")
    chat.ask("and equity same amount?")
    answer = chat.ask("ok put them both on the page")
    assert intents(answer) == ["show_scenario:"]
    shown = next(item for item in answer["agent"]["intents"] if item["kind"] == "show_scenario")
    assert len(shown["inputs"]["moves"]) == 2


@pytest.mark.parametrize("question", ["by 2036", "2036", "15%", "₹500", "???", "3 lakh"])
def test_a_question_without_words_is_answered(client, question):
    chat = Chat(client)
    assert words(chat.ask(question))


def test_nothing_in_a_conversation_changes_the_book(client):
    before = client.get("/api/companion").json()
    chat = Chat(client)
    for question in ("make my goal 18k a month", "save it", "put 5k more into gold", "undo that"):
        chat.ask(question)
    after = client.get("/api/companion").json()
    assert after["portfolio"] == before["portfolio"] and after["goals"] == before["goals"]


@pytest.mark.parametrize(
    "before",
    [
        [],
        ["what if I invested 5,000 more each month?"],
        ["how much would I need each month?", "use that amount"],
        ["how much would I need each month?", "use that amount", "i want to save this"],
    ],
    ids=len,
)
@pytest.mark.parametrize(
    "question",
    [
        "which is better, saving 20000 a month or finishing two years later?",
        "compare saving 20000 a month with finishing two years later",
        "which would you choose, ₹20,000 a month or two years later?",
    ],
)
def test_two_plans_named_in_a_question_win_over_the_one_on_screen(client, before, question):
    chat = Chat(client, "scenario")
    for said in before:
        chat.ask(said)
    [card] = chat.ask(question)["agent"]["cards"]
    assert (card["proposed"]["monthly"], card["proposed"]["target_date"]) == (
        "20000.00",
        "2034-10-27",
    )
    assert (card["beside"]["monthly"], card["beside"]["target_date"]) == ("15000.00", "2036-10-27")
