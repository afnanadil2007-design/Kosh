"""Bounded conversation planning and grounded, deterministic reading of typed facts."""

import re

from kosh.common import DomainError
from kosh.research_contracts import AskInput, ResearchAnswer, ToolDatum, ToolName, ToolResult


def plan_reads(question: str, *, followup: bool) -> list[ToolName]:
    text = question.lower()
    names: list[ToolName] = []
    for pattern, name in [
        (r"allocation|holding|gold|bond|equity|money|portfolio|that|this", "portfolio"),
        (r"goal|relate|contribut|month|horizon|target", "goals"),
        (r"chang|review|deposit|withdraw|activity", "changes"),
        (r"missing|information|disput|reconcil|gap", "reconciliation"),
        (r"experiment|backtest|sma|lab", "experiment"),
        (r"journal|decision", "journal"),
    ]:
        if re.search(pattern, text):
            names.append(name)  # type: ignore[arg-type]
    if not names and followup:
        names = ["portfolio", "goals"]
    if "reconciliation" in names and "portfolio" not in names:
        names.insert(0, "portfolio")
    return names[:4]


def grounded_summary(request: AskInput, results: list[ToolResult]) -> str:
    """Templates use exact typed values. They make no causal or return recommendation."""
    paragraphs: list[str] = []
    context = request.context
    for result in results:
        numbers = {item.ref: item for item in result.data}

        def show(ref: str, values: dict[str, ToolDatum] = numbers, name: str = result.tool) -> str:
            item = values.get(f"{name}:{ref}")
            if not item or item.figure.value is None:
                return "not known from these records"
            f = item.figure
            return f"{f.value} {f.unit} ({f.status}, dated {f.as_of})"

        if result.tool == "portfolio":
            if context and context.instrument:
                key = context.instrument
                paragraphs.append(
                    f"The selected holding is recorded at {show(f'{key}:amount')}. "
                    f"It represents {show(f'{key}:share')} of the recorded total including cash. "
                    "Its share describes where recorded money sits, not its future return. "
                    "An older price makes this a dated estimate, not a current quote."
                )
            else:
                paragraphs.append(
                    f"Your recorded portfolio is {show('equity')}, "
                    f"of which cash is {show('cash')}. "
                    "Allocation splits that total between cash and your holdings."
                )
                holdings = [d for d in result.data if d.ref.endswith(":share")]
                paragraphs.append(
                    " ".join(
                        f"{d.label}: {d.figure.value or 'unavailable'} {d.figure.unit} "
                        f"({d.figure.status}, {d.figure.as_of})."
                        for d in holdings
                    )
                )
        elif result.tool == "goals":
            selected = [
                d
                for d in result.data
                if not context or not context.goal_id or context.goal_id in d.ref
            ]
            if selected:
                paragraphs.append(
                    "Your chosen goal is a plan you approved. "
                    + " ".join(
                        f"{d.label}: {d.figure.value or 'unavailable'} {d.figure.unit} "
                        f"({d.figure.status}, {d.figure.as_of})."
                        for d in selected[:4]
                    )
                )
                if re.search(r"more|month|contribut", request.question, re.I):
                    paragraphs.append(
                        "Adding more each month increases planned contributions. Open the "
                        "contribution journey to enter an amount and see the deterministic "
                        "difference. Its growth assumption is hypothetical; previews never "
                        "change your approved goal."
                    )
            else:
                paragraphs.append(
                    "No approved goal is available in this context. Set or select a goal first."
                )
        elif result.tool == "changes" and result.method_version == "kosh-activity-period-1":
            paragraphs.append(result.explanation)
        elif result.tool == "changes":
            paragraphs.append(
                f"There are {show('new_facts')} since your deliberate review checkpoint. "
                f"Net newly recorded external money is {show('external_net')}. "
                "Deposits and withdrawals change cash; they are not investment performance. "
                "Without a checkpoint there is no reviewed baseline to compare."
            )
        elif result.tool == "experiment":
            paragraphs.append(
                "This experiment can show how a frozen rule behaved on its specified historical "
                "sample after modeled costs, with later data separated from development. It "
                "cannot establish a future return, a suitable investment for you, or live "
                "execution quality. Repeatedly inspecting the later interval weakens its "
                "held-out role. "
                + ("No completed run is recorded." if not result.data else result.explanation)
            )
        else:
            paragraphs.append(result.explanation)
            missing = [
                d
                for d in result.data
                if d.figure.value is None or d.figure.status in {"missing", "disputed"}
            ]
            paragraphs.extend(f"{d.label}: {d.figure.reason}" for d in missing[:4])
    if re.search(r"missing|information", request.question, re.I):
        paragraphs.append(
            "A complete valuation needs known cash and a dated price for each holding. "
            "Continuous performance needs dated prices and complete cash-flow coverage. "
            "Recurring contributions and your personal constraints "
            "cannot be inferred from holdings."
        )
    return "\n\n".join(p for p in paragraphs if p)


def render_numbers(text: str, answer: ResearchAnswer) -> str:
    """Only validated reference tokens can insert numerical prose into model output."""
    if not answer.explanation:
        return text
    refs = {r.ref: r for r in answer.explanation.numerical_references}

    def replacement(match: re.Match[str]) -> str:
        ref = refs.get(match.group(1))
        if ref is None:
            raise DomainError("A numerical prose token has no checked tool reference.")
        period = f", period {ref.period_start} to {ref.period_end}" if ref.period_start else ""
        return f"{ref.value} {ref.unit} (as of {ref.as_of}{period})"

    return re.sub(r"\{\{([^{}]+)\}\}", replacement, text)
