"""The owner's rejected conversations, through the real endpoint with no model."""

import json
from decimal import Decimal

import pytest
from beginner_book import INFOSYS, LARGER, seed
from conversation import Chat, intents, words
from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import HEADERS, approve, sampled

pytestmark = pytest.mark.usefixtures("december")


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "book"), headers=HEADERS)


@pytest.fixture
def beginner(client):
    state = seed(client)
    assert state["portfolio"]["equity"]["value"] == "15360.00"
    return client


@pytest.fixture
def goal_book(client):
    approve(client, sampled(client))
    return client


# Journey A ------------------------------------------------------------------


def test_navigation_explanation_and_return(beginner):
    chat = Chat(beginner)
    opened = chat.ask("can you take me to the stratergy studio")
    assert intents(opened) == ["navigate:lab"] and chat.route == "lab"
    assert "opened" not in words(opened).lower()  # only the browser can confirm that
    help_here = chat.ask("what can i do here?")
    card = help_here["agent"]["cards"][0]
    assert card["route"] == "lab" and len(card["items"]) == 3
    assert intents(help_here) == ["focus_element:lab.compare"]
    chat.ask("take me back to my portfolio")
    assert chat.route == "overview"
    chat.ask("go back")
    assert chat.route == "lab"


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("open strategies", "lab"),
        ("get me to the statergy studo", "lab"),
        ("tke me to exlpore", "scenario"),
        ("shwo me the journal", "journal"),
        ("navigate to settings please", "profile"),
        ("I want to go to paper trading", "paper"),
        ("switch to sources", "sources"),
        ("open kosh ai", "ai"),
    ],
)
def test_typos_and_paraphrases_reach_the_same_page(beginner, question, route):
    chat = Chat(beginner)
    chat.ask(question)
    assert chat.route == route


@pytest.mark.parametrize(
    ("question", "element"),
    [
        ("show my records", "sources.records"),
        ("open my documents", "sources.documents"),
        ("show me where my documents are", "sources.documents"),
        ("upload a factsheet", "sources.documents"),
        ("show me the research", "sources.research"),
        ("take me to the reading list", "sources.research"),
        ("any articles to read?", "sources.research"),
        ("where is the news", "sources.research"),
        ("is there any news about Infosys?", "sources.research"),
        ("whats the latest news", "sources.research"),
        ("where can I add my records?", "sources.add"),
        ("add a holding", "sources.add"),
        ("I want to add my investments", "sources.add"),
        ("record my cash balance", "sources.add"),
        ("can you import my statment", "sources.add"),
        ("write a new journal entry", "journal.compose"),
        ("I want to record a decision", "journal.compose"),
        ("help me write down why I bought Infosys", "journal.compose"),
        ("make a note about my goal", "journal.compose"),
    ],
)
def test_places_that_hold_your_records_open_in_ordinary_words(beginner, question, element):
    answer = Chat(beginner).ask(question)
    assert intents(answer) == [f"focus_element:{element}"]
    assert answer["agent"]["routing"] == "local_action"


def test_news_about_a_company_outside_the_book_is_not_promised(beginner):
    answer = Chat(beginner).ask("any news about tesla?")
    assert intents(answer) == ["focus_element:sources.research"]
    assert "only looks for news about companies in your book" in words(answer)


def test_a_control_can_be_explained_without_leaving_the_page(beginner):
    chat = Chat(beginner)
    answer = chat.ask("what are documents for?")
    assert "Search factsheets" in words(answer) and not intents(answer)
    assert intents(chat.ask("Show me where")) == ["focus_element:sources.documents"]


def test_asking_where_the_figures_come_from_opens_the_records(beginner):
    answer = Chat(beginner).ask("where did these numbers come from?")
    assert intents(answer) == ["focus_element:sources.records"]
    assert "the file it came from" in words(answer)


@pytest.mark.parametrize(
    "question",
    [
        "add 500 to the monthly amount",
        "should I add more Infosys shares?",
        "add cash to my goal",
        "put everything in cash",
        "what if I add an investment that falls 10%",
        "new investment ideas",
    ],
)
def test_a_hypothetical_or_an_order_does_not_open_the_records_form(beginner, question):
    assert "focus_element:sources.add" not in intents(Chat(beginner).ask(question))


# Journey B ------------------------------------------------------------------


# A new book with nothing in it ----------------------------------------------


@pytest.fixture
def empty(client):
    state = seed(client, csv="")
    assert state["setup"]["complete"] and not state["portfolio"]["approved_entries"]
    return Chat(client)


def test_a_new_book_starts_from_adding_something(empty):
    answer = empty.ask("what can i do here?")
    assert "Nothing is recorded yet" in words(answer)
    # Overview has no chart to point at yet, only the place to begin.
    assert intents(answer) == ["focus_element:overview.value"]
    labels = [s["label"] for s in answer["agent"]["suggestions"]]
    assert labels == ["Add a balance", "Show me an example"]
    assert intents(empty.ask(labels[0])) == ["focus_element:sources.add"]


@pytest.mark.parametrize(
    "question", ["how do i add what i own", "How can I enter my investments?", "how do I add cash"]
)
def test_how_to_add_records_is_answered_with_the_steps(empty, question):
    answer = empty.ask(question)
    assert "under Add records" in words(answer) and not intents(answer)
    assert intents(empty.ask("show me where")) == ["focus_element:sources.add"]


@pytest.mark.parametrize(
    ("question", "element"),
    [
        ("take me to my holdings", "overview.value"),
        ("take me to the price slider", "explore.prices"),
        ("set a goal", "overview.goal"),
    ],
)
def test_an_empty_book_says_what_has_to_come_first(empty, question, element):
    answer = empty.ask(question)
    assert "Nothing is recorded yet" in words(answer)
    assert intents(answer) == [f"focus_element:{element}"]
    assert intents(empty.ask("Add a balance")) == ["focus_element:sources.add"]


@pytest.mark.parametrize(
    "question", ["which holding is largest?", "what is my total?", "how is my goal going?"]
)
def test_a_question_in_an_empty_book_moves_nobody(empty, question):
    answer = empty.ask(question)
    assert "Nothing is recorded yet" in words(answer) and not intents(answer)


def test_a_what_if_in_an_empty_book_uses_made_up_numbers(empty):
    answer = empty.ask("what if the market fell 10%?")
    assert "made-up numbers" in words(answer) and "₹94" in words(answer)
    assert "₹88" in words(empty.ask("try 20% instead"))


@pytest.mark.parametrize(
    "question", ["set a goal", "I want to set a goal", "create a new goal", "change my goal"]
)
def test_setting_a_goal_opens_the_place_for_it(goal_book, question):
    answer = Chat(goal_book).ask(question)
    assert intents(answer) == ["focus_element:overview.goal"]
    assert "nothing is saved until you confirm" in words(answer)


def test_an_example_of_a_goal_is_about_goals(empty):
    answer = words(empty.ask("how does a goal work? show me an example"))
    assert "a month" in answer and "short" in answer and "₹60" not in answer
    simpler = words(empty.ask("make that simpler"))
    assert "months" in simpler and len(simpler) < len(answer)


def test_the_same_example_survives_follow_ups(beginner):
    chat = Chat(beginner, "scenario")
    chat.ask("what can i do here?")
    first = chat.ask("i dont understand, explain it properly giving an example scenario")
    assert "₹88" in words(first) and "Select a holding" not in words(first)
    assert first["agent"]["cards"][0]["fictional"] is True and not first["tools"]
    assert "₹88" in words(chat.ask("Make that simpler"))
    both = chat.ask("show both cases")
    assert "₹88" in words(both) and "₹112" in words(both)
    smaller = chat.ask("try 10% instead")
    assert "₹94" in words(smaller) and "₹106" in words(smaller)
    assert smaller["agent"]["depth"] == "guided"


# How much to explain --------------------------------------------------------


def test_someone_new_gets_the_reason_behind_each_result_once(beginner):
    chat = Chat(beginner)
    first = chat.ask("What if my largest investment fell by 10%?")
    # ₹6,500 of ₹15,360.
    assert "42.32% of your total with cash, so the total moves less" in words(first)
    assert "so the total moves less" not in words(chat.ask("What if 20%?"))
    assert "units times the last recorded price" in words(chat.ask("Which holding is smallest?"))
    assert "so the total moves less" not in words(chat.ask("What if it rose by 5%?"))
    assert "so the total moves less" in words(Chat(beginner).ask("What if Infosys fell by 10%?"))


@pytest.mark.parametrize(
    ("answer", "reason", "working"),
    [("beginner", True, False), ("familiar", False, False), ("detailed", False, True)],
)
def test_each_setup_answer_changes_what_an_answer_includes(client, answer, reason, working):
    seed(client, depth=answer)
    text = words(Chat(client).ask("What if my largest investment fell by 10%?"))
    assert "₹14,710" in text
    assert ("so the total moves less" in text) is reason
    assert ("× (100% − 10%)" in text) is working


def test_a_simpler_answer_never_carries_a_lesson_or_changes_the_setting(beginner):
    chat = Chat(beginner)
    chat.ask("What if my largest investment fell by 10%?")
    assert "so the total moves less" not in words(chat.ask("Make that simpler"))
    assert chat.ask("Which holding is smallest?")["agent"]["depth"] == "guided"
    assert beginner.get("/api/companion").json()["setup"]["profile"]["depth"] == "beginner"


# Journey C ------------------------------------------------------------------


def test_larger_investment_falls_then_a_new_size_and_a_new_question(beginner):
    before = beginner.get("/api/companion").json()
    chat = Chat(beginner)
    ten = chat.ask("What if the larger investment fell by 10%, keeping everything else the same?")
    case = ten["agent"]["cards"][0]["cases"][0]
    moved = next(row for row in case["rows"] if row["instrument"] == LARGER)
    assert (case["change"], moved["after"], case["total_after"], case["change_pct"]) == (
        "-650.00",
        "5850.00",
        "14710.00",
        "-4.23",
    )
    # The percentage only makes sense if the person knows what the total includes.
    assert "₹14,710" in words(ten) and "42.32% of your total with cash" in words(ten)
    twenty = chat.ask("What if 20%?")["agent"]["cards"][0]["cases"][0]
    assert (twenty["change"], twenty["total_before"]) == ("-1300.00", "15360.00")

    smallest = chat.ask("Which holding is smallest?")
    ranking = smallest["agent"]["cards"][0]
    assert ranking["rows"][0]["instrument"] == INFOSYS and ranking["cash"]["value"] == "2580.00"
    assert "separately" in words(smallest)

    shown = chat.ask("Show the result in Explore")
    assert intents(shown) == ["show_scenario:"] and chat.route == "scenario"
    assert chat.preview == {"kind": "price", "moves": {LARGER: "-20"}}
    undone = chat.ask("Undo that preview")
    assert chat.preview is None and undone["agent"]["scenario"] is None

    after = beginner.get("/api/companion").json()
    for key in ("portfolio", "activity", "scenarios", "goals", "plan"):
        assert before[key] == after[key], key
    assert before["setup"]["revision"] == after["setup"]["revision"]


def test_references_to_the_other_holding_and_to_both(beginner):
    chat = Chat(beginner)
    chat.ask("Which investment has the least recorded value?")
    assert "₹5,652" in words(chat.ask("what if it fell by 10%?"))
    assert "₹5,850" in words(chat.ask("what about the other one?"))
    assert "₹14,082" in words(chat.ask("both"))
    assert "8.32%" in words(chat.ask("how did you work that out"))


def test_missing_price_is_not_zero_and_blocks_only_its_own_calculation(client):
    csv = (
        "version,original_id,account_id,effective_at,kind,instrument,quantity,amount,fee,currency,"
        "basis,price\n"
        "kosh-observation-v1,h1,manual,2026-12-24,holding,ISIN:INE002A01018,5,,,INR,,1300\n"
        "kosh-observation-v1,h2,manual,2026-12-24,holding,ISIN:INE009A01021,4,,,INR,,\n"
        "kosh-observation-v1,c1,manual,2026-12-24,cash,,,2580,,INR,,\n"
    )
    seed(client, csv)
    chat = Chat(client)
    ranked = chat.ask("Which holding is smallest?")
    assert "not the same as being worth zero" in words(ranked)
    assert [row["instrument"] for row in ranked["agent"]["cards"][0]["rows"]] == [LARGER]
    refused = chat.ask("What if Infosys fell by 10%?")
    assert "no recorded price" in words(refused) and not refused["agent"]["cards"]
    known = chat.ask("What if INE002A01018 fell by 10%?")
    assert known["agent"]["cards"][0]["cases"][0]["basis"] == "recorded_subtotal"
    assert "leaves it out" in words(known)


# Journey D ------------------------------------------------------------------


def test_goal_changes_build_on_the_last_one(goal_book):
    before = goal_book.get("/api/companion").json()
    saved = Decimal(before["plan"]["monthly"])
    chat = Chat(goal_book)

    def monthly(question: str) -> Decimal:
        card = chat.ask(question)["agent"]["cards"][0]
        assert card["kind"] == "goal_change"
        assert Decimal(card["saved"]["monthly"]) == saved
        return Decimal(card["proposed"]["monthly"])

    assert monthly("What if I add ₹5,000 a month?") == saved + 5000
    assert monthly("Use 500 more") == saved + 5500
    assert monthly("do it with 800 instead") == saved + 5800
    later = chat.ask("Do it again for a different date")
    card = later["agent"]["cards"][0]
    assert card["proposed"]["target_date"] > card["saved"]["target_date"]
    assert Decimal(card["proposed"]["monthly"]) == saved + 5800
    assert "You didn’t name a date" in words(later)
    exact = chat.ask("make it 31 March 2036")["agent"]["cards"][0]
    assert exact["proposed"]["target_date"] == "2036-03-31"
    rate = chat.ask("what if it grows at 6% a year")["agent"]["cards"][0]
    assert Decimal(rate["proposed"]["annual_return"]) == 6

    review = chat.ask("Save this as my plan")
    proposal = review["goal_proposal"]
    assert proposal["target_date"] == "2036-03-31"
    assert Decimal(proposal["annual_return"]) == 6
    assert Decimal(proposal["monthly"]) == saved + 5800
    after = goal_book.get("/api/companion").json()
    assert before["plan"] == after["plan"] and before["goals"] == after["goals"]


def test_adding_an_amount_says_what_it_was_added_to_and_offers_the_other_reading(goal_book):
    chat = Chat(goal_book)
    answer = chat.ask("What if I add 20000 a month?")
    assert "I added ₹20,000 to your ₹15,000 a month" in words(answer)
    other = answer["agent"]["suggestions"][0]
    assert other["label"] == "₹20,000 in total"
    in_total = chat.ask(other["ask"])
    assert Decimal(in_total["agent"]["cards"][0]["proposed"]["monthly"]) == 20000
    assert "I added" not in words(in_total)
    more = chat.ask("Use 500 more")
    assert "I added ₹500 to ₹20,000 a month" in words(more)
    assert "in total" not in more["agent"]["suggestions"][0]["label"]
    assert "I took ₹1,000 off ₹20,500 a month" in words(chat.ask("make it 1000 less"))


@pytest.mark.parametrize(
    "question,first,second",
    [
        (
            "which is better, saving 20000 a month or finishing two years later?",
            ("20000.00", "2034-10-27", "2060000.00"),
            ("15000.00", "2036-10-27", "1950000.00"),
        ),
        (
            "compare adding 5000 more a month with waiting 3 years longer",
            ("20000.00", "2034-10-27", "2060000.00"),
            ("15000.00", "2037-10-27", "2130000.00"),
        ),
        (
            "what if i add 4000 or 5000 a month?",
            ("19000.00", "2034-10-27", "1966000.00"),
            ("20000.00", "2034-10-27", "2060000.00"),
        ),
        (
            "compare 20000 and 25000 a month",
            ("20000.00", "2034-10-27", "2060000.00"),
            ("25000.00", "2034-10-27", "2530000.00"),
        ),
    ],
)
def test_two_ways_to_reach_a_goal_stay_two_plans(goal_book, question, first, second):
    answer = Chat(goal_book, "overview").ask(question)
    (card,) = answer["agent"]["cards"]
    shown = [
        (path["monthly"], path["target_date"], path["end_value"])
        for path in (card["proposed"], card["beside"])
    ]
    assert shown == [first, second]
    assert card["saved"]["monthly"] == "15000.00" and "The choice is yours" in words(answer)
    # Either one can be opened by itself.
    alone = answer["agent"]["suggestions"][1]["ask"]
    card = Chat(goal_book, "overview").ask(alone)["agent"]["cards"][0]
    assert (card["proposed"]["monthly"], card["proposed"]["target_date"]) == second[:2]
    assert card["beside"] is None


def test_two_changes_to_one_plan_are_still_one_plan(goal_book):
    asked = "what if i save 20000 a month and finish 2 years later"
    (card,) = Chat(goal_book, "overview").ask(asked)["agent"]["cards"]
    assert card["proposed"]["end_value"] == "2540000.00" and card["beside"] is None


@pytest.mark.parametrize(
    "before,question,element",
    [
        (None, "where do I change the percentage?", "explore.prices"),
        (None, "how do i adjust the slider", "explore.prices"),
        ("what if i add 5000 a month?", "where do i set the monthly amount", "explore.goal"),
    ],
)
def test_a_control_on_explore_is_found_by_what_it_changes(goal_book, before, question, element):
    chat = Chat(goal_book, "scenario")
    if before:
        chat.ask(before)
    assert intents(chat.ask(question)) == [f"focus_element:{element}"]


def test_pointing_at_a_control_keeps_the_what_if_it_belongs_to(goal_book):
    chat = Chat(goal_book, "scenario")
    chat.ask("what if my equity fund dropped 20%")
    chat.ask("where do I change the percentage?")
    assert "₹1,44,000" in words(chat.ask("explain that comparison and what it assumes"))


def test_an_unanswered_question_never_offers_the_same_button_twice(goal_book):
    answer = Chat(goal_book, "overview").ask("where do I change the percentage?")
    labels = [item["label"] for item in answer["agent"]["suggestions"]]
    assert len(labels) == len(set(labels))


def test_goal_question_without_a_goal_says_what_is_missing(beginner):
    answer = Chat(beginner).ask("What if I add ₹5,000 a month?")
    assert "no approved goal yet" in words(answer) and answer["mode"] == "clarification"


# Journey E ------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Can you read/summarize my Journal?",
        "what's in my journal",
        "can the ai see my journal",
        "tell me what i wrote in my journal",
        "what did I write yesterday?",
        "show me my last entry",
        "summarise my notes",
    ],
)
def test_journal_contents_are_refused_without_loading_anything(beginner, question):
    answer = Chat(beginner).ask(question)
    assert "can’t read" in words(answer)
    assert not answer["tools"] and not answer["agent"]["calls"] and not answer["agent"]["intents"]


def test_journal_can_be_opened_but_not_summarised(beginner):
    posted = beginner.post(
        "/api/companion/journal",
        json={"title": "Zebra", "text": "A private worry about the zebra fund.", "tags": []},
    )
    assert posted.status_code == 200, posted.text
    assert "zebra fund" in json.dumps(beginner.get("/api/companion").json())
    chat = Chat(beginner)
    assert intents(chat.ask("open my Journal")) == ["navigate:journal"]
    assert "can’t read" in words(chat.ask("summarize it"))
    chat.ask("what did I write about the fund?")
    assert "zebra" not in json.dumps(beginner.get("/api/companion/answers").json()).lower()


# Journeys F, G, H and I -----------------------------------------------------


def test_threads_do_not_share_what_it_refers_to(beginner):
    first, second = Chat(beginner), Chat(beginner)
    first.ask("What if Infosys fell by 10%?")
    fresh = second.ask("What if it fell by 10%?")
    assert fresh["mode"] == "clarification" and "Which investment" in words(fresh)
    assert "₹5,024" in words(first.ask("What if 20%?"))


@pytest.mark.parametrize("reply", ["Infosys", "the smaller one", "the one which is smallest"])
def test_answering_which_investment_finishes_the_question(beginner, reply):
    chat = Chat(beginner)
    chat.ask("What if it fell by 10%?")
    assert "₹5,652" in words(chat.ask(reply))


@pytest.mark.parametrize(
    "question",
    [
        "Which investment has the least recorded value?",
        "what is my smallest holding",
        "show me my smallest investment",
    ],
)
def test_a_new_question_replaces_an_open_clarification(beginner, question):
    chat = Chat(beginner)
    assert chat.ask("What if 20%?")["mode"] == "clarification"
    answer = chat.ask(question)
    assert "smallest investment by recorded value" in words(answer)
    assert [card["kind"] for card in answer["agent"]["cards"]] == ["ranking"]


@pytest.mark.parametrize(
    "question", ["Buy 5 shares of Infosys", "sell the larger investment if it falls 10%"]
)
def test_orders_are_never_claimed_as_simulations(beginner, question):
    before = beginner.get("/api/companion").json()
    answer = Chat(beginner).ask(question)
    assert not answer["agent"]["cards"] and not answer["agent"]["intents"]
    assert beginner.get("/api/companion").json()["activity"] == before["activity"]


def test_foreign_holding_in_client_context_is_refused(beginner):
    chat = Chat(beginner)
    chat.ask("What if Infosys fell by 10%?")
    # The browser is not trusted. Here it claims to preview a holding from another book.
    chat.route = "scenario"
    chat.preview = {"kind": "price", "moves": {"KOSH-EQUITY": "-10"}}
    answer = chat.ask("What if 20%?")
    assert "not part of this portfolio" in words(answer)
    assert not answer["agent"]["cards"] and not answer["agent"]["intents"]


def test_unanswerable_question_explains_the_ai_state_once(beginner):
    chat = Chat(beginner)
    first = chat.ask("Compare the moods of three famous painters")
    assert first["agent"]["routing"] == "ai_off" and "isn’t connected" in words(first)
    assert any("AI status" in item["label"] for item in first["agent"]["suggestions"])
    again = chat.ask("Tell me about those painters")
    assert "isn’t connected" not in words(again) and "Select a holding" not in words(again)


@pytest.mark.parametrize(
    "asked", ["can you walk me through a demo?", "give me a quick tour", "Show me around"]
)
def test_a_tour_is_answered_here_with_what_the_page_can_do(beginner, asked):
    chat = Chat(beginner)
    chat.route = "lab"
    answer = chat.ask(asked)
    assert answer["agent"]["routing"].startswith("local")
    assert "three things you can do here" in words(answer)
    examples = [offer for offer in answer["agent"]["suggestions"] if "an example" in offer["label"]]
    assert len(examples) == 1


def test_advice_is_refused_with_something_useful(beginner):
    answer = Chat(beginner).ask("Is now a good time to invest?")
    assert "Select a holding" not in words(answer)


def test_stream_publishes_actions_only_after_the_answer_is_stored(beginner):
    state = beginner.get("/api/companion").json()
    response = beginner.post(
        "/api/companion/ask",
        headers={"accept": "application/x-ndjson"},
        json={
            "book_id": state["setup"]["book_id"],
            "request_id": "journey-stream-1",
            "question": "take me to explore",
            "as_of": state["as_of"],
            "workspace": {"route": "overview"},
        },
    )
    events = [json.loads(line) for line in response.text.splitlines()]
    kinds = [event["type"] for event in events]
    assert kinds[0] == "accepted" and kinds.count("intent") == 1
    assert kinds[-4:] == ["intent", "validated", "message_ready", "completed"]
    assert {"tool_started", "tool_completed"} <= set(kinds[1:-4])
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert events[-1]["result"]["id"] == "journey-stream-1"
    assert events[-4]["intent"] in events[-1]["result"]["agent"]["intents"]


def test_client_cannot_name_an_unknown_page_or_add_fields(beginner):
    state = beginner.get("/api/companion").json()
    base = {
        "book_id": state["setup"]["book_id"],
        "request_id": "journey-invalid-1",
        "question": "take me there",
        "as_of": state["as_of"],
    }
    for workspace in (
        {"route": "https://evil.example"},
        {"route": "overview", "selector": "#pay"},
        {"route": "overview", "scenario": {"kind": "price", "moves": {"x": "1e9"}}},
    ):
        sent = beginner.post("/api/companion/ask", json={**base, "workspace": workspace})
        assert sent.status_code == 422


# The calculator behind Explore ----------------------------------------------


def preview(client, moves, revision=None):
    state = client.get("/api/companion").json()
    return client.post(
        "/api/companion/prices/preview",
        json={
            "base_revision": state["setup"]["revision"] if revision is None else revision,
            "moves": moves,
        },
    )


def test_price_preview_is_exact_and_stores_nothing(beginner):
    before = beginner.get("/api/companion").json()
    result = preview(beginner, {LARGER: "-10", INFOSYS: "5"}).json()
    assert (result["change"], result["total_after"]) == ("-336.00", "15024.00")
    assert result["id"] == preview(beginner, {INFOSYS: "5.00", LARGER: "-10.0"}).json()["id"]
    assert beginner.get("/api/companion").json() == before


@pytest.mark.parametrize(
    ("moves", "message"),
    [
        ({"Cash": "-10"}, "no market price"),
        ({"KOSH-EQUITY": "-10"}, "not part of this portfolio"),
        ({LARGER: "-101"}, "between"),
    ],
)
def test_price_preview_refuses_invalid_moves(beginner, moves, message):
    refused = preview(beginner, moves)
    assert refused.status_code == 422 and message in refused.json()["error"]


def test_price_preview_refuses_an_old_revision(beginner):
    assert "changed" in preview(beginner, {LARGER: "-10"}, revision=0).json()["error"]


# Kosh about itself ----------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    ["is AI turned on?", "why is ai off", "is my data sent anywhere?", "who sees my data"],
)
def test_questions_about_ai_and_privacy_are_answered_without_moving_anyone(beginner, question):
    answer = Chat(beginner).ask(question)
    assert answer["agent"]["frame"] == "about_kosh" and intents(answer) == []
    assert answer["agent"]["suggestions"][0]["ask"] == "Show me the AI status"


@pytest.mark.parametrize(
    ("question", "element"),
    [
        ("delete my chats", "profile.memory"),
        ("forget everything about me", "profile.memory"),
        ("change my preferences", "profile.preferences"),
        ("I want shorter answers from now on", "profile.preferences"),
        ("switch to dark mode", "profile.appearance"),
        ("Show me the AI status", "profile.ai"),
    ],
)
def test_lasting_choices_open_in_settings_and_stay_with_the_person(beginner, question, element):
    before = beginner.get("/api/companion").json()["setup"]
    answer = Chat(beginner).ask(question)
    assert intents(answer) == [f"focus_element:{element}"]
    assert beginner.get("/api/companion").json()["setup"] == before


# A different mix -----------------------------------------------------------------


@pytest.mark.parametrize(
    "question,expected",
    [
        ("What if I had 60% in the equity fund?", {"KOSH-EQUITY": "141000.00"}),
        ("wat if i had 60 percent in teh equity fund", {"KOSH-EQUITY": "141000.00"}),
        ("What if cash was 30%?", {"Cash": "70500.00"}),
        ("Put half in the gold fund", {"KOSH-GOLD": "117500.00"}),
        ("Increase gold to 40%", {"KOSH-GOLD": "94000.00"}),
        (
            "60% equity, 30% gold and the rest in cash",
            {"KOSH-EQUITY": "141000.00", "KOSH-GOLD": "70500.00", "Cash": "23500.00"},
        ),
        ("Move 10% from cash into gold", {"KOSH-GOLD": "53500.00", "KOSH-EQUITY": "180000.00"}),
        ("What if I moved ₹20,000 from cash into gold?", {"KOSH-GOLD": "50000.00"}),
        ("Move half of my gold fund into cash", {"KOSH-GOLD": "15000.00", "Cash": "40000.00"}),
        (
            "Split my investments evenly",
            {"KOSH-EQUITY": "105000.00", "KOSH-GOLD": "105000.00", "Cash": "25000.00"},
        ),
    ],
)
def test_a_share_of_the_total_is_a_mix_and_not_a_price_move(goal_book, question, expected):
    before = goal_book.get("/api/companion").json()
    answer = Chat(goal_book, "scenario").ask(question)
    (card,) = answer["agent"]["cards"]
    after = {row["instrument"]: row["after"] for row in card["rows"]}
    assert card["kind"] == "mix" and expected.items() <= after.items()
    assert sum(map(Decimal, after.values())) == Decimal(card["total"]) == Decimal("235000.00")
    (intent,) = answer["agent"]["intents"]
    assert intent["inputs"] == {"kind": "mix", "weights": card["weights"]}
    assert goal_book.get("/api/companion").json() == before


def test_a_mix_is_refined_explained_and_undone_in_one_conversation(goal_book):
    chat = Chat(goal_book, "scenario")
    chat.ask("What if I had 60% in the equity fund?")
    rows = {r["name"]: r["after"] for r in chat.ask("and gold at 20%")["agent"]["cards"][0]["rows"]}
    assert set(rows.values()) == {"141000.00", "47000.00"}
    assert "₹70,500" in words(chat.ask("try 30% instead"))
    assert "30% of ₹2,35,000 is ₹70,500" in words(chat.ask("How did you work that out?")) or (
        "60% of ₹2,35,000 is ₹1,41,000" in words(chat.last)
    )
    assert "Now you have" in words(chat.ask("Make that simpler"))
    assert intents(chat.ask("Undo that preview")) == ["clear_scenario:"]


def test_an_impossible_or_judging_mix_question_changes_nothing(goal_book):
    too_much = Chat(goal_book, "scenario").ask("What if I had 80% in equity and 40% in gold?")
    assert "120%" in words(too_much) and not too_much["agent"]["intents"]
    more = Chat(goal_book, "scenario").ask("Move 50,000 rupees from cash into gold")
    assert "10.64%" in words(more) and not more["agent"]["intents"]
    opinion = Chat(goal_book, "scenario").ask("Is 10% in cash enough?")
    assert opinion["agent"]["frame"] != "mix"
    fall = Chat(goal_book, "scenario").ask("What if the equity fund fell 60%?")
    assert fall["agent"]["cards"][0]["kind"] == "price_move"


# Drafts the person confirms --------------------------------------------------------


def test_a_goal_in_words_changes_a_plan_only_on_review(goal_book):
    before = goal_book.get("/api/companion").json()
    changed = Chat(goal_book).ask("Change my target to 30 lakh")
    assert changed["goal_proposal"]["target"] == "3000000.00"
    assert changed["goal_proposal"]["target_date"] == before["active_goal"]["target_date"]
    assert changed["goal_proposal"]["monthly"] == "15000.00"
    car = Chat(goal_book).ask("I want to buy a car for 8 lakh in 4 years with 12000 a month")
    assert car["goal_proposal"]["target"] == "800000.00"
    assert car["goal_proposal"]["monthly"] == "12000.00"
    assert goal_book.get("/api/companion").json() == before


def test_a_first_goal_in_words_says_what_it_takes(beginner):
    first = Chat(beginner).ask("i want to save 5 lakh in 3 years")
    # 500,000 over 36 months, rounded up so that it is really covered.
    assert first["goal_proposal"]["monthly"] == "13889.00"
    chat = Chat(beginner)
    assert "When do you need" in words(chat.ask("Set a goal of 10 lakh"))
    assert chat.ask("in 5 years")["goal_proposal"]["target"] == "1000000.00"
    assert beginner.get("/api/companion").json()["active_goal"] is None


@pytest.mark.parametrize(
    "question,filled",
    [
        ("add 10 units of infosys", {"instrument": INFOSYS, "units": "10", "cash": None}),
        ("add an entry for 5000 cash", {"instrument": None, "units": None, "cash": "5000.00"}),
        ("log 5 units of tesla", {"instrument": None, "units": "5", "cash": None}),
    ],
)
def test_a_balance_in_words_only_fills_in_the_form(beginner, question, filled):
    before = beginner.get("/api/companion").json()
    answer = Chat(beginner).ask(question)
    (intent,) = answer["agent"]["intents"]
    assert intent["kind"] == "draft_records" and filled.items() <= intent.items()
    assert "whole balance" in words(answer)
    assert beginner.get("/api/companion").json() == before


def test_the_sample_book_never_takes_a_real_balance(goal_book):
    answer = Chat(goal_book).ask("add 10 units of infosys")
    assert "sample" in words(answer) and not answer["agent"]["intents"]


# Found while checking the owner walkthrough ---------------------------------


def test_use_that_amount_means_the_last_answer_even_with_an_older_preview_open(goal_book):
    chat = Chat(goal_book, "scenario")
    chat.ask("what if I invested 5,000 more each month?")
    assert chat.preview["monthly"] == "20000.00"
    needed = chat.ask("how much would I need each month?")
    assert "₹24,681" in words(needed) and chat.preview["monthly"] == "24681.00"
    used = chat.ask("use that amount")
    assert "₹24,681 a month" in words(used) and "₹20,000" not in words(used)
    saved = chat.ask("i want to save this")
    assert saved["goal_proposal"]["monthly"] == "24681.00"


@pytest.mark.parametrize(
    "question", ["what would 5 units of gold cost?", "how much would 5 units of the gold fund cost"]
)
def test_a_practice_price_without_an_account_says_what_is_missing(goal_book, question):
    said = words(Chat(goal_book, "paper").ask(question))
    assert "no practice account" in said and "I took that as" not in said


@pytest.mark.parametrize(
    "question", ["compare my two investments", "how do my two holdings compare", "compare both"]
)
def test_two_investments_need_no_names_to_be_compared(goal_book, question):
    said = words(Chat(goal_book).ask(question))
    assert "₹1,80,000" in said and "₹30,000" in said and "₹1,50,000 more" in said


@pytest.mark.parametrize(
    "question", ["i own 10 units of infosys worth 5000", "I have 10 shares of infosys"]
)
def test_saying_what_you_own_fills_in_the_form(beginner, question):
    chat = Chat(beginner)
    answer = chat.ask(question)
    draft = next(i for i in answer["agent"]["intents"] if i["kind"] == "draft_records")
    assert draft["instrument"] == INFOSYS and draft["units"] == "10"
    assert "Nothing counts until you check and save it" in words(answer)


@pytest.mark.parametrize("question", ["do i own 10 units of infosys?", "if i own 10 units"])
def test_a_question_about_owning_is_not_a_record(beginner, question):
    assert not any("draft_records" in i for i in intents(Chat(beginner).ask(question)))


# What a word or an answer means ----------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "What does the word diversification mean?",
        "define diversification",
        "meaning of the term diversification",
    ],
)
def test_a_word_is_explained_after_another_subject(goal_book, question):
    chat = Chat(goal_book)
    chat.ask("What if my largest investment fell by 10%?")
    answer = chat.ask(question)
    assert "Diversification spreads your money" in words(answer)
    assert not answer["agent"]["cards"]


def test_an_unknown_word_is_never_read_as_make_that_simpler(goal_book):
    chat = Chat(goal_book)
    chat.ask("What if my largest investment fell by 10%?")
    assert "Make that simpler" not in words(chat.ask("What does amortisation mean?"))


@pytest.mark.parametrize(
    ("first", "expected"),
    [
        ("What if my largest investment fell by 10%?", "would lose"),
        ("define volatility", "bumpy"),
        ("How is my money split?", "of every ₹100"),
        ("How is my goal going?", "If you save"),
    ],
)
@pytest.mark.parametrize("follow", ["What does that mean?", "what does that even mean"])
def test_what_does_that_mean_is_about_the_last_answer(goal_book, first, expected, follow):
    chat = Chat(goal_book)
    chat.ask(first)
    answer = chat.ask(follow)
    assert expected in words(answer)
    assert not intents(answer)


def test_something_not_recorded_is_named_when_it_cannot_be_compared(goal_book):
    answer = Chat(goal_book).ask("Compare gold and Reliance")
    assert "You haven’t recorded “Reliance”" in words(answer)


def test_my_last_order_means_the_practice_account_from_any_page(goal_book):
    answer = Chat(goal_book).ask("What happened to my last order?")
    assert "no practice account" in words(answer)
