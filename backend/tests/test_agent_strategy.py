"""Questions about strategy tests, through the real endpoint with no model."""

from contextlib import closing
from decimal import Decimal

import pytest
from conversation import Chat, words
from fastapi.testclient import TestClient
from kosh.agent.wording import whole
from kosh.main import create_app
from test_companion_assistant import HEADERS, approve, sampled
from test_strategy_report import replay


class StudioChat(Chat):
    """The browser stand-in, with a finished test on screen while Strategy Studio is open."""

    def __init__(self, client: TestClient, run: dict | None = None, route: str = "lab"):
        super().__init__(client, route)
        self.run = run
        self.line = "rules"

    def ask(self, question: str, **extra) -> dict:
        shown = self.run and {"run": self.run["id"], "line": self.line, "date": "2026-10-06"}
        workspace = {
            "route": self.route,
            "previous_route": self.previous,
            "scenario": self.preview if self.route == "scenario" else None,
            "test": shown if self.route == "lab" else None,
        }
        return super().ask(question, workspace=workspace, **extra)


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    client = TestClient(create_app(tmp_path_factory.mktemp("studio") / "book"), headers=HEADERS)
    approve(client, sampled(client))
    return client


@pytest.fixture(scope="module")
def quick(book):
    return replay(book, "sma_cross")


def aspect(answer: dict) -> str | None:
    turn = answer["agent"]
    return turn["focus"]["aspect"] if turn["frame"] == "strategy" else None


def kinds(answer: dict) -> list[str]:
    return [intent["kind"] for intent in answer["agent"]["intents"]]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Walk me through this result.", "result"),
        ("how did it do", "result"),
        ("did it beat buy and hold?", "result"),
        ("is this better than holding", "result"),
        ("i dont understand this", "result"),
        ("why did it do better than simply holding?", "why"),
        ("whats the reason it won", "why"),
        ("what did tradng cost", "costs"),
        ("how much were the fees", "costs"),
        ("what was the worst drawdown", "falls"),
        ("how far did it fall", "falls"),
        ("how many trades did it make", "trades"),
        ("what is the rule?", "rule"),
        ("when does it buy", "rule"),
        ("did it hold up in the final check", "check"),
        ("can i trust this", "trust"),
        ("will it keep working in future", "trust"),
        ("what happened on 12 march", "day"),
        ("show me the last trade", "day"),
        ("try a slower rule", "change"),
        ("what if the fee was 0.2%", "change"),
    ],
)
def test_a_question_beside_a_result_is_about_that_result(book, quick, question, expected):
    answer = StudioChat(book, quick).ask(question)
    assert aspect(answer) == expected, words(answer)
    assert answer["mode"] == "deterministic"


@pytest.mark.parametrize(
    "question",
    [
        "what can i do here?",
        "what is my largest investment",
        "how much cash do i have",
        "how is my goal going",
        "how is my portfolio doing",
        "what if my largest investment fell by 10%",
        "what if i add 5000 a month",
        "what is a drawdown?",
        "what does drawdown mean",
        "take me back to my portfolio",
        "show me an example",
        "can you read my journal",
        "should i buy gold",
        "why is the sky blue",
    ],
)
def test_other_subjects_are_not_taken_for_the_result_on_screen(book, quick, question):
    assert aspect(StudioChat(book, quick).ask(question)) is None


def test_the_answer_uses_the_frozen_figures(book, quick):
    result = quick["result"]
    rule, holding = result["families"]["rules"], result["baseline"]
    chat = StudioChat(book, quick)
    text = words(chat.ask("Walk me through this result."))
    gap = Decimal(rule["final"]) - Decimal(holding["final"])
    for figure in (rule["final"], holding["final"], gap):
        assert whole(figure) in text
    assert "ahead of it" in text and "made up" in text
    costs = words(chat.ask("and the costs?"))
    assert whole(rule["total_costs"]) in costs and whole(holding["total_costs"]) in costs
    assert f"{len(rule['fills'])} trades" in costs


def test_a_warning_given_once_is_not_repeated_by_the_next_answer(book, quick):
    chat = StudioChat(book, quick)
    assert "made up" in words(chat.ask("how did it do"))
    assert "made up" not in words(chat.ask("why did it win"))


def test_simpler_and_a_named_line_keep_the_part_being_discussed(book, quick):
    chat = StudioChat(book, quick)
    chat.ask("what did trading cost")
    simpler = chat.ask("make that simpler")
    assert aspect(simpler) == "costs" and simpler["agent"]["depth"] == "simple"
    other = chat.ask("what about rebalancing")
    assert aspect(other) == "costs"
    assert whole(quick["result"]["families"]["rebalance"]["total_costs"]) in words(other)


def test_the_page_moves_only_when_asked_to(book, quick):
    chat = StudioChat(book, quick)
    asked = chat.ask("what was the worst fall")
    assert not kinds(asked) and not asked["agent"]["cards"]  # the page beside it has the table
    lowest = chat.ask("show me the lowest point")["agent"]["intents"][0]
    curve = quick["result"]["families"]["rules"]["curve"]
    deepest = max(curve, key=lambda point: Decimal(point["drawdown_pct"]))
    assert (lowest["kind"], lowest["date"], lowest["falls"]) == ("show_test", deepest["date"], True)


@pytest.mark.parametrize(
    ("question", "date"),
    [
        ("what happened on 12 march 2026", "2026-03-12"),
        ("what happened on 12 march", "2026-03-12"),
        ("what happened on march 14", "2026-03-13"),  # a Saturday
    ],
)
def test_a_named_day_is_found_in_the_test(book, quick, question, date):
    answer = StudioChat(book, quick).ask(question)
    point = next(p for p in quick["result"]["families"]["rules"]["curve"] if p["date"] == date)
    assert answer["agent"]["intents"][0]["date"] == date
    assert whole(point["equity"])[:6] in words(answer)
    assert ("no prices" in words(answer)) == ("14" in question)


def test_a_day_outside_the_test_is_refused_with_its_dates(book, quick):
    text = words(StudioChat(book, quick).ask("what happened on 1 january 2024"))
    assert "21 May 2025 to 6 October 2026" in text


def test_away_from_the_studio_a_card_carries_the_table_and_can_be_opened(book, quick):
    chat = StudioChat(book, quick, "overview")
    first = chat.ask("how did my strategy do?")
    assert first["agent"]["cards"][0]["kind"] == "strategy" and not kinds(first)
    opened = chat.ask("take me to the studio")
    assert kinds(opened) == ["show_test"]
    assert opened["agent"]["intents"][0]["run"] == first["agent"]["cards"][0]["run"]


@pytest.mark.parametrize(
    ("question", "first"),
    [
        ("did it beat buy and hold?", "Yes. The quick"),
        ("is this better than holding", "Yes. The quick"),
        ("did it do worse than holding?", "No. The quick"),
        ("how did it do", "The quick"),
        ("why did it beat holding", "It sat out"),
    ],
)
def test_a_yes_or_no_question_gets_its_answer_first(book, quick, question, first):
    assert words(StudioChat(book, quick).ask(question)).startswith(first)


def test_show_me_opens_the_part_being_discussed(book, quick):
    chat = StudioChat(book, quick, "overview")
    chat.ask("how did my strategy do?")
    chat.ask("what was the worst fall")
    (intent,) = chat.ask("show me")["agent"]["intents"]
    assert (intent["kind"], intent["falls"]) == ("show_test", True)
    # With nothing to point at, the same words are not taken for a test.
    assert aspect(StudioChat(book, quick, "overview").ask("show me")) is None


def test_a_new_page_makes_its_own_result_the_subject(book, quick):
    chat = StudioChat(book, quick, "overview")
    chat.ask("what if my largest investment fell by 10%")
    chat.route = "lab"
    assert aspect(chat.ask("explain this")) == "result"
    # After that, naming a holding goes back to holdings and stays there.
    assert chat.ask("what if my largest investment fell by 20%")["agent"]["frame"] == "price"
    assert chat.ask("make it simpler")["agent"]["frame"] == "price"


def test_a_draft_is_checked_and_never_run(book, quick):
    def runs() -> int:
        with closing(book.app.state.service.store.connect()) as db:
            return db.execute("SELECT COUNT(*) FROM companion_runs").fetchone()[0]

    before = runs()
    chat = StudioChat(book, quick)
    slower = chat.ask("try the slower rule")
    assert slower["agent"]["intents"][0]["rule"] == "sma_50_200"
    assert "50-day average" in words(slower) and "until you press" in words(slower)
    assert "dates may move" in words(slower)  # the slow rule can't start as early
    fee = chat.ask("use a 0.2% fee")["agent"]["intents"][0]
    assert (fee["kind"], fee["fee_pct"], fee["rule"]) == ("draft_test", "0.2", None)
    refused = chat.ask("what if the fee was 5%")
    assert "at most 1%" in words(refused) and not kinds(refused)
    assert "already used" in words(chat.ask("try the quicker rule"))
    assert kinds(StudioChat(book, None, "overview").ask("test a rule")) == ["draft_test"]
    assert runs() == before


def test_a_foreign_test_is_refused(book, quick):
    answer = StudioChat(book, {"id": "someone-elses-test"}).ask("walk me through this result")
    assert "not in this book" in words(answer) and not answer["agent"]["cards"]


def test_no_finished_test_offers_to_set_one_up(tmp_path):
    client = TestClient(create_app(tmp_path / "book"), headers=HEADERS)
    approve(client, sampled(client))
    answer = StudioChat(client).ask("how did my strategy do?")
    assert "no finished test" in words(answer)
    assert answer["agent"]["suggestions"][0]["ask"] == "Test a rule"


def test_a_test_the_chat_set_up_is_compared_with_the_one_before(tmp_path):
    client = TestClient(create_app(tmp_path / "book"), headers=HEADERS)
    approve(client, sampled(client))
    chat = StudioChat(client, replay(client, "sma_cross"))
    chat.ask("try the slower rule")
    chat.run = replay(client, "sma_50_200")  # the person presses Run
    compared = chat.ask("did that do better?")
    (card,) = compared["agent"]["cards"]
    assert [report["rule"] for report in card["reports"]] == ["Slow trend rule", "Quick trend rule"]
    assert card["differences"] == ["dates"]
    assert words(compared).startswith("No. The slow trend rule ended")
    assert "on its own dates" in words(compared)
    assert not words(chat.ask("compare it with the last test")).startswith(("Yes", "No."))
    # This rule never bought in these dates, so it has no story about falls or timing.
    assert "never bought anything" in words(chat.ask("walk me through this result"))
    assert "signal to buy never came" in words(chat.ask("why did it fall behind"))
    named = chat.ask("how did the quick rule do?")
    assert named["agent"]["intents"][0]["run"] == card["runs"][1]
