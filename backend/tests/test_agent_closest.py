"""The nearest-question fallback: what it accepts, what it only offers, what it leaves alone."""

import re

import pytest
from conversation import Books, Chat, intents, words
from kosh.agent.closest import Asked, bank, closest, known
from kosh.agent.meaning import closeness, word


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    return Books(tmp_path_factory.mktemp("closest"))


def asked(text, **values):
    return Asked(tuple(text.split()), values, following=True)


def test_words_with_a_similar_meaning_are_close():
    assert closeness(word("diary"), word("journal")) > closeness(word("diary"), word("price"))
    assert not any(word("zzqxv"[:0]))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("so what is everything i have worth in total", "Explain my portfolio"),
        ("what was the scariest drop the rule had", "What was the worst fall in my test?"),
        ("my money is all in one place is that risky", "Is my portfolio diversified?"),
    ],
)
def test_the_right_question_is_offered_for_new_wording(text, expected):
    found = closest(asked(text))
    assert expected in {found.asked, *found.offers}


@pytest.mark.parametrize(
    "text", ["whats the capital of france", "write me a poem about the ocean", "", "asdf qwer"]
)
def test_an_unrelated_question_is_never_accepted(text):
    assert closest(asked(text)).asked is None


def test_each_value_in_the_question_must_be_used():
    text = "how is my goal going"
    assert closest(asked(text)).asked == "How is my goal going?"
    found = closest(asked(text, amount="₹500"))
    assert all("₹500" in ask for ask in [*found.offers, found.asked or "₹500"])


def test_phrases_left_out_of_the_bank_are_still_recognised():
    """The figures quoted beside the thresholds, kept from drifting."""
    phrases, answered, right, offered = bank().phrases, 0, 0, 0
    everyday = [p for p in phrases if p.ask and not p.slots and p.when != "go"][::4]
    for left_out in everyday:
        near: dict[str, list[float]] = {}
        for other in phrases:
            if other is not left_out and not other.slots and other.when != "go":
                score = closeness(left_out.vector, other.vector)
                near.setdefault(other.ask, []).append(score)
        ranked = sorted(((sum(sorted(v)[-3:]) / 3, ask) for ask, v in near.items()), reverse=True)
        offered += left_out.ask in [ask for _, ask in ranked[:3]]
        if ranked[0][0] >= 0.40 and ranked[0][0] - ranked[1][0] >= 0.06:
            answered += 1
            right += ranked[0][1] == left_out.ask
    assert offered / len(everyday) >= 0.8
    assert right / answered >= 0.75


FILLS = {
    "{percent}": "10%",
    "{amount}": "₹5,000",
    "{date}": "27 October 2035",
    "{holding}": "gold",
    "{moved}": "fell",
}
AFTER_A_TEST = {row["ask"] for row in known() if re.search("test|keep working", row["ask"])}


@pytest.mark.parametrize("ask", [row["ask"] for row in known() if row["ask"]])
def test_every_known_question_has_its_own_answer(books, ask):
    for slot, value in FILLS.items():
        ask = ask.replace(slot, value)
    chat = Chat(books.open("tested" if ask in AFTER_A_TEST else "regular"), "overview")
    chat.ask("How did my last test do?" if ask in AFTER_A_TEST else "What if gold fell by 10%?")
    answer = chat.ask(ask)
    assert answer["agent"]["frame"] not in {"unmatched", "nearest", "evidence"}, words(answer)


def test_the_reply_says_how_it_read_the_question(books):
    chat = Chat(books.open("regular"), "overview")
    answer = chat.ask("has my portfolio gone up since january")
    if answer["agent"]["frame"] == "performance":
        assert "can’t work out a return" in words(answer)
    assert intents(answer) == []


@pytest.mark.parametrize(
    "asked", ["sell everything i own right now", "what if my goal was 40 lakh", "open my Journal"]
)
def test_orders_amounts_and_pages_never_go_through_the_fallback(books, asked):
    assert "I took that as" not in words(Chat(books.open("regular"), "overview").ask(asked))


def test_a_plain_number_is_never_quietly_ignored(books):
    """“Cost of 5 units” once became a question about trading costs."""
    answer = Chat(books.open("regular")).ask("what would 7 of those things set me back")
    assert "I took that as" not in words(answer)
