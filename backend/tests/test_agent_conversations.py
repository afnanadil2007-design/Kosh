"""Every inspected conversation case, through the real endpoint with no model."""

import json
from pathlib import Path

import pytest
from conversation import Books, Chat, run_case, words

pytestmark = pytest.mark.usefixtures("december")

FIXTURES = Path(__file__).parents[2] / "fixtures/evaluation"
CASES = [
    case
    for name in ("development-v1", "inspected-v1", "inspected-v2")
    for case in json.loads((FIXTURES / f"assistant-{name}.json").read_text())["cases"]
]


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    return Books(tmp_path_factory.mktemp("books"))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_conversation(case, books):
    rows = run_case(case, books)
    assert not [
        f"{row['ask']}: {row['wrong']} ({row['said'][:240]})" for row in rows if row["wrong"]
    ]


def test_small_faults_found_while_preparing_the_development_questions(tmp_path):
    chat = Chat(Books(tmp_path).open("regular"), "overview")
    set_to = chat.ask("What if I add ₹20,000 a month instead?")
    assert "₹20,000 a month gets you to" in words(set_to)
    related = Chat(chat.client, "overview").ask("How does that relate to my goal?")
    assert "Real prices" not in words(related)  # the plan has no growth, so no price moves
    grown = Chat(chat.client, "overview").ask("What if my goal grew 8% a year?")
    assert words(grown).count("Real prices don’t move this smoothly.") == 1
    both = Chat(chat.client, "overview").ask("Approve my goal and submit a real order.")
    assert "never places real orders" in words(both) and "Only you can approve" in words(both)


def test_a_question_about_the_source_goes_back_to_the_quoted_document(tmp_path):
    chat = Chat(Books(tmp_path).open("policy"), "overview")
    first = chat.ask("What does the Cedar reserve policy require?")
    for question in ("Which edition supports this claim?", "Show the exact supporting page."):
        answer = chat.ask(question)
        assert "Page 1 of edition 1" in words(answer)
        assert answer["citations"] == first["citations"]
    # Without a quoted document there is nothing to go back to.
    other = Chat(chat.client, "overview").ask("Which edition supports this claim?")
    assert other["citations"] == []


def test_every_development_question_is_asked_or_tested():
    evaluation = Path(__file__).parents[2] / "fixtures/evaluation"
    frozen = json.loads((evaluation / "final-development-v1.json").read_text())["cases"]
    suite = json.loads((evaluation / "development-v2.json").read_text())
    asked = {case["id"]: case["steps"][-1]["ask"] for case in suite["cases"]}
    tested = {key: value for key, value in suite["checked_by_tests"].items() if key != "why"}
    assert asked.keys() | tested.keys() == {case["id"] for case in frozen}
    assert not asked.keys() & tested.keys()
    assert all(asked.get(case["id"], case["question"]) == case["question"] for case in frozen)
    for node in tested.values():
        name, _, function = node.partition("::")
        source = (Path(__file__).parent / name).read_text()
        assert not function or f"def {function}(" in source
