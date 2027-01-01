"""Local guide. Destinations are Kosh workspaces, never provider-generated URLs."""

import re
from typing import Literal

from kosh.api_types import Contract

Destination = Literal["overview", "scenario", "lab", "sources", "paper", "journal", "profile"]
Topic = Literal["import", "record_sip", "strategy", "explore", "product", "education", "workspace"]


class Guide(Contract):
    version: Literal["2026-12-16"] = "2026-12-16"
    topic: Topic
    destination: Destination | None = None


STRATEGY_HELP = (
    "Testing a rule shows how it would have behaved on past prices. In Strategy Studio, "
    "compare it with a buy-and-hold baseline, which keeps the original investments. "
    "Check trading costs and drawdown (the fall from a previous peak). "
    "A simulation cannot predict future returns. Kosh never places real trades."
)
# A short explanation must retain the limitation of the longer one.
WORKFLOWS: dict[Topic, tuple[Destination, str, str]] = {
    "import": (
        "sources",
        "Open Sources. Under Add records you can type your balances in, or choose Import a CSV, "
        "download the template and copy the dated records from your statement into it. "
        "Check the preview before you save it to your book. A broker PDF can be a searchable "
        "reference if it contains text, but it cannot add balances.",
        "Type your balances in under Add records in Sources, or copy them into the CSV template "
        "there. Check the preview before you save it. A PDF alone cannot add holdings.",
    ),
    "record_sip": (
        "sources",
        "In Sources, choose Import a CSV and use its template. A systematic investment plan (SIP) "
        "is a schedule. Use a sip row for its scheduled amount, a deposit for cash "
        "you transferred and a buy for units purchased with their gross cost. "
        "Include only events your statement confirms. Check the preview before you save it. "
        "Kosh cannot start bank transfers.",
        "A SIP is a schedule. Record it in a sip row. Record cash added as a deposit "
        "and units bought as a buy. "
        "Only enter events that happened, then review them in Sources.",
    ),
    "strategy": (
        "lab",
        STRATEGY_HELP,
        "Try a rule on old prices. Compare it with simply holding the investments. "
        "You can see losses and costs without trading. Future results can differ.",
    ),
    "explore": (
        "scenario",
        "Explore tests an idea without changing your saved plan. Try a different monthly "
        "amount, end date or growth rate and compare both shortfalls. "
        "If you have no goal yet, compare allocations "
        "or set a target and date in Overview.",
        "Try a monthly amount in Explore. Check how much you would still need. "
        "Your saved plan stays the same.",
    ),
}


def workflow(prompt: str) -> Topic | None:
    """Recognise a task and its object independently of any attached subject."""
    if (
        re.search(r"\b(?:sips?|systematic investment plans?)\b", prompt)
        and re.search(
            r"\b(?:log|record|track|enter|import|register|add|save|set up|upload)\b", prompt
        )
        and not re.search(r"\b(?:what if|what happens|suppose|how much|did i)\b", prompt)
    ):
        return "record_sip"
    if (
        re.search(
            r"\b(?:statements?|brokerage reports?|csv|holdings|"
            r"portfolio|investments?|files?|sources)\b",
            prompt,
        )
        and re.search(
            r"\b(?:import|upload|bring in|load|enter|attach|add|open sources|go to sources)\b",
            prompt,
        )
        and not re.search(r"\b(?:what if|what happens|did i|more|per month|monthly)\b", prompt)
    ):
        return "import"
    if re.search(
        r"\b(?:import screen|import page|import my data|import records|"
        r"where (?:to|can i|do i) (?:import|upload))\b",
        prompt,
    ):
        return "import"
    if re.search(r"\b(?:strateg(?:y|ies)|backtests?|backtesting)\b", prompt) and re.search(
        r"\b(?:why (?:would|should|run|test|use)|benefits?|point of|how (?:does|do|would|can)"
        r" (?:a |the |testing |running )?(?:backtests?|strateg(?:y|ies))|how (?:do|can|could) i "
        r"(?:run|test|backtest)|what (?:is strategy studio for|does strategy studio do)|"
        r"(?:dont|do not|never) (?:run|execute|test)|open strategy studio)\b",
        prompt,
    ):
        return "strategy"
    if re.fullmatch(
        r"(?:what can (?:i|you) do in|how (?:can|do) i use|open|take me to|help me (?:use|with)) "
        r"explore(?: here)?",
        prompt,
    ):
        return "explore"
    return None
