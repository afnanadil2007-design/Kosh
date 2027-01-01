"""Which kind of question it is, and what the model is therefore told."""

import pytest
from kosh.agent.briefs import kind_of
from kosh.agent.language import understand

HELD = ["Sample broad equity fund", "Sample gold fund"]


@pytest.mark.parametrize(
    "question,kind",
    [
        (
            "If the shaky half of my holdings had a bad month, say a tenth gone, what then?",
            "calculate",
        ),
        ("suppose i put in 3000 more every month", "calculate"),
        ("If I’m 25, is gold a good idea for me?", "open"),
        ("Is it smarter to put in more each month or wait longer for my goal?", "open"),
        ("What if markets got rough for someone like me?", "open"),
        ("What are your thoughts on investing in silver?", "general"),
        ("so why do people buy bonds", "general"),
        ("How risky is a small company fund?", "general"),
        ("honestly, is property safer than shares?", "general"),
        ("Tell me about index funds", "general"),
        ("bring up the strategy thing", "open"),
        ("what does this page do", "open"),
        ("why is that", "open"),
        ("Explain", "open"),
        ("Explain after approving detailed mode.", "open"),
        ("Explain the portfolio after clearing selection.", "open"),
        ("What is a balanced portfolio?", "general"),
        ("How would you describe where my money sits to my grandmother?", "open"),
        ("Everyone at work is piling into one hot stock. Talk me through it.", "open"),
    ],
)
def test_each_question_gets_the_brief_it_needs(question, kind):
    assert kind_of(question, understand(question), HELD) == kind
