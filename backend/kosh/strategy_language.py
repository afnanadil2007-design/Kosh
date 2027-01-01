"""Deliberately small, deterministic language recognizer; it never freezes or runs."""

import re

from kosh import contracts as c
from kosh.common import DomainError, day


def interpret_strategy(text: str) -> c.StrategyDraft:
    lower = text.lower()
    unsupported = []
    grammar = (
        "(?:try |test |draft )?(?:a )?(?:daily )?sma\\s*\\d{1,3}\\s*/\\s*\\d{1,3} "
        "crossover(?: from \\d{4}-\\d{2}-\\d{2} split \\d{4}-\\d{2}-\\d{2} to "
        "\\d{4}-\\d{2}-\\d{2})?\\.?"
    )
    if not re.fullmatch(grammar, lower.strip()):
        unsupported.append(
            "Some words fall outside the closed grammar. Use ‘daily SMA 10/30 "
            "crossover’ optionally followed by ‘from YYYY-MM-DD split YYYY-MM-DD "
            "to YYYY-MM-DD’. Enter costs and other settings in the form; no "
            "clause is silently discarded."
        )
    for pattern, reason in [
        (
            r"\b(rsi|ema|macd|options?|short|leverage|intraday|hourly|minute|crypto|bitcoin)\b",
            "Only the daily, long-only sample SMA crossover is supported.",
        ),
        (
            r"\b(execute|place|broker|guarantee|profit|live|zerodha|groww)\b",
            "No execution, real brokerage, live-data or profitability instruction is accepted.",
        ),
    ]:
        if re.search(pattern, lower):
            unsupported.append(reason)
    pair = re.search(r"sma\s*(\d{1,3})\s*(?:/|and|,|with|over)\s*(\d{1,3})", lower)
    if not pair:
        unsupported.append(
            "Use the explicit pattern ‘daily SMA 10/30 crossover’ so no rule is guessed."
        )
    dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text)
    try:
        for date in dates:
            day(date)
        if len(dates) == 3 and not dates[0] < dates[1] < dates[2]:
            unsupported.append("Dates must satisfy start < held-out start < end.")
    except DomainError:
        unsupported.append("Use valid ISO calendar dates.")
    if dates and len(dates) != 3:
        unsupported.append(
            "Supply all three ISO dates (start, held-out start, end), or use the "
            "declared sample defaults."
        )
    if pair and not 2 <= int(pair[1]) < int(pair[2]) <= 100:
        unsupported.append("SMA periods must satisfy 2 ≤ fast < slow ≤ 100.")
    if unsupported:
        return c.StrategyDraft(
            specification=None, understood=[], assumptions=[], unsupported=unsupported
        )
    assert pair is not None
    start, split, end = dates if dates else ["2025-10-01", "2026-04-01", "2026-10-23"]
    spec = c.ExperimentInput(
        fast=int(pair[1]), slow=int(pair[2]), start=start, split=split, end=end
    )
    return c.StrategyDraft(
        specification=spec,
        understood=[
            (
                f"Daily SMA {pair[1]}/{pair[2]} crossover; enter long on upward crossing "
                "and exit on downward crossing."
            ),
            "Signals use the close; simulated fills can occur only at the next session open.",
        ],
        assumptions=[
            "Only KOSH-EQUITY synthetic data; no real instrument inferred.",
            f"Start {start}; held-out {split}; end {end}.",
            (
                "Unspecified settings remain explicit sample defaults: INR100000, "
                "10bps commission, 5bps slippage, whole units, full allocation."
            ),
            (
                "Review every field. Confirmation copies this draft to the form; "
                "freezing and running are separate actions."
            ),
        ],
        unsupported=[],
    )
