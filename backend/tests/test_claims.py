"""Sentences like the ones a model writes, each checked against the facts it was given."""

import pytest
from kosh.agent.claims import check, fault, figures, mend, straight

NAMES = ["Equity fund", "Gold fund", "Cash"]
BOOK = (
    "Recorded total ₹2,35,000, cash included: Equity fund ₹1,80,000 (76.6%), "
    "Gold fund ₹30,000 (12.77%), Cash ₹25,000 (10.64%). Goal Education: ₹25,00,000 by 27 October "
    "2034. Saving ₹15,000 a month reaches ₹15,90,000 by then, ₹9,10,000 short, assuming no growth. "
    "To close the gap: ₹24,681 a month keeps the date, or ₹15,000 a month finishes on "
    "27 November 2039."
)


@pytest.mark.parametrize(
    "sentence",
    [
        "Most of your money, about 77%, sits in the Equity fund.",
        "About three\u2011quarters is in the Equity fund, so a rough patch there matters most.",
        "≈\u202f77\u202f% of it is in one place.",
        "Roughly one\u2011eighth is in gold and about a tenth is cash.",
        "You have ₹2.35 lakh recorded, and ₹25,000 of that is cash.",
        "Cash is roughly 10% of the total.",
        "Three out of four rupees are in the Equity fund.",
        "The rest, ₹25,000, is cash you can reach easily.",
        "The Equity fund is much larger than the Gold fund.",
        "Your Gold fund is smaller than your Equity fund.",
        "Saving ₹15,000 a month gets you to ₹15.9 lakh by October 2034.",
        "That leaves you ₹9.1 lakh short of your ₹25 lakh target.",
        "To keep the date you would need ₹24,681 a month.",
        "At ₹15,000 a month you would get there in November 2039.",
        "The plan assumes no growth, so real results will differ.",
        "Nobody can promise what prices will do.",
        "If prices fall, the part in equity would feel it most.",
        "Before you invest, consider how long you can leave the money.",
        "You should understand the risks before you invest.",
        "It is worth asking whether people buy it for its uses or for its price.",
        "Spreading money across different things is called diversification.",
        "I can’t see your private notes, so I can’t tell how you’ve been feeling.",
        "Silver is used in electronics, solar panels and jewellery.",
        "If you add more each month, the gap gets smaller.",
        "Waiting longer also closes the gap, because you keep adding money.",
        "You aren’t on track yet, because the plan ends short.",
        # Written by the model in live session 3, and wrongly cut.
        "To hit the target you’d need to raise your monthly saving to roughly ₹24,700.",
        "The gold fund makes up roughly 13% with ₹30,000, and the remaining 10% is cash, amounting "
        "to ₹25,000.",
        "Most of it, about ₹1.8 lakh, is in a broad equity fund; a smaller part, ₹30,000, is in a "
        "gold fund; and the remaining ₹25,000 is just sitting as cash.",
    ],
)
def test_a_fair_sentence_is_kept(sentence):
    assert fault(straight(sentence), evidence=BOOK, question="", names=NAMES) is None


@pytest.mark.parametrize(
    "sentence,why",
    [
        ("You would lose about ₹47,000.", "figure"),
        ("About ₹2.5 lakh is recorded.", "figure"),
        ("You would need about ₹20,000 a month.", "figure"),
        ("You would need roughly ₹24,600 a month.", "figure"),
        ("You would need ₹24,700 a month.", "figure"),
        ("That leaves you roughly ₹9.1 million short.", "figure"),
        ("The gold fund is worth ₹1,80,000.", "owner"),
        ("A\u00a0full 92\u202f% is in equity.", "figure"),
        ("Seventy-one percent of it is in equity.", "figure"),
        ("Cash is exactly 15% of it.", "figure"),
        ("About one\u2011third is in equity.", "share"),
        ("Nearly ½ of it is in one fund.", "share"),
        ("Nine out of ten rupees are in gold.", "share"),
        ("Your money could double.", "share"),
        ("It might grow five times.", "share"),
        ("You get there by March 2034.", "date"),
        ("The Gold fund is worth ₹1,80,000.", "owner"),
        ("You already have ₹2.35 lakh invested.", "total"),
        ("The total would rise from ₹2,35,000 to ₹1,80,000.", "direction"),
        ("It falls from ₹1,80,000 to ₹2,35,000.", "direction"),
        ("The Gold fund is larger than the Equity fund.", "direction"),
        ("The Equity fund is smaller than the Gold fund.", "direction"),
        ("Waiting just lets time pass, but the shortfall stays the same.", "conclusion"),
        ("Waiting longer won’t help close it.", "conclusion"),
        ("The extra contributions compound over the years.", "conclusion"),
        ("You are on track for your goal.", "conclusion"),
        ("That is about $9.", "currency"),
        ("Read more at https://example.com today.", "link"),
        ("I have opened Explore for you.", "action"),
        ("The order was placed.", "action"),
        ("Buy more of the equity fund.", "advice"),
        ("You should sell some gold now.", "advice"),
        ("A modest shift toward other assets could help you get there.", "advice"),
        ("Moving some of it into gold would steady things.", "advice"),
        ("It is guaranteed to recover.", "certainty"),
        ("Your Journal says you were worried.", "private"),
    ],
)
def test_a_sentence_that_isnt_supported_is_left_out(sentence, why):
    assert fault(straight(sentence), evidence=BOOK, question="", names=NAMES) == why


@pytest.mark.parametrize(
    "sentence,evidence,kept",
    [
        ("About ₹2.35 lakh is recorded.", "It adds up to ₹2,35,000.", True),
        ("About ₹2.5 lakh is recorded.", "It adds up to ₹2,35,000.", False),
        ("It fell ten percent.", "It fell 10%.", True),
        ("It fell twenty percent.", "It fell 10%.", False),
        ("There are 3 things to know.", "", True),
        ("That is 3% of it.", "It is ₹3.", False),
        ("Equity is half of the total.", "Equity is ₹65,000 of ₹2,35,000.", False),
        ("Returns are never guaranteed.", "", True),
        ("I can’t tell you whether you should buy it.", "", True),
        ("Buy more of the equity fund.", "", False),
        ("The order was placed.", "", False),
        ("If you added more each month, the path would rise.", "", True),
        ("**Diversification** spreads risk.", "", True),
        ("See [this](http://x.y).", "", False),
    ],
)
def test_the_check_on_one_sentence(sentence, evidence, kept):
    assert bool(check(sentence, evidence=evidence, question="").text) is kept


def test_a_numbered_list_loses_its_numbers_and_not_its_sentences():
    checked = check(
        "1. Ask why it is popular.\n2. Look at how much sits in one place.",
        evidence="",
        question="",
    )
    assert checked.text == "Ask why it is popular. Look at how much sits in one place."
    assert not checked.left_out


def test_a_sentence_that_points_at_a_missing_one_goes_with_it():
    text = "Equity is most of it. You would lose ₹47,000. That is a lot. Cash is ₹25,000."
    checked = check(text, evidence=BOOK, question="", names=NAMES)
    assert checked.text == "Equity is most of it. Cash is ₹25,000."
    assert [item.partition(":")[0] for item in checked.left_out] == [
        "figure",
        "follows a sentence that was left out",
    ]


def test_figures_read_indian_units_words_and_rounding():
    read = [(str(f.value), f.percent) for f in figures("₹2.35 lakh, seventy-seven percent, ₹3 cr")]
    assert read == [("235000.00", False), ("77", True), ("30000000", False)]


DROP = (
    "Equity fund goes from ₹1,80,000 to ₹1,62,000, a loss of ₹18,000. "
    "Your total would go from ₹2,35,000 to ₹2,17,000, down 7.66%."
)
PLAN = "To close the gap: ₹24,681 a month, ₹9,681 more, keeps the date. "


@pytest.mark.parametrize(
    ("evidence", "sentence"),
    [
        (BOOK, "You save ₹15,000 a year."),
        (BOOK, "You save ₹1,80,000 a month."),
        (BOOK, "You are ₹9,10,000 ahead of the target."),
        (BOOK, "You will have ₹9,10,000 more than you need."),
        (BOOK, "The plan leaves a surplus of ₹9,10,000."),
        (BOOK, "The shortfall is ₹15,90,000."),
        (BOOK, "Your target is ₹15,90,000."),
        (BOOK, "You need ₹24,681 more each month."),
        (BOOK, "You have ₹2 lakh recorded."),
        (BOOK, "You are ₹9.1 crore short."),
        (BOOK, "You are ₹91 lakh short."),
        (DROP, "The Equity fund gains ₹18,000."),
        (DROP, "Your total rises by ₹18,000."),
        (DROP, "Your total goes up 7.66%."),
        (DROP, "The Equity fund would fall 7.66%."),
        (DROP, "You would lose ₹1,62,000."),
        (DROP, "Your total would be ₹2,17,000 lower."),
    ],
)
def test_a_known_figure_in_the_wrong_place_is_left_out(evidence, sentence):
    assert fault(sentence, evidence=evidence, question="How is it going?", names=NAMES)


@pytest.mark.parametrize(
    ("evidence", "sentence"),
    [
        (BOOK, "You are ₹9 lakh short."),
        (BOOK, "You have ₹2.4 lakh recorded."),
        (BOOK, "The plan falls ₹9,10,000 short of ₹25,00,000."),
        (BOOK, "At ₹15,000 per month you reach ₹15.9 lakh."),
        (BOOK, "Your monthly ₹15,000 is a steady start."),
        (PLAN + BOOK, "You would need about ₹9,700 more each month."),
        (PLAN + BOOK, "Raising it to roughly ₹24,700 a month keeps the date."),
        (DROP, "Your total would drop by 7.66%."),
        (DROP, "You would lose ₹18,000, and the total would be ₹2.17 lakh."),
        (DROP, "A loss of ₹18,000 takes the total to ₹2,17,000."),
    ],
)
def test_a_known_figure_in_its_place_is_kept(evidence, sentence):
    why = fault(sentence, evidence=evidence, question="How is it going?", names=NAMES)
    assert why is None


# Figures Kosh puts right -------------------------------------------------------------

SPLIT = (
    "Recorded total ₹2,35,000, cash included: Sample broad equity fund ₹1,80,000 (76.6%), "
    "Sample gold fund ₹30,000 (12.77%), Cash ₹25,000 (10.64%)."
)
PLAN = "Goal: ₹25,00,000 by 27 October 2034. Saving ₹15,000 a month reaches ₹15,90,000 by then."


@pytest.mark.parametrize(
    ("written", "shown", "changes"),
    [
        ("You reach ₹15.9 million by then.", "You reach ₹15.9 lakh by then.", 1),
        ("Your goal is ₹25 million.", "Your goal is ₹25 lakh.", 1),
        ("Gold is about 30 thousand (0.30 lakh).", "Gold is about ₹30,000.", 0),
        ("You have 2.35 lakh.", "You have ₹2.35 lakh.", 0),
        ("Cash is 10% (₹25,000).", "Cash is 10.64% (₹25,000).", 1),
        ("Cash is 11% (₹25,000).", "Cash is 11% (₹25,000).", 0),  # fair rounding is left alone
    ],
)
def test_a_slip_with_one_recorded_match_is_put_right(written, shown, changes):
    mended, changed = mend(written, f"{SPLIT} {PLAN}")
    assert (mended, len(changed)) == (shown, changes)


@pytest.mark.parametrize(
    "written",
    [
        "You reach ₹17 million by then.",  # no such figure on any scale
        "You reach ₹159 million by then.",  # a hundred times too large
        "Gold is about 40 thousand.",
        "Cash is 10%.",  # nothing beside it says which share is meant
        "Cash is 9% (₹25,000).",
        "Gold is 10% (₹30,000).",
        "Cash is 25% (₹30,000).",
    ],
)
def test_anything_else_wrong_stays_as_written_and_is_left_out(written):
    evidence = f"{SPLIT} {PLAN}"
    assert mend(written, evidence) == (written, ())
    assert not check(written, evidence=evidence, question="How am I doing?").text


def test_a_real_million_is_written_the_indian_way_and_not_called_a_lakh():
    evidence = "Recorded total ₹50,00,000, cash included: Cash ₹5,00,000 (10%)."
    assert mend("You have ₹5 million.", evidence) == ("You have ₹50,00,000.", ())


def test_a_million_without_a_sign_is_a_figure_like_any_other():
    evidence = f"{SPLIT} {PLAN}"
    assert not check("You are 9.3 million short.", evidence=evidence, question="Am I short?").text


def test_putting_a_figure_right_never_excuses_the_rest_of_the_sentence():
    evidence = f"{SPLIT} {PLAN}"
    for text in (
        "You reach ₹15.9 million by then, so buy more gold.",
        "You reach ₹15.9 million a year.",
        "You are guaranteed ₹15.9 million by then.",
    ):
        assert not check(text, evidence=evidence, question="How am I doing?").text


@pytest.mark.parametrize(
    ("sentence", "why"),
    [
        ("Gold is the smaller part, so buy more of it.", "advice"),
        ("So sell the equity fund.", "advice"),
        ("Its value moves as investors buy and sell the shares it holds.", None),
        ("A fee applies each time, so buying often costs more.", None),
    ],
)
def test_an_instruction_to_trade_is_caught_anywhere_in_the_sentence(sentence, why):
    assert fault(sentence, evidence=SPLIT, question="What is gold?") == why


def test_a_hope_at_the_end_is_cut_and_a_hope_alone_is_not_kept():
    kept = check(
        "Gold is 12.77% (₹30,000), giving you a hedge against market falls.",
        evidence=SPLIT,
        question="How am I doing?",
    )
    assert kept.text == "Gold is 12.77% (₹30,000)." and not kept.left_out
    assert kept.trimmed == ("promise: giving you a hedge against market falls.",)
    assert not check("Gold protects you from market falls.", evidence="", question="Gold?").text
