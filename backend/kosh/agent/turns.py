"""Store a local reply, and give evidence answers the same dialogue state."""

from dataclasses import replace
from typing import get_args

from kosh.agent.contracts import (
    AgentTurn,
    Depth,
    Focus,
    Routing,
    Suggestion,
    WorkspaceContext,
)
from kosh.agent.registry import ELEMENTS, PAGES
from kosh.agent.reply import Reply, chip
from kosh.agent.toolbox import Toolbox
from kosh.agent.wording import block
from kosh.assistant_runtime import (
    AnswerBlock,
    AssistantAnswer,
    AssistantContext,
    AssistantRequest,
    unmatched,
)
from kosh.assistant_views import GoalView
from kosh.common import now

DEPTHS: dict[str, Depth] = {"beginner": "guided", "familiar": "standard", "detailed": "detailed"}
LABELS: dict[Routing, str] = {
    "local_action": "Done on this device",
    "local_calculation": "Calculated on this device",
    "local_lookup": "From your records",
    "local_guide": "Kosh guide",
    "hosted": "Hosted AI",
    "ai_off": "Hosted AI isn’t connected",
    "ai_needs_consent": "Hosted AI not turned on for this chat",
    "ai_quota": "Hosted AI allowance used",
    "ai_waiting": "Hosted AI is waiting for the next minute",
    "ai_unavailable": "Hosted AI unavailable",
    "ai_unconfirmed": "AI answer not shown",
}
NEEDS_AI = {
    "ai_off": "Open questions like this need hosted AI, which isn’t connected.",
    "ai_needs_consent": "Hosted AI could try this, but it isn’t turned on for this chat.",
    "ai_quota": "Hosted AI could try this, but its allowance is used up for now.",
    "ai_waiting": "Hosted AI could try this, but it can’t take another question just yet.",
    "ai_unavailable": "Hosted AI could try this, but it isn’t available right now.",
    "ai_unconfirmed": "The AI’s answer had something Kosh couldn’t confirm, so it isn’t shown.",
}
SCREENS = set(get_args(get_args(AssistantContext.model_fields["screen"].annotation)[0]))


def screen_only(workspace: WorkspaceContext) -> AssistantContext:
    return AssistantContext.model_validate(
        {"screen": workspace.route if workspace.route in SCREENS else None}
    )


def _subject_kept(focus: Focus | None, earlier: AgentTurn | None) -> Focus | None:
    """Opening a page doesn't end the subject, so “what if it fell 10%?” still has one."""
    before = earlier.focus if earlier else None
    if focus is None or before is None or focus.kind not in {"route", "journal"}:
        return focus
    one = len(before.instruments) == 1 or before.kind in {"holding", "ranking"}
    if focus.instruments or not before.instruments or not one:
        return focus
    return focus.model_copy(update={"instruments": before.instruments[:1]})


def local_answer(
    request: AssistantRequest,
    parent: AssistantAnswer | None,
    toolbox: Toolbox,
    reply: Reply,
    *,
    depth: Depth,
    elapsed_ms: int,
) -> AssistantAnswer:
    earlier = parent.agent if parent else None
    kept = None if reply.scenario_cleared or earlier is None else earlier.scenario
    tried = earlier.tried if earlier else []
    if reply.scenario and reply.scenario not in tried[:1]:
        tried = [reply.scenario, *(one for one in tried if one != reply.scenario)][:6]
    return AssistantAnswer(
        id=request.request_id,
        book_id=request.book_id,
        conversation_id=(parent.conversation_id if parent else request.conversation_id)
        or request.request_id,
        parent_answer_id=request.parent_answer_id,
        question=request.question,
        as_of=request.as_of,
        created_at=now(),
        context=screen_only(toolbox.workspace),
        mode="clarification" if reply.clarifying else "deterministic",
        label=LABELS[reply.routing],
        blocks=reply.blocks,
        tools=toolbox.reads,
        citations=[],
        warnings=[],
        elapsed_ms=elapsed_ms,
        goal_proposal=reply.goal_proposal,
        agent=AgentTurn(
            frame=reply.frame,
            routing=reply.routing,
            route=toolbox.workspace.route,
            depth=depth,
            calls=toolbox.calls[:8],
            focus=_subject_kept(reply.focus, earlier),
            scenario=reply.scenario or kept,
            scenario_cleared=reply.scenario_cleared,
            tried=tried,
            ways=reply.ways or (earlier.ways if earlier and reply.focus == earlier.focus else []),
            cards=toolbox.cards[:4],
            intents=toolbox.intents[:4],
            suggestions=_different(reply.suggestions)[:4],
            explained=[
                *(earlier.explained if earlier else []),
                *([reply.idea] if reply.idea else []),
            ],
        ),
    )


def _different(offers: list[Suggestion]) -> list[Suggestion]:
    """“Give me an example” beside “Show me an example” is one offer made twice."""
    return list({offer.label.replace("Show me", "Give me"): offer for offer in offers}.values())


def _next_steps(workspace: WorkspaceContext) -> list[Suggestion]:
    asks = [ELEMENTS[item].ask for item in PAGES[workspace.route].elements]
    return [chip("What can I do here?"), *[chip(ask) for ask in asks if ask]][:3]


def unanswered(
    offers: tuple[str, ...],
    workspace: WorkspaceContext,
    earlier: AgentTurn | None,
    ai: Routing,
    nearest: Reply | None,
) -> Reply:
    """Say what the question would need, then the closest recorded facts or what still works."""
    repeated = earlier is not None and earlier.routing == ai
    blocks, suggestions = _no_match(workspace, ai, repeated)
    if nearest:
        if nearest.read_as:  # answered after all, only from another wording
            return nearest
        told = "This is what I can tell you without it."
        nearest.blocks = [blocks[0], block("education", told), *nearest.blocks]
        return replace(nearest, frame="nearest", routing=ai)
    if offers:
        blocks[1] = block("education", "Did you mean one of these? I can answer them without it.")
        status = [] if repeated else suggestions[-1:]
        known = {offer.label for offer in (chip(offer) for offer in offers)}
        suggestions = [
            *(chip(offer) for offer in dict.fromkeys(offers)),
            *(offer for offer in status if offer.label not in known),
        ]
    return Reply(
        "unmatched",
        blocks,
        routing=ai,
        focus=earlier.focus if earlier else None,
        clarifying=True,
        suggestions=suggestions,
    )


def _no_match(
    workspace: WorkspaceContext, reason: Routing, repeated: bool
) -> tuple[list[AnswerBlock], list[Suggestion]]:
    explained = (
        "I can’t answer that one from your records either." if repeated else NEEDS_AI[reason]
    )
    steps = _next_steps(workspace)
    if not repeated:
        steps = [*steps[:2], chip("Show me the AI status", "Where is the AI status?")]
    return (
        [
            block("unknown", explained),
            block("education", "Here is what I can do without it."),
        ],
        steps,
    )


def evidence_turn(
    answer: AssistantAnswer,
    workspace: WorkspaceContext,
    earlier: AgentTurn | None,
    *,
    ai: Routing,
    depth: Depth,
) -> AssistantAnswer:
    """Describe an answer from the evidence handlers so the next turn can refer to it."""
    routing: Routing = (
        "hosted" if answer.mode == "model" else "local_lookup" if answer.tools else "local_guide"
    )
    focus: Focus | None = None
    if isinstance(answer.view, GoalView) or answer.context.goal_id:
        focus = Focus(kind="goal", route="overview", element="overview.goal")
    elif answer.context.instrument:
        focus = Focus(kind="holding", instruments=[answer.context.instrument])
    suggestions: list[Suggestion] = []
    updates: dict[str, object] = {}
    frame = "evidence"
    if unmatched(answer):
        frame, routing = "unmatched", ai
        repeated = earlier is not None and earlier.routing == ai
        blocks, suggestions = _no_match(workspace, ai, repeated)
        updates = {"blocks": blocks, "mode": "clarification", "label": LABELS[ai]}
        focus = earlier.focus if earlier else None
    turn = AgentTurn(
        frame=frame,
        routing=routing,
        route=workspace.route,
        depth=depth,
        focus=focus,
        scenario=earlier.scenario if earlier else None,
        tried=earlier.tried if earlier else [],
        suggestions=suggestions,
        explained=earlier.explained if earlier else [],
    )
    return answer.model_copy(update={**updates, "agent": turn})
