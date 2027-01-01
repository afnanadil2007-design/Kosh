"""Book-bound production reads and conversation lifecycle; no approval capability."""

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Path, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, ValidationError

from kosh import connections
from kosh.agent.contracts import Card, Focus, Intent, Routing
from kosh.agent.documents import Found, explained, find, quoted, source_of
from kosh.agent.hosted import KEPT_HERE, LIMITS, Exchange
from kosh.agent.planner import Planner
from kosh.agent.reply import Reply
from kosh.agent.toolbox import Toolbox
from kosh.agent.turns import DEPTHS, evidence_turn, local_answer, unanswered
from kosh.agent.wording import block
from kosh.api_types import Contract
from kosh.assistant_jobs import AssistantJobs
from kosh.assistant_runtime import (
    GUIDE_INTENTS,
    IQ_FINANCIAL_INTENTS,
    IQ_MODEL_STEPS,
    IQ_RUNTIME_VERSION,
    JOURNEY_INTENTS,
    MODEL_DISPATCH,
    SUBJECT_READS,
    VERSION,
    AssistantAnswer,
    AssistantContext,
    AssistantRequest,
    AssistantRuntime,
    Budget,
    Category,
    IQTransport,
    ReadTool,
    SourceSpan,
    ToolContext,
    ToolFigure,
    ToolRead,
    asks_about_finances,
    changes_subject,
    contribution_increase,
    explanation_request,
    explicitly_cleared_context,
    gold_etf_research,
    iq_turn_scope,
    library_retriever,
    local_intent,
    model_identity_question,
    needs_model,
    plain_replay,
    refers_to_selection,
    seed_education,
    span_of,
)
from kosh.assistant_views import GoalView, StrategyView, digest, presentation, receipts, valid_view
from kosh.common import DomainError, book_date, decimal, money, now
from kosh.companion_contracts import Plan, Profile, ScenarioRequest
from kosh.companion_service import CompanionService
from kosh.experiments import practice_inputs, run_experiment
from kosh.iq_quota import IQ_INTERACTIVE_SECONDS, IQQuota
from kosh.library import Library
from kosh.memory_erasure import record_erasure
from kosh.model_gateway import (
    ACTIVE_RESERVATION,
    GroqFreePlanner,
    ModelAllowance,
    ModelAvailability,
    ModelSettings,
    ModelStatus,
    groq_configuration_status,
)
from kosh.ollama_explanation import explanation_reads
from kosh.ollama_gateway import CONTEXT_TOKENS, OllamaPlanner
from kosh.paper_report import order_check, practice_accounts
from kosh.paper_service import PaperService
from kosh.portfolio_actions import action_snapshot
from kosh.portfolio_research import PortfolioResearch
from kosh.provider_config import GROQ_CHALLENGER, GROQ_PROVIDER, offline
from kosh.standing import Quota, StandingQuota
from kosh.storage import decode, encode


def stored_answer(payload: str) -> AssistantAnswer:
    data = decode(payload)
    try:
        answer = AssistantAnswer.model_validate(data)
        if not valid_view(answer):
            answer.view = None
    except (ValidationError, DomainError):
        # Legacy text and checked figures stay usable if the optional renderer changes.
        answer = AssistantAnswer.model_validate(
            {**data, "view": None, "receipts": [], "guide": None}
        )
    if answer.mode == "unavailable":
        original = "Model numerical prose must use validated reference tokens."
        explanation = "Kosh could not verify the model’s answer. Try a narrower question."
        answer.warnings = [
            explanation if warning == original else warning for warning in answer.warnings
        ]
        for block in answer.blocks:
            if block.category == "limitation" and block.text == original:
                block.text = explanation
    return answer


def plain_holdings(current: dict[str, Any], ctx: ToolContext, read: ToolRead) -> str | None:
    """Restate a checked portfolio read in everyday words. Its figures stay the same."""
    portfolio = current["portfolio"]
    complete = portfolio["equity"]["value"] is not None
    if ctx.local_intent == "portfolio_exposure":
        name = next(
            (f.label for f in read.figures if f.ref in read.details.get("visible_refs", [])), None
        )
        return name and (
            f"{name} is the biggest part of what you own. If its price moves, your total moves "
            "more than it would for the same change in a smaller holding."
        )
    if ctx.local_intent == "portfolio_allocation":
        return "This shows where your recorded money sits. A bigger share counts for more." + (
            "" if complete else " Some values are missing, so the picture is incomplete."
        )
    if ctx.local_intent == "portfolio_priority":
        return "Look for missing or old prices first. Then ask if one investment is too big."
    if ctx.local_intent in {"portfolio_performance", "portfolio_profit"}:
        return (
            "This shows how your investments did, leaving out money you added or took out."
            if any(f.ref == "portfolio:return" for f in read.figures)
            else "Kosh can’t tell yet if you made or lost money. It knows what you have now, "
            "but not what it was worth before or everything you paid in and took out."
        )
    if ctx.local_intent == "portfolio_cash" or ctx.selection.instrument == "Cash":
        return "This is the cash you recorded. It isn’t set aside for a goal."
    if ctx.selection.instrument:
        return (
            f"This is what {read.figures[0].label} is worth at the last price Kosh has. "
            "It isn’t a profit or a loss."
        )
    if ctx.local_intent in {"portfolio_value", "portfolio_number", "holdings_simple"}:
        return (
            "This is what everything you recorded adds up to, including known cash. "
            "It isn’t a profit or a loss."
            if complete
            else "This is the part Kosh can add up. Some prices or cash are missing, so the full "
            "total is unknown."
        )
    return None


def require_owned(selection: AssistantContext, current: dict[str, Any]) -> None:
    """Refuse a selected holding or record that is not part of this book."""
    if (
        selection.instrument
        and selection.instrument != "Cash"
        and not any(
            h["instrument"] == selection.instrument for h in current["portfolio"]["holdings"]
        )
    ):
        raise DomainError("Selected holding is not part of this portfolio.")
    for key, records in [
        ("goal_id", current["goals"]),
        ("scenario_id", current["scenarios"]),
        ("experiment_id", current["runs"]),
    ]:
        value = getattr(selection, key)
        if value and not any(r["id"] == value for r in records):
            raise DomainError("The selected context is not part of this book.")


class EmptyRead(Contract):
    pass


class ContributionRead(Contract):
    monthly_delta: str = Field(pattern=r"^-?\d{1,7}(?:\.\d{1,2})?$")
    baseline: Literal["confirmed", "captured"]


class CancelQuestion(Contract):
    book_id: str = Field(min_length=1, max_length=100)


class RenameConversation(CancelQuestion):
    title: str = Field(min_length=1, max_length=100)


class AskEvent(Contract):
    """An ordered lifecycle marker. Only terminal events carry answer content."""

    version: Literal[1]
    request_id: str
    book_id: str
    thread_id: str
    revision: int = Field(ge=0)
    seq: int = Field(ge=1, le=64)
    at: str
    type: Literal[
        "accepted",
        "activity",
        "tool_started",
        "tool_completed",
        "tool_failed",
        "validated",
        "message_ready",
        "card",
        "intent",
        "completed",
        "failed",
        "cancelled",
    ]
    stage: Literal["context", "reading", "model", "validation"] | None = None
    label: str | None = None
    tool_id: str | None = None
    tool: str | None = None
    result_digest: str | None = None
    part_ids: list[str] | None = Field(default=None, max_length=256)
    card: Card | None = None
    intent: Intent | None = None
    result: AssistantAnswer | None = None
    error: str | None = None


def shared_before(parent: AssistantAnswer | None, planner: Planner) -> tuple[str, str] | None:
    """The previous turn, for a model. A question that never left this computer still doesn't."""
    if parent is None or parent.agent is None or not parent.blocks:
        return None
    private = parent.agent.frame in KEPT_HERE
    # “Part of the AI’s reply is left out” tells the model nothing about the subject.
    said = [b for b in parent.blocks if b.category != "limitation"] or parent.blocks
    text = "" if private else " ".join(item.text for item in said)[:260]
    if parent.actual_model:
        return parent.question[:160], text
    # A short follow-up needs what it follows. That is Kosh's own answer about this sample book.
    leans = len(planner.u.words) <= 6 or planner.u.any("that")
    return ("", text) if leans and not private and not parent.citations else None


@dataclass
class Snapshot:
    """The book as one question saw it. Saving an answer compares it with the book as it is."""

    state: dict[str, Any]


HOSTED_LIMITS = LIMITS["low"]
HOSTED_TOKENS = 46_000
ANSWERING = 15  # seconds kept for the provider, out of the time one question may take
# What a question carries from the shell of the request to the handlers that answer it.
SHARED = (
    "_request_digest",
    "_workspace",
    "_previous_turn",
    "_ai",
    "_depth",
    "_job_digest",
    "_assistant_model_warning",
)
STREAM_TYPE = "application/x-ndjson"
# Questions a model never sees: searching the person's documents, their Journal, or an order.
STAYS_HERE = {
    "source_search",
    "journal_privacy",
    "private_recall",
    "order_unavailable",
    "observed_edit_unavailable",
}
logger = logging.getLogger("uvicorn.error")
ACTIVITY = {
    "context_loaded": ("context", "Checking the context for your question…"),
    "retrieving": ("reading", "Looking for relevant sources…"),
    "reading": ("reading", "Reading recorded data…"),
    "reading:get_holdings": ("reading", "Reading your holdings…"),
    "reading:inspect_coverage": ("reading", "Checking portfolio coverage…"),
    "reading:get_goal": ("reading", "Checking your goal…"),
    "reading:get_scenario": ("reading", "Checking your scenario…"),
    "reading:compare_contribution": ("reading", "Comparing monthly contributions…"),
    "reading:run_strategy_comparison": ("reading", "Simulating the sample rules…"),
    "reading:get_experiment": ("reading", "Reading the strategy results…"),
    "generating": ("model", "Thinking through your question…"),
    "pacing": ("context", "Waiting for the Free-tier request window…"),
    "validating": ("validation", "Checking the answer against its sources…"),
}


# Where everyday use stands, in the words the rest of the assistant already understands.
STANDING_STATUS: dict[str, ModelStatus] = {
    "http-401": "invalid_key",
    "http-403": "model_not_allowed",
    "http-429": "quota_exhausted",
    "limit": "quota_exhausted",
    "session": "quota_exhausted",
    "plan-changed": "generation_disabled",
    "records": "generation_disabled",
}


def assistant_routes(
    service: CompanionService, *, iq: tuple[Quota, str] | None = None
) -> APIRouter:
    router = APIRouter(prefix="/api/companion")
    library = Library(service.store)
    research = PortfolioResearch(service)
    snapshots: ContextVar[dict[str, Any] | None] = ContextVar(
        "assistant_read_snapshot", default=None
    )
    runtimes: dict[str, AssistantRuntime] = {}
    streams: set[asyncio.Task[None]] = set()
    exchanges: dict[str, asyncio.Task[Any]] = {}
    # Stop may arrive before the original POST crosses the loopback server.
    early_stops: deque[tuple[str, str, float]] = deque(maxlen=128)
    activity: ContextVar[Callable[[str], None] | None] = ContextVar(
        "assistant_stream_activity", default=None
    )
    jobs = AssistantJobs(service.store, lease_seconds=160 if iq else 65)
    iq_consent: ContextVar[bool] = ContextVar("iq_consent", default=False)
    # Everyday use under the owner's lasting permission. Otherwise ``iq`` is one approved session.
    standing = iq[0] if iq and isinstance(iq[0], StandingQuota) else None
    session = iq[0] if iq and isinstance(iq[0], IQQuota) else None
    interactive = bool(
        standing
        or (
            session and os.environ.get("KOSH_SYNTHETIC_WALKTHROUGH_RUN") == session.config["run_id"]
        )
    )

    def iq_authorize(body: bytes) -> str:
        request_id = ACTIVE_RESERVATION.get()
        with closing(service.store.connect()) as db:
            jobs.require_active(db, request_id)
        captured = snapshots.get()
        current = service.state(assistant=True)
        if (
            not iq
            or not iq_consent.get()
            or not request_id
            or not captured
            or (interactive and not session_scope(current))
            or (
                captured["setup"]["revision"] != current["setup"]["revision"]
                or captured["setup"]["book_id"] != current["setup"]["book_id"]
            )
        ):
            raise DomainError("The authorized synthetic question or book changed.")
        iq[0].authorize_book(iq[1], service.store.directory, current)
        wire = json.loads(body)
        if not GroqFreePlanner.iq_task(wire.get("input", wire.get("messages", []))):
            raise DomainError("IQ admits only the scoped financial context.")
        return f"{request_id}:{hashlib.sha256(body).hexdigest()}"

    if iq and session:
        session.authorize_book(iq[1], service.store.directory, service.state(assistant=True))
    configuration = groq_configuration_status()
    try:
        settings = ModelSettings.free() if standing else ModelSettings.environment()
        if iq and settings:
            if settings.endpoint:
                raise DomainError("IQ requires the designated hosted benchmark model.")
            settings = replace(settings, model=iq[0].model)
    except DomainError:
        settings = None
        configuration = "model_not_allowed"
    allowance = (
        ModelAllowance(service.store, settings, turn_calls=IQ_MODEL_STEPS if iq else 4, jobs=jobs)
        if settings
        else None
    )
    provider: GroqFreePlanner | OllamaPlanner | None = None
    backup_quota = session.evaluation_backup() if session and interactive else None
    if settings and allowance:
        if settings.endpoint:
            provider = OllamaPlanner(settings, allowance)
        elif iq is not None:
            backup = (
                GroqFreePlanner(
                    replace(settings, model=backup_quota.model),
                    allowance,
                    IQTransport(
                        backup_quota,
                        iq[1],
                        iq_authorize,
                        before_send=allowance.attempted,
                        interactive=True,
                    ),
                )
                if backup_quota
                else None
            )
            provider = GroqFreePlanner(
                settings,
                allowance,
                IQTransport(
                    *iq, iq_authorize, before_send=allowance.attempted, interactive=interactive
                ),
                backup=backup,
            )
        else:
            provider = GroqFreePlanner(settings, allowance)

    def seconds_to_wait() -> float:
        """How long until the approved minute limit has room for one whole question."""
        if not iq:
            return 0
        return max(0.0, iq[0].wait_for(HOSTED_LIMITS.asking, HOSTED_LIMITS.writing))

    async def status() -> ModelStatus:
        if offline():
            return "provider_off"
        if isinstance(provider, GroqFreePlanner) and provider.transport is None:
            return "generation_disabled"
        if isinstance(provider, OllamaPlanner):
            return "ready" if await provider.ready() else "provider_error"
        if isinstance(provider, GroqFreePlanner) and allowance:
            if standing:
                now_at = standing.look()
                if not now_at.permitted:
                    return "generation_disabled"
                if now_at.reason:
                    return STANDING_STATUS.get(now_at.reason, "provider_error")
                provider.reopen()  # the ledger says whether an earlier error still counts
            if not provider.available:
                return groq_configuration_status()
            if iq and session:
                try:
                    calls, tokens = session.remaining(iq[1])
                except DomainError:
                    return "generation_disabled"
                stop = session.stopped()
                if stop == "http-401":
                    return "invalid_key"
                if stop == "http-403":
                    return "model_not_allowed"
                if stop and stop != "http-429":
                    return "provider_error"
                if not calls or not tokens or not session.has_observed_headroom():
                    return "quota_exhausted"
            budget = allowance.status()
            if provider.status == "ready" and (
                budget["remaining_calls"] < budget["turn_calls"]
                or budget["remaining_tokens"] < budget["turn_tokens"]
            ):
                return "quota_exhausted"
            return provider.status
        return configuration

    def session_scope(current: dict[str, Any]) -> bool:
        if (
            not iq
            or not isinstance(provider, GroqFreePlanner)
            or provider.model != iq[0].model
            or not interactive
            or (
                session
                and os.environ.get("KOSH_SYNTHETIC_WALKTHROUGH_RUN") != session.config["run_id"]
            )
        ):
            return False
        try:
            iq[0].authorize_book(iq[1], service.store.directory, current)
        except DomainError:
            return False
        return True

    def unavailable_reason(value: ModelStatus) -> str | None:
        if offline():
            return "Offline mode is on. Use the local guide, search and calculations."
        if standing and value != "ready":
            return connections.ai(value, standing=standing.look()).detail
        if not iq and value == "generation_disabled":
            return "No verified AI session is active. Local calculations are available."
        if session and session.deadline <= time.time():
            return (
                "This authorized AI session has ended. Local search and calculations are available."
            )
        if session and session.stopped() == "http-429":
            return (
                "This session stopped at a provider rate limit. Kosh will not retry automatically."
            )
        return {
            "not_configured": "No connected AI model is set up.",
            "missing_key": "The connected AI profile is missing its credential.",
            "invalid_key": "The provider rejected the connected AI credential.",
            "provider_off": "Connected AI is turned off in the local configuration.",
            "generation_disabled": "The preview authorization changed or could not be verified.",
            "model_not_allowed": "This account cannot use the configured model.",
            "quota_exhausted": "Available AI allowance is too low for a complete question.",
            "provider_timeout": "The provider took too long to respond.",
            "provider_error": "The provider could not complete the request. Kosh will not retry.",
        }.get(value)

    @router.get("/model-status", response_model=ModelAvailability)
    async def model_status() -> dict[str, Any]:
        local = isinstance(provider, OllamaPlanner)
        current = await status()
        scoped = current == "ready" and session_scope(service.state(assistant=True))
        iq_note = ""
        if iq and current == "ready":
            calls, tokens = iq[0].remaining(iq[1])
            iq_note = (
                f" {'This hour' if standing else 'This session'} has room for up to {calls} calls "
                f"and {tokens:,} reserved tokens. This is Kosh's own limit."
            )
        elif session and (stop := session.stopped()):
            outcome = (
                f"HTTP {stop.removeprefix('http-')}"
                if stop.startswith("http-")
                else "an unverified provider outcome"
            )
            iq_note = f" Hosted AI stopped after {outcome}. Local reads remain available."
        return {
            "available": current == "ready",
            "status": current,
            "provider": "Private local Ollama"
            if local
            else GROQ_PROVIDER
            if provider
            else "No generative model configured",
            "model": settings.model if settings else None,
            "budget": allowance.status() if allowance else None,
            "iq_bounded_development": bool(iq),
            "synthetic_session_consent": scoped,
            "session_expires_at": session.deadline if session else None,
            "next_question_at": time.time() + wait
            if iq and current == "ready" and (wait := seconds_to_wait()) > 1
            else None,
            "backup_model": backup_quota.model
            if scoped and backup_quota and backup_quota.has_observed_headroom()
            else None,
            "preview_only": isinstance(provider, GroqFreePlanner) and provider.preview_only,
            "unavailable_reason": unavailable_reason(current),
            "connection": connections.ai(
                current,
                session=bool(session),
                scoped=scoped,
                ends=session.deadline if session else 0,
                on_device=local,
                standing=standing.look() if standing else None,
            ),
            "mode": connections.load().mode,
            "sharing": (
                "This model runs locally. No question is sent to a hosted model."
                if local
                else "Only fictional questions, approved sample facts and relevant context "
                "can go to Groq. Raw imports, Journal entries and local documents stay here."
                if provider
                else "Questions stay on this device. Local help uses the guide, saved records "
                "and calculators without a hosted model."
            ),
            "usage_policy": (
                "No paid fallback or automatic retries. Kosh reserves the full allowance "
                "until usage is known. Verify the free plan in the provider account." + iq_note
                if provider and not local
                else "To use hosted AI, turn it on in Settings. It answers only in the fictional "
                "sample book."
                if not local
                else ""
            ),
        }

    def state(ctx: ToolContext) -> dict[str, Any]:
        current = snapshots.get()
        if not current or current["setup"]["book_id"] != ctx.book_id:
            raise DomainError("No verified book snapshot is bound to this question.")
        return current

    def book_scope(payload: AssistantRequest) -> dict[str, Any]:
        # Public help needs identity and availability, never personal notes or plan values.
        with closing(service.store.connect()) as db:
            row = db.execute(
                "SELECT json_extract(payload,'$.book_id'), json_extract(payload,'$.revision'), "
                "json_extract(payload,'$.goal_id') IS NOT NULL, "
                "json_extract(payload,'$.profile.depth') FROM companion_setup WHERE id=1"
            ).fetchone()
        if not row or row[0] != payload.book_id:
            raise DomainError("The conversation belongs to another local book.")
        if payload.expected_revision is not None and row[1] != payload.expected_revision:
            raise DomainError("This book changed. Refresh before asking again.")
        return {
            "setup": {"book_id": row[0], "revision": row[1]},
            "active_goal": bool(row[2]),
            "_depth": DEPTHS.get(row[3], "standard"),
        }

    def local_guide(ctx: ToolContext) -> str | None:
        if ctx.selection.screen != "scenario":
            return None
        current = state(ctx)
        if not current["active_goal"]:
            allocation = (
                "Open Mix in Explore and enter shares that total 100%."
                " Complete INR prices and cash are required. Review them in Sources."
            )
            return (
                f"{allocation} Approve a goal in Overview to explore a date or compare goal paths."
            )
        if ctx.local_intent == "explore_date":
            return (
                "Open Goal path in Explore and pick another date. "
                "When a result is available, both paths use the date you chose."
            )
        if ctx.local_intent == "explore_comparison":
            return (
                "Change an assumption in Explore. When the hypothetical result appears, "
                "compare What if with Saved plan. Both paths use the same dated "
                "observations. Saving the exploration creates a proposal for review."
            )
        return (
            "Use Goal path to change your assumptions: the monthly amount, date or yearly return "
            "and compare the hypothetical result with your saved plan. You can also use "
            "Mix when every holding has a price and cash is recorded."
        )

    def wording(ctx: ToolContext, beginner: str, familiar: str, detailed: str) -> str:
        versions = state(ctx)["profiles"]
        depth = versions[0]["profile"]["depth"] if versions else Profile().depth
        return {"beginner": beginner, "familiar": familiar, "detailed": detailed}[depth]

    def load(identity: str) -> AssistantAnswer | None:
        with closing(service.store.connect()) as db:
            row = db.execute(
                "SELECT payload FROM companion_answers WHERE id=?", (identity,)
            ).fetchone()
        return stored_answer(row[0]) if row else None

    def history_eligible(answer: AssistantAnswer) -> bool:
        with closing(service.store.connect()) as db:
            return all(
                not re.fullmatch(r"[a-f0-9]{32}:p\d+", span.passage_id)
                or db.execute(
                    "SELECT 1 FROM source_passages WHERE id=?", (span.passage_id,)
                ).fetchone()
                for span in answer.citations
            )

    def save(answer: AssistantAnswer) -> AssistantAnswer:
        with service.store.transaction() as db:
            bound = snapshots.get()
            jobs.finish_reply(
                db,
                answer.id,
                answer.book_id,
                (bound or {}).get("_job_digest"),
                "cancelled"
                if answer.mode == "cancelled"
                else "completed"
                if answer.mode == "model" or answer.actual_model
                else "failed",
            )
            if any(
                re.fullmatch(r"[a-f0-9]{32}:p\d+", span.passage_id)
                and not db.execute(
                    "SELECT 1 FROM source_passages WHERE id=?", (span.passage_id,)
                ).fetchone()
                for span in answer.citations
            ):
                raise DomainError("A cited document was removed during this answer. Ask again.")
            if bound and (warning := bound.get("_assistant_model_warning")):
                answer = answer.model_copy(update={"warnings": [warning, *answer.warnings]})
            if answer.actual_model == GROQ_CHALLENGER and answer.model != GROQ_CHALLENGER:
                answer = answer.model_copy(
                    update={
                        "warnings": [
                            "Kosh used the evaluation-only backup because the primary's "
                            "verified project window could not fit this turn.",
                            *answer.warnings,
                        ]
                    }
                )
            if (
                bound
                and "_library_hash" in bound
                and bound["_library_hash"] != library.snapshot_hash()
            ):
                raise DomainError("The document library changed during this answer. Ask again.")
            if bound:
                revision = bound["setup"]["revision"]
                if not db.execute(
                    "SELECT 1 FROM companion_setup WHERE id=1 "
                    "AND json_extract(payload,'$.book_id')=? "
                    "AND json_extract(payload,'$.revision')=?",
                    (answer.book_id, revision),
                ).fetchone():
                    raise DomainError("Investor context changed during this answer. Ask again.")
                answer = answer.model_copy(
                    update={
                        "book_revision": revision,
                        "request_digest": bound.get("_request_digest"),
                    }
                )
            paper_view = (bound or {}).get("selected_paper_view")
            if (
                paper_view
                and PaperService(service.store).inspection(paper_view["order"]["id"]) != paper_view
            ):
                raise DomainError("The paper account changed during this answer. Ask again.")
            if bound and answer.profile_proposal:
                answer = answer.model_copy(
                    update={
                        "profile_proposal": answer.profile_proposal.model_copy(
                            update={"note": bound["setup"]["profile"]["note"]}
                        )
                    }
                )
            row = db.execute(
                "SELECT payload FROM companion_answers WHERE id=?", (answer.id,)
            ).fetchone()
            if row:
                previous = stored_answer(row[0])
                if (
                    previous.book_id,
                    previous.question,
                    previous.parent_answer_id,
                    previous.conversation_id,
                    previous.as_of,
                    previous.context.scenario_snapshot,
                    previous.request_digest,
                    previous.book_revision,
                ) != (
                    answer.book_id,
                    answer.question,
                    answer.parent_answer_id,
                    answer.conversation_id,
                    answer.as_of,
                    answer.context.scenario_snapshot,
                    answer.request_digest,
                    answer.book_revision,
                ):
                    raise DomainError(
                        "This question identity already has a different saved answer."
                    )
                return previous
            if (
                bound
                and (workspace := bound.get("_workspace"))
                and (answer.agent is None or answer.agent.frame == "evidence")
            ):
                answer = evidence_turn(
                    answer,
                    workspace,
                    bound.get("_previous_turn"),
                    ai=bound["_ai"],
                    depth=bound["_depth"],
                )
            if bound:
                answer.receipts = receipts(answer)
                try:
                    answer.view = presentation(answer, bound)
                    if not valid_view(answer):
                        answer.view = None
                except (ValidationError, DomainError):
                    answer.view = None
            db.execute(
                "INSERT INTO companion_answers VALUES(?,?,?)",
                (answer.id, now(), encode(answer.model_dump())),
            )
        return answer

    def fig(
        ref: str, label: str, value: dict[str, Any], category: Category = "observed_fact"
    ) -> ToolFigure:
        status = value["status"]
        return ToolFigure(
            ref=ref,
            label=label,
            value=value["value"],
            unit=value["unit"],
            as_of=value["as_of"],
            category=category,
            status=status
            if status
            in {
                "supported",
                "partial",
                "missing",
                "stale",
                "unsupported",
                "conflicting",
            }
            else "unsupported",
            reason=value.get("reason", ""),
            sources=value.get("sources", [])[:20],
        )

    def number(
        ref: str,
        label: str,
        value: object,
        as_of: str,
        source: str,
        unit: str = "INR",
        stale: bool = False,
    ) -> ToolFigure:
        return ToolFigure(
            ref=ref,
            label=label,
            value=str(value) if value is not None else None,
            unit=unit,
            as_of=as_of,
            status="missing" if value is None else "stale" if stale else "supported",
            category="scenario_assumption",
            sources=[source],
            reason="Hypothetical calculation; not an account transaction or forecast.",
        )

    def coverage(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        sources = current["sources"]
        return ToolRead(
            name="inspect_coverage",
            as_of=current["as_of"],
            category="unknown",
            summary=current["portfolio"]["performance"]["reason"]
            if current["portfolio"].get("period")
            else wording(
                ctx,
                "These sources show only what was recorded. Complete account returns, "
                "live news and broker connectivity are unavailable.",
                "Accepted observations establish their declared coverage, not a complete "
                "price/flow history. Current account performance and live feeds are unavailable.",
                "Coverage is source-declared: holdings, demat positions, cash, activity and "
                "prices are separate observations. Missing corporate actions, continuous "
                "valuations or external flows prevent account-return attribution. No live "
                "broker authorization or news feed is connected.",
            ),
            details={
                "sources": [
                    {
                        "provider": str(s.get("provider", ""))[:80],
                        "coverage": [
                            {
                                key: item.get(key)
                                for key in (
                                    "kinds",
                                    "first_effective_at",
                                    "last_effective_at",
                                    "currencies",
                                    "complete_history",
                                )
                            }
                            for item in s.get("coverage", [])
                        ],
                        "sample": bool(s.get("sample")),
                    }
                    for s in sources[:12]
                ],
                "shown": min(len(sources), 12),
                "total": len(sources),
                "explanation_style": current["setup"]["profile"]["depth"],
            },
            warnings=["Read-only: chat cannot place trades, approve goals or save preferences."]
            + (
                ["Source detail is limited to the latest twelve sources."]
                if len(sources) > 12
                else []
            ),
        )

    def holdings(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        read = checked_holdings(args, ctx)
        if (
            ctx.local_intent in {None, "context_followup_unknown"}
            or explanation_request(ctx.question) != "simple"
            or not read.figures
        ):
            return read
        summary = plain_holdings(state(ctx), ctx, read)
        return read.model_copy(update={"summary": summary}) if summary else read

    def checked_holdings(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        if ctx.local_intent in {
            "portfolio_allocation",
            "portfolio_exposure",
            "portfolio_priority",
            "portfolio_component",
        }:
            portfolio = current["portfolio"]
            balances = {h["instrument"]: h["market_value"] for h in portfolio["holdings"][:19]}
            balances["Cash"] = portfolio["cash"]
            equity = portfolio["equity"]
            rows = [row for row in current["allocation"] if row["instrument"] in balances]
            date = min(balance["as_of"] for balance in balances.values())
            figures = []
            for row in rows:
                instrument = row["instrument"]
                ref = "portfolio:cash" if instrument == "Cash" else f"holding:{instrument}"
                figures.append(fig(ref, row["name"], balances[instrument]))
                if row["share_pct"] is not None:
                    figures.append(
                        fig(
                            f"{ref}:share",
                            f"{row['name']} · Share of recorded value",
                            {
                                "value": row["share_pct"],
                                "as_of": min(date, equity["as_of"]),
                                "unit": "%",
                                "status": equity["status"],
                                "sources": equity["sources"],
                            },
                            "computed_result",
                        )
                    )
            summary = (
                "Here are the dated balances that make up your recorded portfolio. "
                "Known cash is shown separately. Where coverage is incomplete, "
                "these balances do not establish a complete allocation."
                if any(r["value"] is not None for r in rows)
                else "There are no dated balances to compare yet. Review coverage in Sources."
            )
            details: dict[str, Any] = {"topic": ctx.local_intent}
            if ctx.local_intent != "portfolio_allocation":
                known = [row for row in current["allocation"] if row["share_pct"] is not None]
                largest = max(known, key=lambda row: decimal(row["share_pct"]), default=None)
                if ctx.local_intent == "portfolio_component":
                    focus = re.sub(r"^(?:my |the )", "", ctx.focus or "").casefold()
                    matches = [
                        row
                        for row in rows
                        if focus
                        and (
                            focus == row["name"].casefold()
                            or focus == row["instrument"].casefold()
                            or focus in re.findall(r"\w+", row["name"].casefold())
                        )
                    ]
                    details["visible_refs"] = []
                    if len(matches) == 1:
                        selected = matches[0]
                        name = selected["name"]
                        ref = (
                            "portfolio:cash"
                            if selected["instrument"] == "Cash"
                            else f"holding:{selected['instrument']}"
                        )
                        details["visible_refs"] = [ref, f"{ref}:share"]
                        summary = (
                            f"Here’s how {name} contributes to your recorded allocation. "
                            "An allocation share says how much of your recorded value it "
                            "represents. Use a dated price history to assess performance."
                        )
                        if selected["share_pct"] is None:
                            summary = (
                                f"{name} is recorded, but incomplete prices or cash prevent "
                                "a reliable portfolio share."
                            )
                    else:
                        summary = (
                            "Which holding do you mean? Select its row in Overview for "
                            "the recorded value, share and valuation date."
                        )
                elif ctx.local_intent == "portfolio_priority":
                    summary = (
                        "Check the coverage and dates first. A missing or old balance can change "
                        "which investment dominates. Then compare the recorded mix with your "
                        "time horizon and the loss you could tolerate."
                    )
                    details["visible_refs"] = []
                elif largest and largest in rows:
                    summary = (
                        f"{largest['name']} is the largest part of your recorded portfolio. "
                        "Its share is measured against the total including recorded cash. "
                        "A move in that holding can have a greater effect on your balance than a "
                        "similar move in a smaller holding. Check the price dates first, then "
                        "use Explore to see how a different mix changes concentration. "
                        "This snapshot cannot establish returns."
                    )
                    ref = (
                        "portfolio:cash"
                        if largest["instrument"] == "Cash"
                        else f"holding:{largest['instrument']}"
                    )
                    details["visible_refs"] = [ref, f"{ref}:share"]
                else:
                    summary = (
                        "I can’t rank your exposures from incomplete values. Check which balances "
                        "or prices are missing in Sources before comparing the mix."
                    )
            return ToolRead(
                name="get_holdings",
                as_of=current["as_of"],
                category="observed_fact"
                if any(r["value"] is not None for r in rows)
                else "unknown",
                summary=summary,
                figures=figures,
                details=details,
            )
        if (
            ctx.local_intent
            in {
                "portfolio_value",
                "portfolio_performance",
                "portfolio_profit",
                "return_history",
                "portfolio_number",
                "portfolio_freshness",
            }
            | JOURNEY_INTENTS
        ):
            portfolio = current["portfolio"]
            performance = portfolio["performance"]
            return_known = performance["status"] == "supported" and performance["value"] is not None
            value_only = ctx.local_intent in {
                "portfolio_value",
                "portfolio_number",
                "portfolio_freshness",
            }
            figures = (
                [fig("portfolio:return", "Portfolio return", performance, "computed_result")]
                if return_known and not value_only
                else []
            )
            if return_known and not value_only and portfolio.get("period"):
                period = portfolio["period"]
                for key, title in (
                    ("gain", "Investment gain or loss"),
                    ("net_flow", "Net money added"),
                    ("opening", "Opening balance"),
                    ("closing", "Closing balance"),
                ):
                    figures.append(
                        fig(
                            "portfolio:" + key,
                            title,
                            {
                                **performance,
                                "value": period[key],
                                "unit": "INR",
                                "as_of": period["start"] if key == "opening" else period["end"],
                            },
                            "computed_result",
                        )
                    )
            if ctx.local_intent == "return_history" and not return_known:
                summary = (
                    "To calculate your return, Kosh needs a series of reliably dated portfolio "
                    "values and a complete record of deposits and withdrawals. That history "
                    "distinguishes investment gains or losses from money you added or took out."
                )
            else:
                summary = "Here is your recorded portfolio value."
                if return_known and not value_only:
                    summary = (
                        "Your time-weighted return measures how the investments changed "
                        "after removing money you added or took out. " + performance["reason"]
                    )
                if not return_known and not value_only:
                    summary = (
                        "Your portfolio return is unavailable because the records don’t establish "
                        "a complete history of portfolio values, deposits and withdrawals. "
                        "In Sources, review dated closing balances and prices at each transfer. "
                        "A balance alone cannot show what you earned."
                    )
                if ctx.local_intent == "portfolio_number":
                    summary = (
                        "That value describes the recorded holdings plus known cash. "
                        "If any prices or cash are missing, it is only the supported subtotal. "
                        "It does not measure gains or tell you what is assigned to a goal."
                    )
                elif ctx.local_intent == "portfolio_freshness":
                    summary = (
                        "The date below is the oldest valuation included in this balance or "
                        "known subtotal. Check the individual holdings in Overview or Sources "
                        "to see which marks are old, missing or from another date."
                    )
                equity = portfolio["equity"]
                source_dates = [
                    row["as_of"]
                    for row in current["allocation"]
                    if row["value"] is not None and row["as_of"]
                ] + [
                    holding["observed_at"]
                    for holding in portfolio["holdings"]
                    if holding["market_value"]["value"] is not None and holding["observed_at"]
                ]
                prefix = (
                    "Earnings unknown. "
                    if not return_known
                    and ctx.local_intent in {"portfolio_performance", "portfolio_profit"}
                    else ""
                )
                if equity["value"] is None:
                    subtotal = portfolio["known_subtotal"]
                    figures.append(
                        fig(
                            "portfolio:subtotal",
                            prefix + "Known portfolio subtotal",
                            {**subtotal, "as_of": min(source_dates, default=subtotal["as_of"])},
                        )
                    )
                else:
                    figures.append(
                        fig(
                            "portfolio:scope",
                            prefix + "Recorded portfolio value including known cash",
                            {**equity, "as_of": min(source_dates, default=equity["as_of"])},
                        )
                    )
            if ctx.local_intent in JOURNEY_INTENTS:
                figures.append(fig("portfolio:cash", "Known cash", portfolio["cash"]))
            return ToolRead(
                name="get_holdings",
                as_of=current["as_of"],
                summary=summary,
                category="observed_fact" if return_known or value_only else "limitation",
                figures=figures,
                details={
                    "topic": "portfolio_performance"
                    if ctx.local_intent == "return_history"
                    else ctx.local_intent
                },
            )
        if ctx.selection.instrument == "Cash" or ctx.local_intent == "portfolio_cash":
            return ToolRead(
                name="get_holdings",
                as_of=current["as_of"],
                summary="Known cash is part of the observed scope; "
                "it is not automatically assigned to a goal.",
                category="observed_fact",
                figures=[fig("portfolio:cash", "Known cash", current["portfolio"]["cash"])],
                details={"topic": "portfolio_cash"} if ctx.local_intent == "portfolio_cash" else {},
            )
        selected = [
            h
            for h in current["portfolio"]["holdings"]
            if not ctx.selection.instrument or h["instrument"] == ctx.selection.instrument
        ]
        figures = [
            fig(f"holding:{h['instrument']}", h["name"], h["market_value"]) for h in selected[:20]
        ]
        if not ctx.selection.instrument:
            portfolio = current["portfolio"]
            dated_values = [holding["market_value"] for holding in portfolio["holdings"]] + [
                portfolio["cash"]
            ]
            observed_dates = [
                value["as_of"] for value in dated_values if value["value"] is not None
            ]
            observed = portfolio["equity"]
            figures.insert(
                0,
                fig(
                    "portfolio:scope",
                    "Observed portfolio scope",
                    {**observed, "as_of": min(observed_dates, default=observed["as_of"])},
                ),
            )
            figures.append(fig("portfolio:cash", "Known cash", current["portfolio"]["cash"]))
        detail = [
            {
                "instrument": h["instrument"],
                "name": h["name"],
                "quantity": h["quantity"],
                "mark": h["mark"],
                "basis": h.get("basis"),
                "market_value": h["market_value"],
            }
            for h in selected[:8]
        ]
        allocation = current["allocation"]
        part = next((a for a in allocation if a["instrument"] == ctx.selection.instrument), None)
        allocation_context: dict[str, Any] = {
            "basis": "No complete comparison available",
            "majority": None,
            "largest": None,
        }
        if part is not None and all(a["share_pct"] is not None for a in allocation):
            selected_value = decimal(part["value"])
            allocation_context = {
                "basis": "Complete observed portfolio including known cash",
                "majority": selected_value * 2 > decimal(current["portfolio"]["equity"]["value"]),
                "largest": all(selected_value >= decimal(a["value"]) for a in allocation),
            }
        return ToolRead(
            name="get_holdings",
            as_of=current["as_of"],
            category="observed_fact",
            summary=wording(
                ctx,
                "This is what your recorded investments are worth at their listed prices. "
                "Older or missing prices limit the total. This does not show past returns.",
                "Observed units and their dated marks determine these values; known cash "
                "is included in the portfolio scope. A holdings snapshot is not performance.",
                "Valuation uses accepted current observations, each quote's effective date "
                "and known cash. Stale/missing marks preserve their status. Unknown cost "
                "basis prevents gain attribution; snapshot holdings cannot reconstruct "
                "historical holdings, cashflows or account performance.",
            ),
            figures=figures,
            details={
                "holdings": detail,
                "allocation_context": allocation_context,
                "includes_known_cash": current["portfolio"]["cash"]["value"] is not None,
                "scope_complete": current["portfolio"]["equity"]["value"] is not None,
                "shown": len(detail),
                "values_shown": min(len(selected), 20),
                "total": len(selected),
                "explanation_style": current["setup"]["profile"]["depth"],
            },
            warnings=[
                "Showing up to twenty holding values and eight descriptions; select a holding."
            ]
            if len(selected) > 8
            else [],
        )

    def goal(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        active = next(
            (g for g in current["goals"] if g["id"] == ctx.selection.goal_id),
            current["active_goal"],
        )
        if active and active["id"] != (current["active_goal"] or {}).get("id"):
            return ToolRead(
                name="get_goal",
                as_of=active["as_of"],
                summary="Selected prior goal approval snapshot; this is not current progress.",
                figures=[
                    fig(
                        "goal:original",
                        f"Prior approved value · {active['title']} · "
                        f"deadline {active['target_date']}",
                        active["valuation"],
                        "computed_result",
                    )
                ],
                details={
                    key: active.get(key)
                    for key in (
                        "id",
                        "root_id",
                        "version",
                        "title",
                        "target",
                        "target_date",
                        "monthly",
                        "annual_return",
                        "assignments",
                        "assigned_cash",
                        "approval_snapshot_id",
                        "calculation",
                    )
                },
            )
        status = current["goal_status"]
        if not active or not status or not status.get("calculation"):
            return ToolRead(
                name="get_goal",
                as_of=current["as_of"],
                category="unknown",
                summary="No calculable current confirmed goal is available. Review its "
                "fixed date, assigned assets and missing prices. Earlier approvals remain "
                "available when selected.",
            )
        figures = [
            number(
                f"goal:{key}",
                title,
                value,
                current["as_of"],
                active["id"],
                stale=bool(status["warnings"]),
            )
            for key, title, value in [
                ("assigned", "Assigned starting value", status["current"]),
                (
                    "endpoint",
                    f"Value at fixed deadline {active['target_date']}",
                    status["calculation"]["scenario_value"],
                ),
                ("gap", f"Shortfall on {active['target_date']}", status["gap"]),
            ]
        ]
        figures[0].category = "observed_fact"
        if ctx.local_intent in JOURNEY_INTENTS:
            figures.extend(
                number(key, label, active[field], current["as_of"], active["id"], unit=unit)
                for key, label, field, unit in (
                    (
                        "goal:target",
                        f"Confirmed target for {active['target_date']}",
                        "target",
                        "INR",
                    ),
                    ("goal:monthly", "Saved monthly contribution", "monthly", "INR"),
                    ("goal:assumed_return", "Assumed annual growth", "annual_return", "%"),
                )
            )
        point = next(
            (p for p in status["points"] if p["date"] == ctx.selection.selected_date), None
        )
        if point:
            figures.insert(
                0,
                number(
                    "goal:selected_point",
                    f"Path value on {point['date']}",
                    point["scenario"],
                    current["as_of"],
                    active["id"],
                    stale=bool(status["warnings"]),
                ),
            )
        plain = ctx.local_intent == "goal_simple"
        return ToolRead(
            name="get_goal",
            as_of=current["as_of"],
            summary=(
                "If you keep saving the same amount, "
                + (
                    "this plan still falls short of your target on the deadline. "
                    if decimal(status["gap"]) > 0
                    else "this plan reaches your target by the deadline. "
                )
                + "The growth is only an assumption, so the real result can be higher or lower."
            )
            if plain and status["gap"] is not None
            else (
                "This projection uses your saved monthly contributions and assumed growth. "
                "Actual returns can differ."
            )
            if point
            else wording(
                ctx,
                f"Your confirmed plan is {active['title']}, due {active['target_date']}. "
                "The starting amount is assigned to this goal. Regular contributions add "
                "money; any growth rate is an assumption, not a promised return.",
                f"The confirmed goal is {active['title']}, due {active['target_date']}. "
                "These figures use assigned units/cash and saved contribution assumptions. "
                "An exploration does not revise the confirmed goal.",
                f"The confirmed goal is {active['title']}, due {active['target_date']}. "
                "Current assigned units are valued at dated marks; deterministic calendar "
                "periods and end-of-period contributions drive the scenario. Fixed return "
                "is hypothetical, and reservations are internal planning allocations, not "
                "broker segregation. Approval snapshots and later progress are distinct.",
            ),
            figures=figures,
            details={
                **(
                    {
                        "visible_refs": [
                            "goal:selected_point",
                            "goal:monthly",
                            "goal:assumed_return",
                            "goal:gap",
                        ]
                    }
                    if point
                    else {}
                ),
                "goal": {
                    key: active.get(key)
                    for key in (
                        "id",
                        "root_id",
                        "version",
                        "title",
                        "target",
                        "target_date",
                        "monthly",
                        "annual_return",
                        "assignments",
                        "assigned_cash",
                        "approval_snapshot_id",
                    )
                },
                "explanation_style": current["setup"]["profile"]["depth"],
            },
        )

    def experiment(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        run = next((r for r in current["runs"] if r["id"] == ctx.selection.experiment_id), None)
        if not run:
            return ToolRead(
                name="get_experiment",
                as_of=current["as_of"],
                category="unknown",
                summary="Select an experiment to inspect its rules and outcome.",
            )
        result = run.get("result") or {}
        dataset = result.get("dataset", {})
        baseline = result.get("baseline") or {}
        groups = {**result.get("families", {}), "buy_hold": baseline}
        figures: list[ToolFigure] = []
        points: dict[str, Any] = {}
        family_names = {
            "rules": "Confirmed daily rules",
            "sma": "SMA trend following",
            "rebalance": "Calendar rebalancing",
            "buy_hold": "Buy-and-hold benchmark",
        }
        selected_family = (
            "buy_hold"
            if ctx.selection.strategy_family == "baseline"
            else ctx.selection.strategy_family
        )
        if ctx.local_intent in {
            "strategy_result",
            "strategy_fee_change",
            "strategy_simple",
            "strategy_followup",
        } and (
            run["status"] != "completed"
            or not (groups.get(selected_family) if selected_family else any(groups.values()))
        ):
            return ToolRead(
                name="get_experiment",
                as_of=book_date(run["created_at"]),
                category="unknown",
                summary=(
                    "This selection has no completed result. "
                    "Select a saved experiment and one of its available strategy rules."
                ),
            )
        if ctx.local_intent == "strategy_fee_change":
            return ToolRead(
                name="get_experiment",
                as_of=book_date(run["created_at"]),
                category="scenario_assumption",
                summary=(
                    "This saved run records one set of cost assumptions. To see what a fee change "
                    "did, compare against a second run with the same data, dates and settings, "
                    "changing only that fee."
                ),
            )
        rules_name = family_names.get(selected_family or "", "Strategy comparison")
        benchmark_verified = (
            run["status"] == "completed"
            and bool(baseline)
            and result.get("evidence_quality", {}).get("benchmark")
            == "same_window_resources_and_costs"
        )
        if ctx.local_intent == "strategy_cost_comparison":
            run_date = book_date(run["created_at"])
            strategy = groups.get(selected_family or "") or {}
            if not selected_family or selected_family == "buy_hold":
                return ToolRead(
                    name="get_experiment",
                    as_of=run_date,
                    category="unknown",
                    summary=(
                        "Select a strategy rule to compare its modeled costs with buy-and-hold."
                    ),
                )
            if (
                not benchmark_verified
                or not dataset.get("end")
                or strategy.get("initial") is None
                or strategy.get("initial") != baseline.get("initial")
                or strategy.get("total_costs") is None
                or baseline.get("total_costs") is None
            ):
                return ToolRead(
                    name="get_experiment",
                    as_of=run_date,
                    category="unknown",
                    summary=(
                        "A verified buy-and-hold cost comparison is unavailable for this result. "
                        "Choose a completed comparison with a saved benchmark."
                    ),
                )
            strategy_costs = decimal(str(strategy["total_costs"]), nonnegative=True)
            baseline_costs = decimal(str(baseline["total_costs"]), nonnegative=True)
            if strategy_costs == baseline_costs:
                comparison_note = f"{rules_name} and buy-and-hold had the same modeled costs."
            else:
                direction = "higher" if strategy_costs > baseline_costs else "lower"
                comparison_note = f"{rules_name} had {direction} modeled costs than buy-and-hold."
            return ToolRead(
                name="get_experiment",
                as_of=run_date,
                category="scenario_assumption",
                summary=(
                    f"{comparison_note} Both totals include commission and slippage over "
                    "the same dates and starting resources in this saved simulation. "
                    "Those costs already reduce the ending balance. To isolate their effect, "
                    "change only the cost assumption in a new run."
                ),
                figures=[
                    number(
                        f"experiment:{family}:total_costs",
                        f"{family_names[family]} · Modeled costs",
                        costs,
                        dataset["end"],
                        run["id"],
                    )
                    for family, costs in (
                        (selected_family, strategy_costs),
                        ("buy_hold", baseline_costs),
                    )
                ],
            )
        if ctx.local_intent == "strategy_driver":
            strategy = groups.get(selected_family or "") or {}
            valid = (
                benchmark_verified
                and selected_family is not None
                and selected_family != "buy_hold"
                and strategy.get("final") is not None
                and baseline.get("final") is not None
                and bool(dataset.get("end"))
            )
            return ToolRead(
                name="get_experiment",
                as_of=book_date(run["created_at"]),
                category="scenario_assumption" if valid else "unknown",
                summary=(
                    "The comparison shows how the rule fared against buy-and-hold with the "
                    "same dates, starting resources and cost rules. It can’t isolate a single "
                    "driver. Look for when the paths diverge, then compare the actual fills "
                    "and costs and whether the strategy was holding cash during that period."
                    if valid
                    else "Select a completed strategy with a verified buy-and-hold benchmark "
                    "to compare the paths. A result without that comparison cannot identify "
                    "which differences belong to the rule."
                ),
                figures=[
                    number(
                        f"experiment:{family}:final",
                        f"{family_names[family]} · Ending value",
                        outcome["final"],
                        dataset["end"],
                        run["id"],
                    )
                    for family, outcome in ((selected_family, strategy), ("buy_hold", baseline))
                    if valid and family is not None
                ],
            )
        basis = "synthetic weekday prices" if dataset.get("synthetic") else "recorded daily prices"
        view = ctx.selection.strategy_view or "equity"
        comparison = ""
        if benchmark_verified:
            comparison = (
                " Switch to a strategy rule to compare it with buy-and-hold."
                if selected_family == "buy_hold"
                else " Compare it with buy-and-hold over the same dates and starting resources."
            )
        focus = {
            "equity": "The equity line tracks the value of the simulated account." + comparison,
            "drawdown": "Drawdown measures the fall from a previous peak, adjusted for flows. "
            "Inspect recorded fills before attributing the decline to the rule.",
            "costs": "Modeled costs combine commission and slippage. "
            "The ending value already reflects them.",
        }[view]
        point_note = ""
        metrics = [
            ("initial", "Starting value", "INR"),
            ("final", "Ending value", "INR"),
            ("total_costs", "Modeled costs", "INR"),
            ("net_change_excluding_flows", "Change excluding external flows", "INR"),
            ("max_drawdown_pct", "Maximum historical drawdown", "%"),
            ("flow_adjusted_return_pct", "Flow-adjusted historical change", "%"),
        ]
        for family, values in groups.items():
            if selected_family and family != selected_family:
                continue
            if not values:
                continue
            for key, title, unit in metrics:
                figures.append(
                    number(
                        f"experiment:{family}:{key}",
                        f"{family_names[family]} · {title}",
                        values.get(key),
                        dataset.get("end", book_date(run["created_at"])),
                        run["id"],
                        unit,
                    )
                )
            end = ctx.selection.selected_date or ctx.selection.period_end
            start = ctx.selection.selected_date or ctx.selection.period_start
            if end:
                rows = [
                    p
                    for p in values.get("curve", [])
                    if p["date"] <= end and (not start or p["date"] >= start)
                ]
                point = rows[-1] if rows else None
                if point:
                    curve = values["curve"]
                    index = curve.index(point)
                    prior = curve[index - 1] if index else None
                    movement = None
                    if prior:
                        key = "drawdown_pct" if view == "drawdown" else "equity"
                        if point.get(key) is not None and prior.get(key) is not None:
                            delta = decimal(point[key]) - decimal(prior[key])
                            movement = (
                                "increased"
                                if delta > 0
                                else "decreased"
                                if delta < 0
                                else "held steady"
                            )
                            measure = "Drawdown" if view == "drawdown" else "Equity"
                            if selected_family == family:
                                point_note = f" {measure} {movement} from the previous close."
                    figures.append(
                        number(
                            f"experiment:{family}:selected_value",
                            f"{family_names[family]} · selected close value",
                            point["equity"],
                            point["date"],
                            run["id"],
                        )
                    )
                    points[family] = {
                        key: point.get(key)
                        for key in (
                            "date",
                            "cash",
                            "positions",
                            "next_orders",
                            "next_rule",
                            "marked_at",
                        )
                    }
                    if point.get("drawdown_pct") is not None:
                        figures.append(
                            number(
                                f"experiment:{family}:selected_drawdown",
                                f"{family_names[family]} · selected drawdown",
                                point["drawdown_pct"],
                                point["date"],
                                run["id"],
                                "%",
                            )
                        )
                    points[family]["orders"] = point.get("orders", [])[:8]
                    points[family]["orders_total"] = len(point.get("orders", []))
                    points[family]["movement"] = movement
        direct = ctx.local_intent in {
            "strategy_result",
            "strategy_simple",
            "strategy_followup",
            "strategy_drawdown",
        }
        visible: list[str] = []
        if direct and selected_family:
            selected_points = points.get(selected_family, {})
            main_metric = {
                "equity": "selected_value" if selected_points else "final",
                "drawdown": "selected_drawdown" if selected_points else "max_drawdown_pct",
                "costs": "total_costs",
            }[view]
            visible = [f"experiment:{selected_family}:{main_metric}"]
            if ctx.local_intent == "strategy_simple":
                focus = {
                    "equity": "This line shows what the practice account was worth.",
                    "drawdown": (
                        "This shows how far the simulated account fell from an earlier high, "
                        "after accounting for deposits and withdrawals."
                    ),
                    "costs": "These are the trading costs included in the simulation.",
                }[view]
                point_note = ""
            if ctx.local_intent == "strategy_drawdown":
                focus = (
                    "Drawdown measures how far the simulated account has fallen from a previous "
                    "peak after adjusting for flows. A large reading tells you the size "
                    "of the decline, but alone cannot explain what drove it. Inspect the peak "
                    "and fills leading to this date to see what the strategy held."
                )
            if ctx.local_intent == "strategy_followup":
                visible.extend(
                    f"experiment:{selected_family}:{metric}"
                    for metric in ("max_drawdown_pct", "total_costs", "net_change_excluding_flows")
                )
                focus = (
                    "Maximum drawdown is the largest fall from a previous peak in the full run, "
                    "adjusted for deposits and withdrawals. "
                    "The selected session can be shallower. Modeled commission and slippage "
                    "are already reflected in the ending value."
                )
                if benchmark_verified and selected_family != "buy_hold":
                    visible.append("experiment:buy_hold:final")
                    figures.append(
                        number(
                            "experiment:buy_hold:final",
                            "Buy-and-hold benchmark · Ending value",
                            baseline.get("final"),
                            dataset["end"],
                            run["id"],
                        )
                    )
                    focus = (
                        "The benchmark is buy-and-hold. It keeps the original investments "
                        "instead of following the trading signals. Both use the same dates, "
                        "starting resources and cost rules. " + focus
                    )
                focus += " These figures do not tell you what caused market prices to move."
        return ToolRead(
            name="get_experiment",
            as_of=book_date(run["created_at"]),
            category="scenario_assumption",
            summary=(
                f"You’re looking at {rules_name} on {basis}. "
                f"The test ran from {dataset.get('start')} to {dataset.get('end')}. "
                f"{focus}{point_note}"
                + (
                    " This fixture shows how the rule behaves in the simulator."
                    if dataset.get("synthetic")
                    else ""
                )
            )
            if result
            else "This run has no completed result yet.",
            figures=figures,
            details={
                "id": run["id"],
                "status": run["status"],
                "dataset": {
                    k: dataset.get(k)
                    for k in (
                        "id",
                        "revision",
                        "hash",
                        "synthetic",
                        "calendar",
                        "adjustment",
                        "start",
                        "end",
                        "currency",
                    )
                },
                "engine_version": result.get("engine_version"),
                "specification": {
                    key: run["specification"].get(key)
                    for key in (
                        "goal_id",
                        "start",
                        "end",
                        "target_weights",
                        "initial_cash",
                        "initial_positions",
                        "commission_bps",
                        "slippage_bps",
                        "fast",
                        "slow",
                        "rebalance",
                        "quantity_steps",
                        "code_revision",
                    )
                },
                "selected_points": points,
                "family_label": rules_name,
                "strategy_view": view,
                "fill_support": (
                    "Close signals are evaluated before subsequent execution. "
                    "Recorded fills alone do not explain price movement."
                ),
                "explanation_style": current["setup"]["profile"]["depth"],
                **({"visible_refs": visible} if visible else {}),
            },
            warnings=["Synthetic daily prices; no exchange-market validation."]
            if dataset.get("synthetic")
            else [],
        )

    async def simulate(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        if not current["sample"] or ctx.as_of != current["as_of"] or not ctx.request_id:
            raise DomainError("The automatic comparison requires a current fictional book.")
        inputs = practice_inputs(ctx.book_id, current["setup"]["revision"], ctx.request_id)
        run = await run_experiment(service, inputs, snapshot=current)
        if run["status"] != "completed" or not run.get("result"):
            raise DomainError(run["error"] or "A comparison is already running.")
        current["runs"] = [run]
        selected = ctx.selection.model_copy(update={"experiment_id": run["id"]})
        read = experiment({}, replace(ctx, selection=selected, local_intent="strategy_followup"))
        data = run["result"]
        if not data["families"].get("sma") or not data.get("baseline"):
            raise DomainError("The sample comparison is incomplete. Review the run in Studio.")
        difference = decimal(data["families"]["sma"]["final"]) - decimal(data["baseline"]["final"])
        read.figures.append(
            number(
                "experiment:sma:relative",
                "Difference from buy-and-hold",
                money(difference),
                inputs.end,
                run["id"],
            )
        )
        read.figures.append(
            number(
                "experiment:buy_hold:total_costs",
                "Buy-and-hold costs",
                data["baseline"]["total_costs"],
                inputs.end,
                run["id"],
            )
        )
        outcome = "ahead of" if difference > 0 else "behind" if difference < 0 else "level with"
        read.summary = (
            f"The trend rule finished {outcome} buying and holding on fictional prices. "
            f"I started with ₹1,00,000 in cash and tested {inputs.start} to {inputs.end}. "
            "The rule targets up to 70% equity and 30% gold when the 5-day average price "
            "crosses above the 20-day average. "
            "Both tests include 0.10% commission and 0.05% slippage per fill. "
            "Drawdown shows the largest fall from a previous peak. "
            "This simulation cannot predict your returns. No trades were placed."
        )
        read.details["visible_refs"] = [
            "experiment:sma:relative",
            "experiment:sma:final",
            "experiment:buy_hold:final",
            "experiment:sma:max_drawdown_pct",
            "experiment:sma:total_costs",
            "experiment:buy_hold:total_costs",
        ]
        return read.model_copy(update={"name": "run_strategy_comparison"})

    def scenario(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        previous: GoalView | None = current.get("_gap_view")
        if ctx.local_intent == "scenario_gap" and previous:
            closed = decimal(previous.gap) == 0
            return ToolRead(
                name="get_scenario",
                as_of=previous.as_of,
                category="scenario_assumption",
                summary=(
                    "Yes, the comparison reaches your target"
                    if closed
                    else "No, the comparison still falls short"
                )
                + f" by {previous.points[-1].date}. It uses the same assumptions as the "
                "previous answer. Your plan is unchanged.",
                figures=[
                    number(
                        f"scenario:{key}",
                        label,
                        value,
                        previous.as_of,
                        previous.result_id,
                        stale=current["_gap_stale"],
                    )
                    for key, label, value in (
                        ("gap", "Amount still needed", previous.gap),
                        ("endpoint", "Projected balance", previous.points[-1].scenario),
                        ("monthly", "Monthly contribution in this comparison", previous.monthly),
                    )
                ],
            )
        draft = current.get("assistant_scenario")
        selected = (
            draft
            if ctx.selection.scenario_snapshot
            else next(
                (r for r in current["scenarios"] if r["id"] == ctx.selection.scenario_id), None
            )
        )
        if not selected:
            return ToolRead(
                name="get_scenario",
                as_of=current["as_of"],
                category="unknown",
                summary=(
                    "Set a goal before comparing monthly contributions in Explore."
                    if ctx.local_intent == "scenario_contribution"
                    else "Which exploration do you mean? "
                    "Wait for the current result or select a saved proposal."
                ),
            )
        result = selected.get("result", {})
        date = book_date(selected["created_at"])
        figures = [
            number(
                f"scenario:{key}",
                title,
                value,
                date,
                selected["id"],
                stale=bool(result.get("warnings")),
            )
            for key, title, value in [
                ("assigned", "Proposed assigned value", result.get("current")),
                (
                    "endpoint",
                    "Proposed value at the deadline",
                    (result.get("calculation") or {}).get("scenario_value"),
                ),
                ("gap", "Proposed gap at the deadline", result.get("gap")),
                (
                    "monthly",
                    "Proposed monthly contribution",
                    selected.get("plan", {}).get("monthly"),
                ),
            ]
        ]
        endpoint = (result.get("calculation") or {}).get("scenario_value")
        if "saved_delta" in result:
            delta = result["saved_delta"]
            label = "Endpoint change from confirmed plan at the explored date"
        else:
            baseline = (selected.get("baseline") or {}).get("calculation") or {}
            prior = baseline.get("scenario_value")
            delta = (
                money(decimal(endpoint) - decimal(prior))
                if endpoint is not None and prior is not None
                else None
            )
            label = "Endpoint change from confirmed plan"
        if delta is not None:
            figures.append(
                number(
                    "scenario:endpoint_delta",
                    label,
                    delta,
                    date,
                    selected["id"],
                    stale=bool(result.get("warnings")),
                )
            )
        summary = None
        visible: list[str] = []
        if draft:
            target_date = result["target_date"]
            if target_date is None:
                figures = []
            summary = (
                "This is a hypothetical result captured when you asked. "
                "Your confirmed plan is unchanged."
                if target_date
                else "This is a hypothetical allocation captured when you asked. "
                "Your holdings are unchanged."
            )
            if target_date:
                summary += f" The explored date was {target_date}."
            saved_points = result.get("saved_path") or []
            if delta is not None and saved_points:
                if result.get("saved_gap") is not None:
                    figures.append(
                        number(
                            "scenario:saved_gap",
                            "Saved plan shortfall at this date",
                            result["saved_gap"],
                            date,
                            selected["id"],
                            stale=bool(result.get("warnings")),
                        )
                    )
                figures.append(
                    number(
                        "scenario:saved_endpoint",
                        "Saved plan at the explored date",
                        saved_points[-1]["scenario"],
                        date,
                        selected["id"],
                        stale=bool(result.get("warnings")),
                    )
                )
            if ctx.local_intent in {"scenario_comparison", "scenario_change"}:
                if delta is None:
                    summary += (
                        " The saved path cannot be valued at the explored date."
                        if target_date
                        else " There is no confirmed goal to compare."
                    )
                else:
                    changes = [
                        label
                        for key, label in [
                            ("monthly", "monthly contribution"),
                            ("annual_return", "assumed return"),
                            ("target_date", "target date"),
                        ]
                        if selected["plan"][key] != current["plan"][key]
                    ]
                    summary += " Both paths use that date."
                    if changes:
                        summary += f" The assumptions you changed are: {', '.join(changes)}."
                    if ctx.local_intent == "scenario_change" and changes == [
                        "monthly contribution"
                    ]:
                        summary += (
                            " The contribution adds less new money at each interval."
                            if decimal(selected["plan"]["monthly"])
                            < decimal(current["plan"]["monthly"])
                            else " The contribution adds more new money at each interval."
                        )
            if target_date and ctx.local_intent == "scenario_zero_growth":
                summary = (
                    "A zero growth assumption removes market growth from the path. "
                    "Your modeled contributions still add money each month, so the projected "
                    "balance can move even when the portfolio earns nothing in the scenario."
                )
                visible = ["scenario:monthly", "scenario:endpoint"]
            if target_date and ctx.local_intent == "scenario_followup":
                summary = (
                    "Your monthly contribution controls how much new money is added. "
                    "The assumed growth rate applies to the balance over time. "
                    "The target gap shows what is still missing at the explored date. "
                    f"This is a hypothetical comparison at {target_date}."
                )
                figures.append(
                    number(
                        "scenario:saved_monthly",
                        "Saved monthly contribution",
                        current["plan"]["monthly"],
                        date,
                        selected["baseline_goal_id"],
                    )
                )
                visible = ["scenario:monthly", "scenario:saved_monthly", "scenario:gap"]
            elif target_date and ctx.local_intent == "scenario_simple":
                summary = "This is a hypothetical amount. Your saved plan stays the same."
                visible = ["scenario:endpoint"]
            for warning in result["warnings"]:
                if len(summary) + len(warning) > 1900:
                    summary += " See Explore for remaining source limitations."
                    break
                summary += f" {warning}"
        if not visible and endpoint is not None:
            if ctx.local_intent == "scenario_contribution":
                visible = [
                    "scenario:monthly",
                    "scenario:endpoint",
                    "scenario:gap",
                    "scenario:saved_gap",
                    "scenario:endpoint_delta",
                ]
                summary = (
                    (
                        "For this fictional example, I added ₹5,000 each month. "
                        if current.get("_contribution_example")
                        else ""
                    )
                    + (
                        "The higher contribution still leaves a shortfall "
                        if result.get("gap") is not None and decimal(result["gap"]) > 0
                        else "The hypothetical plan reaches your goal "
                        if result.get("gap") is not None
                        else "Here is the hypothetical projection "
                    )
                    + f"on {result['target_date']}. "
                    "This compares the hypothetical result with your confirmed plan. "
                    "No change was saved."
                )
            elif ctx.local_intent == "scenario_gap" and result.get("gap") is not None:
                visible = ["scenario:gap", "scenario:endpoint", "scenario:monthly"]
                summary = (
                    (
                        "Yes, this preview reaches the target"
                        if decimal(result["gap"]) == 0
                        else "No, this preview still falls short"
                    )
                    + f" by {result['target_date']}. This uses the current monthly amount. "
                    "Your saved plan is unchanged."
                )
            elif ctx.local_intent == "scenario_result":
                visible = ["scenario:endpoint", "scenario:gap"]
            elif ctx.local_intent in {"scenario_change", "scenario_comparison"}:
                visible = [
                    "scenario:endpoint",
                    "scenario:saved_endpoint",
                    "scenario:endpoint_delta",
                ]
            elif ctx.local_intent == "scenario_simple":
                summary = (
                    "This saved proposal shows a hypothetical outcome. "
                    "Your confirmed goal stays the same."
                )
                visible = ["scenario:endpoint"]
            elif ctx.local_intent == "scenario_followup":
                summary = (
                    "The proposed contribution adds new money under the saved assumptions. "
                    "The projected value and amount still needed are different measures. "
                    "This historical proposal has not revised your confirmed plan."
                )
                visible = ["scenario:monthly", "scenario:endpoint", "scenario:gap"]
        selected_date = ctx.selection.selected_date
        if selected_date and draft and ctx.local_intent != "scenario_gap":
            selected_values = [
                (
                    ref,
                    title,
                    next(
                        (point["scenario"] for point in series if point["date"] == selected_date),
                        None,
                    ),
                )
                for ref, title, series in [
                    ("scenario:selected_point", "Hypothetical value", result.get("points") or []),
                    ("scenario:saved_point", "Saved path value", result.get("saved_path") or []),
                ]
            ]
            point_refs = []
            for ref, title, value in selected_values:
                if value is not None:
                    figures.append(
                        number(
                            ref,
                            f"{title} on {selected_date}",
                            value,
                            date,
                            selected["id"],
                            stale=bool(result.get("warnings")),
                        )
                    )
                    point_refs.append(ref)
            if point_refs:
                summary = (
                    f"The selected point shows the hypothetical balance on {selected_date}. "
                    "Your confirmed plan is unchanged."
                )
                summary += (
                    " The saved path uses the same date."
                    if len(point_refs) > 1
                    else " A saved value is unavailable on that date."
                )
                proposed = selected_values[0][2]
                saved = selected_values[1][2]
                if (
                    proposed is not None
                    and saved is not None
                    and ctx.local_intent in {"scenario_change", "scenario_comparison"}
                ):
                    figures.append(
                        number(
                            "scenario:point_delta",
                            "Hypothetical value minus saved value",
                            money(decimal(proposed) - decimal(saved)),
                            date,
                            selected["id"],
                            stale=bool(result.get("warnings")),
                        )
                    )
                    point_refs.append("scenario:point_delta")
                if (
                    ctx.local_intent == "scenario_change"
                    and proposed is not None
                    and saved is not None
                ):
                    monthly_change = decimal(selected["plan"]["monthly"]) - decimal(
                        current["plan"]["monthly"]
                    )
                    growth_changed = decimal(selected["plan"]["annual_return"]) != decimal(
                        current["plan"]["annual_return"]
                    )
                    if monthly_change and not growth_changed:
                        direction = "less" if monthly_change < 0 else "more"
                        summary += f" The draft adds {direction} new money each month."
                    elif monthly_change and growth_changed:
                        summary += (
                            " The monthly contribution and growth assumption both changed. "
                            "Test them separately to see how much each one affects the result."
                        )
                    elif growth_changed:
                        summary += (
                            " The draft uses a different assumed growth rate, which changes how "
                            "the modeled balance compounds."
                        )
                    summary += " The target gap is calculated at the goal date."
                elif ctx.local_intent == "scenario_followup":
                    summary += (
                        " The draft uses the contributions and growth assumption shown in Explore."
                        " The gap to the goal is calculated at the target date."
                    )
                for warning in result["warnings"]:
                    if len(summary) + len(warning) > 1900:
                        summary += " See Explore for remaining source limitations."
                        break
                    summary += f" {warning}"
                visible = point_refs
        allocation = result.get("allocation", [])
        for index, row in enumerate(allocation[:20]):
            for key, title in [("original", "Observed amount"), ("proposed", "Proposed amount")]:
                figures.append(
                    number(
                        f"scenario:allocation:{index}:{key}",
                        f"{row['instrument']}: {title}",
                        row.get(key),
                        date,
                        selected["id"],
                    )
                )
        return ToolRead(
            name="get_scenario",
            as_of=date,
            category="scenario_assumption",
            summary=summary
            or wording(
                ctx,
                "This saved exploration shows what follows from different contributions "
                "or allocation. It has not changed your confirmed goal or investments.",
                "The saved scenario is a proposal. Its contribution, date and allocation "
                "assumptions remain separate from the confirmed goal and ledger.",
                "The immutable saved scenario preserves its preview and allocation basis. "
                "It is not an order, revaluation of historical holdings or approved goal "
                "revision. Fixed-return projections are assumptions, without calibrated odds.",
            ),
            figures=figures,
            details={
                "id": selected["id"],
                "name": selected.get("name"),
                **({} if draft else {"plan": selected.get("plan")}),
                "allocation": allocation[:20],
                "allocation_shown": min(len(allocation), 20),
                "allocation_total": len(allocation),
                "explanation_style": current["setup"]["profile"]["depth"],
                "baseline_goal_id": selected.get("baseline_goal_id"),
                **({"visible_refs": visible} if visible else {}),
            },
            warnings=["Allocation detail is limited to twenty rows."]
            if len(allocation) > 20
            else [],
        )

    def paper_risk(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        if ctx.selection.chart == "paper-funding" and not ctx.selection.paper_order_id:
            with closing(service.store.connect()) as db:
                ready = bool(
                    db.execute(
                        "SELECT 1 FROM companion_runs WHERE status='completed' "
                        "AND result IS NOT NULL LIMIT 1"
                    ).fetchone()
                )
            next_step = (
                "Choose a completed experiment, then confirm how much simulated cash to start with."
                if ready
                else "Complete a Strategy Lab experiment first so practice has recorded prices."
            )
            return ToolRead(
                name="get_paper_risk",
                as_of=ctx.as_of,
                category="education",
                summary=(
                    "Paper practice uses a separate simulated cash balance and the selected "
                    "experiment’s recorded prices. "
                    + next_step
                    + " Funding does not move cash in your portfolio or change a saved goal."
                ),
            )
        view = state(ctx).get("selected_paper_view")
        if not view or view["order"]["id"] != ctx.selection.paper_order_id:
            raise DomainError("Select a paper risk decision belonging to this book.")
        order = view["order"]
        observed = book_date(order["created_at"])
        if observed > ctx.as_of:
            raise DomainError("This paper decision was not available on the selected as-of date.")
        account, fills = view["account"], view["fills"]
        figures = [
            number(
                "paper:risk:equity",
                "Simulated equity at risk check",
                order["decision"]["equity"],
                observed,
                order["id"],
            ),
            number(
                "paper:order:quantity",
                f"Requested simulated units · {order['instrument']}",
                order["quantity"],
                observed,
                order["id"],
                unit="units",
            ),
            number(
                "paper:order:filled_quantity",
                f"Posted simulated units · {order['instrument']}",
                order["filled_quantity"],
                view["as_of"],
                order["id"],
                unit="units",
            ),
            number(
                "paper:order:modeled_fee",
                "Modeled fee for the complete requested order",
                order["fee"],
                observed,
                order["id"],
            ),
            number(
                "paper:account:cash",
                "Current simulated account cash",
                account["cash"],
                view["as_of"],
                account["id"],
            ),
            number(
                "paper:account:held_quantity",
                f"Current simulated held units · {order['instrument']}",
                account["positions"].get(order["instrument"], "0"),
                view["as_of"],
                account["id"],
                unit="units",
            ),
        ]
        for fill in fills[:8]:
            for key, label, unit in (
                ("quantity", "Posted simulated fill units", "units"),
                ("price", "Posted simulated fill unit price", "INR/unit"),
                ("fee", "Charged simulated fill fee", "INR"),
            ):
                figures.append(
                    number(
                        f"paper:fill:{fill['id']}:{key}",
                        f"{label} · {order['instrument']}",
                        fill[key],
                        view["as_of"],
                        fill["id"],
                        unit=unit,
                    )
                )
        return ToolRead(
            name="get_paper_risk",
            as_of=view["as_of"],
            category="scenario_assumption",
            summary="This is a persisted policy decision for simulated cash and held units. "
            "Posted fills and charged fees are separate from the full order's modeled fee. "
            "Current paper account resources can include other simulated orders. "
            "No real investments or approved goals were changed.",
            figures=figures,
            details={
                "order_id": order["id"],
                "account_id": account["id"],
                "instrument": order["instrument"],
                "side": order["side"],
                "status": order["status"],
                "decision": order["decision"],
                "simulation_date": order["as_of"],
                "strategy": order["strategy"],
                "fills": fills,
                "fill_count": view["fill_count"],
                "fills_truncated": view["fills_truncated"],
                "fill_figures_shown": min(len(fills), 8),
                "current_account_scope": "Current simulated account; not an order-only balance.",
            },
            warnings=["Local deterministic paper simulator; no external broker connection."]
            + (
                [
                    "Only the first twenty posted fills and eight numeric fill details are shown; "
                    "no total charged fee is inferred."
                ]
                if view["fill_count"] > 8
                else []
            ),
        )

    def investor_memory(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        from kosh.memory_erasure import confirmed_profile_fields

        current = state(ctx)
        latest = current["profiles"][0] if current["profiles"] else None
        if not latest:
            return ToolRead(
                name="get_investor_memory",
                as_of=current["as_of"],
                category="unknown",
                summary="No preferences have been confirmed. "
                "Draft choices do not personalize answers.",
                details={
                    "confirmed_profile": None,
                    "confirmation_state": "unconfirmed-draft",
                    "profile_version": None,
                    "goal_version": ctx.selection.goal_version,
                },
            )
        fields = confirmed_profile_fields(service.store, current["profiles"], ctx.book_id)
        profile = {field: latest["profile"][field] for field in fields}
        approval = next(
            (p for p in current["profiles"] if not p["id"].startswith("erasure_")), None
        )
        erased = latest["id"].startswith("erasure_")
        confirmation = (
            "unresolved-erasure-policy"
            if not fields
            else "partially-confirmed-after-erasure"
            if erased
            else "confirmed"
        )
        choices = [
            f"{profile['depth']} explanations" if "depth" in profile else "",
            f"a focus on {profile['interests']}" if "interests" in profile else "",
            f"contribution intention {profile['contribution']}"
            if "contribution" in profile
            else "",
            f"reserve choice {profile['liquidity']}" if "liquidity" in profile else "",
        ]
        return ToolRead(
            name="get_investor_memory",
            as_of=current["as_of"],
            category="observed_fact",
            summary=(
                "Approved preference provenance is unavailable; no preferences personalize "
                "this answer."
                if not fields
                else (
                    "After memory removal, neutral defaults are not confirmed preferences. "
                    if erased
                    else ""
                )
                + "Confirmed preferences: "
                + "; ".join(choice for choice in choices if choice)
                + ". These intentions do not change investments."
            ),
            details={
                "confirmed_profile": profile,
                "confirmed_fields": fields,
                "confirmation_state": confirmation,
                "profile_version": latest["id"] if latest else None,
                "goal_version": ctx.selection.goal_version,
                "confirmation_date": approval["created_at"] if fields and approval else None,
            },
        )

    def relevant_research(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        if ctx.local_intent == "news_availability":
            status = research.overview(ctx.selection.instrument)
            saved = [
                item
                for item in status["articles"]
                if item["category"] == "news" and item["published"] <= ctx.as_of
            ]
            if not status["supported_instruments"]:
                summary = (
                    "This holding has no verified issuer supported by news."
                    if ctx.selection.instrument
                    else "This portfolio has no holdings with a verified issuer supported by news."
                )
                summary += (
                    " Market brief needs an exact match to a supported listed company. "
                    "A fund name alone cannot identify the companies it holds. "
                    "Check the holding in Sources, under Research."
                )
            elif saved:
                summary = (
                    "Market brief shows saved headlines for verified issuers in this portfolio. "
                    "Select a headline to ask what its publisher reports and what remains unknown."
                )
            elif not status["news_configured"]:
                summary = "Live news is off and there are no saved headlines for these holdings."
            else:
                summary = "There are no saved headlines for these holdings as of the selected date."
            return ToolRead(name="get_portfolio_research", as_of=ctx.as_of, summary=summary)
        article = (
            research.selected_news_metadata(
                ctx.selection.instrument, ctx.as_of, ctx.selection.article_id
            )
            if ctx.selection.article_id
            else None
        )
        if article:
            publication = (
                f"The publisher dates this headline {article.published}. "
                + (
                    "That matches the date of this check. "
                    if article.published == ctx.as_of
                    else "It was published before the date of this check. "
                )
                if ctx.local_intent == "article_publication"
                else ""
            )
            implication = {
                "company-subject": "The headline is about a company in your holdings.",
                "sector-context": "Treat this as sector context for a company in your holdings.",
                "market-context": "The headline describes a broader market development.",
            }.get(
                article.relationship,
                "The provider linked a company in your holdings to this story.",
            )
            return ToolRead(
                name="get_portfolio_research",
                as_of=ctx.as_of,
                category="observed_fact",
                summary=(
                    f"{publication}{implication} Only the headline and publisher metadata "
                    "are available. They cannot establish a company-specific impact or explain "
                    "a price move. "
                    "Open the publisher’s story to check for a concrete change at the company."
                ),
                citations=[
                    SourceSpan(
                        passage_id=f"article:{article.id}",
                        title=article.title,
                        publisher=article.publisher,
                        text="",
                        published=article.published,
                        effective=article.available_at[:10],
                        source_url=article.url,
                        rights=article.rights,
                        content_hash=article.id,
                        locator="Publisher headline metadata",
                    )
                ],
                details={"relationship": article.relationship},
            )
        spans = research.source_spans(ctx.selection.instrument, ctx.as_of, ctx.selection.article_id)
        return ToolRead(
            name="get_portfolio_research",
            as_of=ctx.as_of,
            category="observed_fact"
            if any(s.locator == "SEC filing metadata" for s in spans)
            else "education",
            summary="Retrieved references and issuer filing metadata are scoped to supported "
            "holdings and confirmed interests. Each edition identifies its publication and "
            "availability date; relevance does not establish price causation.",
            citations=spans,
            details={
                "relevance": [
                    a.model_dump()
                    for a in research.relevant(ctx.selection.instrument)
                    if "article:" + a.id in {span.passage_id for span in spans}
                ]
            },
        )

    def selected_activity(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        records = [
            a
            for a in current["activity"]
            if not ctx.selection.selected_date or a["date"] == ctx.selection.selected_date
        ]
        return ToolRead(
            name="get_activity",
            as_of=current["as_of"],
            category="observed_fact",
            summary="Recorded external flows and their dates are not account returns.",
            figures=[
                ToolFigure(
                    ref=f"activity:{i}",
                    label=f"{a['kind']} on {a['date']}",
                    value=a["amount"],
                    unit="INR",
                    as_of=a["date"],
                    category="observed_fact",
                    status="supported",
                    sources=["accepted-source-activity"],
                )
                for i, a in enumerate(records[:20])
            ],
            details={"records": records[:20]},
            warnings=["No recorded activity for this selection."] if not records else [],
        )

    def recommended_actions(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        state(ctx)
        actions = action_snapshot(service)
        selected = [a for a in actions.actions if a.id == ctx.selection.action_id]
        if ctx.selection.action_id and not selected:
            raise DomainError("The action is stale or outside this book.")
        return ToolRead(
            name="get_recommended_actions",
            as_of=ctx.as_of,
            summary=(
                selected[0].title + ". " + selected[0].observation + " " + selected[0].limitation
            )
            if selected
            else "Evidence-backed review tasks, not trading instructions.",
            details={
                "actions": [a.model_dump() for a in (selected or actions.actions)],
                "evidence_version": actions.evidence_version,
            },
        )

    def compare_contribution(args: dict[str, Any], ctx: ToolContext) -> ToolRead:
        current = state(ctx)
        confirmed = Plan.model_validate(current["plan"])
        captured = current.get("assistant_scenario") if args["baseline"] == "captured" else None
        if (
            captured
            and re.search(r"\b(?:saved|confirmed) plan\b", ctx.question, re.I)
            and (not re.search(r"\b(?:draft|unsaved)\b", ctx.question, re.I))
        ):
            raise DomainError("Use the confirmed plan for the comparison you requested.")
        if not current["active_goal"] or (args["baseline"] == "captured" and not captured):
            raise DomainError("Choose the confirmed goal or share a current goal draft.")
        base = Plan.model_validate(captured["plan"]) if captured else confirmed
        change = decimal(args["monthly_delta"])
        explicit_changes = set()
        for match in re.finditer(
            r"\b(add(?:ing|ed)?|increas(?:e|ing)|rais(?:e|ing)|"
            r"reduc(?:e|ing)|decreas(?:e|ing)|cut(?:ting)?|contribut(?:e|ing|ed))\b"
            r"(?:[^.!?\d₹]{0,35}?\bby)?\s*"
            r"(?:₹\s*|INR\s+|Rs\.?\s+)?([\d,]+(?:\.\d{1,2})?)\s*(k\b)?"
            r"(?:\s+(more|less)\b)?",
            ctx.question,
            re.I,
        ):
            verb = match[1].lower()
            relative = (match[4] or "").lower()
            if verb.startswith("contribut") and not relative:
                continue
            value = decimal(match[2].replace(",", ""))
            negative = relative == "less" or verb.startswith(("reduc", "decreas", "cut"))
            direction = -1 if negative else 1
            explicit_changes.add(value * direction * (1000 if match[3] else 1))
        if change not in explicit_changes and change != contribution_increase(ctx.question):
            raise DomainError(
                "Specify the amount to add or subtract from your monthly contribution."
            )
        monthly = decimal(base.monthly) + change
        if not change or abs(change) > 1_000_000 or monthly < 0:
            raise DomainError("Choose a nonzero change that leaves a valid monthly contribution.")
        base_result = (
            captured["result"] if captured else service.scenario(base, {}, expected_state=current)
        )
        alternative = service.scenario(
            base.model_copy(update={"monthly": money(monthly)}), {}, expected_state=current
        )
        at = ctx.selection.selected_date or base.target_date
        amounts = [
            next((p["scenario"] for p in result["points"] if p["date"] == at), None)
            for result in (base_result, alternative)
        ]
        first, second = amounts
        if not isinstance(first, str) or not isinstance(second, str):
            raise DomainError("Both contributions need a calculated value on the selected date.")
        identity = hashlib.sha256(
            encode(
                [ctx.book_id, current["setup"]["revision"], base.model_dump(), at, str(change)]
            ).encode()
        ).hexdigest()[:24]
        date = current["as_of"]
        left, right = decimal(first), decimal(second)
        baseline = "Captured draft" if captured else "Saved plan"
        values = [
            ("base_monthly", f"{baseline} monthly contribution", base.monthly, "INR"),
            ("new_monthly", "Hypothetical monthly contribution", money(monthly), "INR"),
            ("base_value", f"{baseline} projection on {at}", money(left), "INR"),
            ("new_value", f"Hypothetical projection on {at}", money(right), "INR"),
            ("difference", f"Projection difference on {at}", money(right - left), "INR"),
            ("growth", "Assumed annual growth", base.annual_return, "%"),
            ("target", f"Goal target on {base.target_date}", base.target, "INR"),
        ]
        for key, label, result in (
            ("base_gap", baseline, base_result),
            ("new_gap", "Hypothetical", alternative),
        ):
            if isinstance(result["gap"], str):
                values.append(
                    (
                        key,
                        f"{label} projected shortfall on {base.target_date}",
                        result["gap"],
                        "INR",
                    )
                )
        current["_comparison"] = {
            "id": identity,
            "plan": {**base.model_dump(), "monthly": money(monthly)},
            "basis": base.model_dump() if captured else None,
            "result": {
                **alternative,
                "saved_path": base_result["points"],
                "saved_gap": base_result["gap"],
            },
        }
        return ToolRead(
            name="compare_contribution",
            as_of=date,
            category="scenario_assumption",
            summary=(
                "The baseline is the captured draft. "
                if captured
                else "The baseline is the confirmed plan. "
            )
            + "Only contributions changed. Both use the same date. No change was saved.",
            figures=[
                number(
                    f"comparison:{identity}:{key}",
                    label,
                    value,
                    date,
                    identity,
                    unit,
                    stale=bool(alternative["warnings"]),
                )
                for key, label, value, unit in values
            ],
        )

    tools = [
        ReadTool(name, description, EmptyRead, handler, default)
        for name, description, handler, default in [
            ("inspect_coverage", "Inspect dated coverage and missing history.", coverage, True),
            ("get_holdings", "Read selected observed holding or portfolio.", holdings, True),
            ("get_goal", "Read the confirmed fixed-date goal and calculations.", goal, True),
            (
                "get_activity",
                "Read recorded flows for the selected date.",
                selected_activity,
                False,
            ),
            (
                "get_portfolio_research",
                "Read relevant reviewed public references.",
                relevant_research,
                False,
            ),
            (
                "get_investor_memory",
                "Read confirmed preferences and their versions.",
                investor_memory,
                True,
            ),
            (
                "get_experiment",
                "Read a selected frozen experiment; no run action.",
                experiment,
                False,
            ),
            ("get_scenario", "Read a selected saved proposal.", scenario, False),
            (
                "get_recommended_actions",
                "Read evidence-backed review tasks and limitations.",
                recommended_actions,
                False,
            ),
            (
                "get_paper_risk",
                "Read a selected simulated risk decision; cannot submit.",
                paper_risk,
                False,
            ),
        ]
    ]

    tools.append(
        ReadTool(
            "run_strategy_comparison",
            "Run the fixed fictional Studio comparison.",
            EmptyRead,
            simulate,
            required_intent="strategy_sample",
        )
    )

    if iq:
        tools.append(
            ReadTool(
                "compare_contribution",
                "Compare a signed INR monthly contribution change with the scoped plan or draft.",
                ContributionRead,
                compare_contribution,
            )
        )

    def progress(state: str) -> None:
        if (snapshots.get() or {}).get("_job_digest") and not state.startswith(
            ("reading", "tool_")
        ):
            jobs.transition(
                ACTIVE_RESERVATION.get() or "", "context_loaded" if state == "pacing" else state
            )
        notify = activity.get()
        if notify:
            notify(state)

    def runtime_for(book_id: str) -> AssistantRuntime:
        if book_id not in runtimes:
            runtimes[book_id] = AssistantRuntime(
                book_id=book_id,
                tools=tools,
                retrieve=library_retriever(library),
                load_answer=load,
                save_answer=save,
                provider=provider,
                history_eligible=history_eligible,
                runtime_status=status,
                local_guide=local_guide,
                progress=progress,
                budget=Budget(
                    usd=settings.turn_usd,
                    seconds=IQ_INTERACTIVE_SECONDS if interactive else 140 if iq else 45,
                )
                if settings
                else None,
                model_first=bool(iq),
            )
        return runtimes[book_id]

    @router.post("/education")
    def education() -> dict[str, str]:
        seed_education(library)
        return {
            "status": "installed",
            "rights": "CC0",
            "kind": "Kosh original educational reference",
        }

    @router.get("/answers", response_model=list[AssistantAnswer])
    def answers(limit: int = 50, before: str | None = None) -> list[AssistantAnswer]:
        if not 1 <= limit <= 250:
            raise DomainError("History limit must be between 1 and 250 answers.")
        with closing(service.store.connect()) as db:
            book = service.setup(db).book_id
            if before is not None:
                row = db.execute(
                    "SELECT rowid FROM companion_answers WHERE id=? "
                    "AND json_extract(payload, '$.book_id')=?",
                    (before, book),
                ).fetchone()
                if not row:
                    raise DomainError("That history page is no longer available. Reload history.")
                return [
                    stored_answer(r[0])
                    for r in db.execute(
                        "SELECT payload FROM companion_answers WHERE rowid < ? "
                        "AND json_extract(payload, '$.book_id')=? ORDER BY rowid DESC LIMIT ?",
                        (row[0], book, limit),
                    )
                ]
            return [
                stored_answer(r[0])
                for r in db.execute(
                    "SELECT payload FROM companion_answers "
                    "WHERE json_extract(payload, '$.book_id')=? "
                    "ORDER BY rowid DESC LIMIT ?",
                    (book, limit),
                )
            ]

    @router.get("/conversation-titles")
    def conversation_titles() -> dict[str, str]:
        with closing(service.store.connect()) as db:
            return dict(
                db.execute(
                    "SELECT conversation_id, title FROM conversation_titles WHERE book_id=?",
                    (service.setup(db).book_id,),
                ).fetchall()
            )

    @router.post("/answers/{conversation_id}/rename")
    def rename_conversation(conversation_id: str, payload: RenameConversation) -> dict[str, str]:
        title = " ".join(payload.title.split())
        if not title:
            raise DomainError("Enter a title for this conversation.")
        with service.store.transaction() as db:
            if payload.book_id != service.setup(db).book_id:
                raise DomainError("The conversation belongs to another local book.")
            exists = db.execute(
                "SELECT 1 FROM companion_answers "
                "WHERE json_extract(payload, '$.conversation_id')=? "
                "AND json_extract(payload, '$.book_id')=? LIMIT 1",
                (conversation_id, payload.book_id),
            ).fetchone()
            if not exists:
                raise DomainError("This conversation is no longer available in this book.")
            db.execute(
                "INSERT INTO conversation_titles (book_id, conversation_id, title) VALUES (?,?,?) "
                "ON CONFLICT(book_id, conversation_id) DO UPDATE SET title=excluded.title",
                (payload.book_id, conversation_id, title),
            )
        return {"title": title}

    @router.post("/answers/{conversation_id}/delete")
    async def delete_conversation(conversation_id: str, payload: CancelQuestion) -> dict[str, bool]:
        with service.store.transaction() as db:
            if payload.book_id != service.setup(db).book_id:
                raise DomainError("The conversation belongs to another local book.")
            runtime = runtimes.get(payload.book_id)
            if runtime and runtime.running:
                raise DomainError("Wait for Kosh to finish before deleting a conversation.")
            exists = db.execute(
                "SELECT 1 FROM companion_answers "
                "WHERE json_extract(payload, '$.conversation_id')=? "
                "AND json_extract(payload, '$.book_id')=? LIMIT 1",
                (conversation_id, payload.book_id),
            ).fetchone()
        if exists:
            record_erasure(
                service.store,
                {
                    "id": uuid4().hex,
                    "book_id": payload.book_id,
                    "created_at": now(),
                    "fields": [],
                    "conversations": False,
                    "conversation_id": conversation_id,
                },
            )
        return {"deleted": True}

    @router.get(
        "/ask/{request_id}/result", response_model=AskEvent, response_model_exclude_unset=True
    )
    def recover(request_id: str, book_id: str) -> AskEvent:
        with closing(service.store.connect()) as db:
            row = db.execute(
                "SELECT a.payload FROM companion_answers a JOIN companion_setup s ON s.id=1 "
                "WHERE a.id=? AND json_extract(a.payload,'$.book_id')=? "
                "AND json_extract(s.payload,'$.book_id')=? "
                "AND json_extract(a.payload,'$.book_revision')="
                "json_extract(s.payload,'$.revision')",
                (request_id, book_id, book_id),
            ).fetchone()
        if not row:
            raise DomainError("There is no completed reply for this request in this book.")
        saved = stored_answer(row[0])
        if not saved.request_digest or not history_eligible(saved):
            raise DomainError("This earlier reply is available only in conversation history.")
        return AskEvent(
            version=1,
            book_id=book_id,
            thread_id=saved.conversation_id,
            request_id=request_id,
            seq=1,
            revision=saved.book_revision or 0,
            at=saved.created_at,
            type="cancelled" if saved.mode == "cancelled" else "completed",
            result=saved,
        )

    @router.post(
        "/ask",
        response_model=AssistantAnswer,
        responses={
            200: {
                "description": (
                    "One JSON answer or newline-delimited activity followed by a terminal record."
                ),
                "content": {STREAM_TYPE: {"schema": {"$ref": "#/components/schemas/AskEvent"}}},
            }
        },
    )
    async def ask_route(
        payload: AssistantRequest, request: Request
    ) -> AssistantAnswer | StreamingResponse:
        if connections.keeps_local():
            # The page also holds this back. Checking here covers other tabs and older pages.
            payload = payload.model_copy(
                update={"use_model": False, "consent": False, "ask_model": False}
            )
        if not any(
            item.strip() == STREAM_TYPE for item in request.headers.get("accept", "").split(",")
        ):
            return await ask(payload)
        revision = book_scope(payload)["setup"]["revision"]
        parent = load(payload.parent_answer_id) if payload.parent_answer_id else None
        thread = payload.conversation_id or (
            parent.conversation_id
            if parent and parent.book_id == payload.book_id
            else payload.request_id
        )

        async def events() -> AsyncIterator[str]:
            queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=64)
            sequence = 0
            last_activity = ""
            tool_number = 0

            def emit(kind: str, **fields: Any) -> None:
                nonlocal sequence
                # Keep room for cards, requests to the interface and the closing records.
                if sequence >= 50 and kind not in {
                    "card",
                    "intent",
                    "validated",
                    "message_ready",
                    "failed",
                    "completed",
                    "cancelled",
                }:
                    return
                sequence += 1
                event = AskEvent.model_validate(
                    {
                        "version": 1,
                        "book_id": payload.book_id,
                        "request_id": payload.request_id,
                        "thread_id": thread,
                        "revision": revision,
                        "seq": sequence,
                        "at": now(),
                        "type": kind,
                        **fields,
                    }
                )
                queue.put_nowait(event.model_dump_json(exclude_unset=True) + "\n")

            def notify(state: str) -> None:
                nonlocal last_activity, tool_number
                if state.startswith(("reading:", "tool_completed:", "tool_failed:")):
                    event, tool, *reference = state.split(":")
                    if event == "reading":
                        tool_number += 1
                        if state not in ACTIVITY:
                            state = "reading"
                    emit(
                        "tool_started" if event == "reading" else event,
                        tool_id=f"{payload.request_id}.{tool_number}",
                        tool=tool,
                        **({"result_digest": reference[0]} if reference else {}),
                    )
                if state in ACTIVITY and state != last_activity:
                    last_activity = state
                    stage, label = ACTIVITY[state]
                    emit("activity", stage=stage, label=label)

            async def produce() -> None:
                token = activity.set(notify)
                try:
                    result = await ask(payload, stream_revision=revision)
                    if result.mode != "cancelled":
                        # The answer is stored by now, so nothing acts on a cancelled turn.
                        if result.agent:
                            for card in result.agent.cards:
                                emit("card", card=card.model_dump(mode="json"))
                            for wanted in result.agent.intents:
                                emit("intent", intent=wanted.model_dump(mode="json"))
                        emit("validated", stage="validation")
                        emit(
                            "message_ready",
                            part_ids=[f"{result.id}.{i}" for i in range(len(result.blocks))],
                        )
                    emit(
                        "cancelled" if result.mode == "cancelled" else "completed",
                        thread_id=result.conversation_id,
                        result=result.model_dump(mode="json"),
                    )
                except asyncio.CancelledError:
                    emit("cancelled")
                except DomainError as exc:
                    emit("failed", error=str(exc))
                except Exception:
                    emit("failed", error="Kosh could not finish this answer. Try again.")
                finally:
                    activity.reset(token)
                    queue.put_nowait(None)

            emit("accepted")
            # A brief transport disconnect should not discard a valid answer already in flight.
            task = asyncio.create_task(produce())
            streams.add(task)
            task.add_done_callback(streams.discard)
            while (line := await queue.get()) is not None:
                yield line

        return StreamingResponse(events(), media_type=STREAM_TYPE)

    def cached_reply(key: str, payload: AssistantRequest) -> AssistantAnswer | None:
        with closing(service.store.connect()) as db:
            cached = db.execute(
                "SELECT answer_id FROM explanation_cache WHERE key=?", (key,)
            ).fetchone()
        if cached:
            previous = load(cached[0])
            if previous and previous.book_id == payload.book_id and history_eligible(previous):
                return save(
                    previous.model_copy(
                        update={
                            "id": payload.request_id,
                            "created_at": now(),
                            "conversation_id": payload.conversation_id
                            or (
                                previous.conversation_id
                                if payload.parent_answer_id
                                else payload.request_id
                            ),
                            "cache_hit": True,
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "estimated_cost_usd": "0",
                            "elapsed_ms": 0,
                            "label": previous.label + " · cached; no new provider request",
                        }
                    )
                )
        return None

    def remember_reply(key: str, answer: AssistantAnswer, current: dict[str, Any]) -> None:
        with service.store.transaction() as db:
            # A removal or an erasure may have committed since save().
            if (
                "_library_hash" not in current
                or current["_library_hash"] == library.snapshot_hash()
            ):
                db.execute(
                    "INSERT OR REPLACE INTO explanation_cache "
                    "SELECT ?, id, ? FROM companion_answers WHERE id=? "
                    "AND json_extract(payload, '$.request_digest')=?",
                    (key, now(), answer.id, current["_request_digest"]),
                )

    def ai_routing(value: ModelStatus, payload: AssistantRequest) -> Routing:
        """Why an open question can or cannot go to a hosted model."""
        if value == "ready":
            return "hosted" if payload.use_model and payload.consent else "ai_needs_consent"
        if value == "quota_exhausted":
            return "ai_quota"
        if value in {"not_configured", "missing_key", "provider_off", "generation_disabled"}:
            return "ai_off"
        return "ai_unavailable"

    def toolbox_for(payload: AssistantRequest, scope: dict[str, Any]) -> tuple[Toolbox, Snapshot]:
        """The capabilities for one question, tied to the book as it was when it was asked."""
        assert payload.workspace is not None
        bound, paper = Snapshot(scope), PaperService(service.store)

        def with_book[T](read: Callable[[sqlite3.Connection], T]) -> T:
            with closing(service.store.connect()) as db:
                return read(db)

        def load_state() -> dict[str, Any]:
            current = service.state(assistant=True)
            if current["setup"]["revision"] != scope["setup"]["revision"]:
                raise DomainError("This book changed. Refresh before asking again.")
            private = {key: value for key, value in scope.items() if key.startswith("_")}
            bound.state = {**current, **private}
            return current

        return Toolbox(
            turn_id=payload.request_id,
            revision=scope["setup"]["revision"],
            as_of=payload.as_of,
            workspace=payload.workspace,
            load_state=load_state,
            list_tests=lambda: with_book(service.runs),
            load_test=lambda run: with_book(lambda db: service.run(db, run)),
            list_practice=lambda: practice_accounts(paper),
            check_practice=lambda account, instrument, side, units: order_check(
                *paper.check(account, instrument, side, units), instrument, side, units
            ),
            report=progress,
        ), bound

    def planner_for(
        question: str, toolbox: Toolbox, parent: AssistantAnswer | None, scope: dict[str, Any]
    ) -> Planner:
        earlier = parent.agent if parent else None
        return Planner(
            question,
            toolbox,
            depth=scope["_depth"],
            focus=earlier.focus if earlier else None,
            scenario=earlier.scenario if earlier else None,
            asked_on=earlier.route if earlier else None,
            explained=earlier.explained if earlier else (),
            last=earlier.frame if earlier else None,
            tried=earlier.tried if earlier else (),
            ways=earlier.ways if earlier else (),
        )

    def converse(
        payload: AssistantRequest,
        parent: AssistantAnswer | None,
        scope: dict[str, Any],
        *,
        unless_hosted: bool = False,
        only_if: Callable[[Planner, Reply], bool] | None = None,
    ) -> tuple[AssistantAnswer | None, Planner]:
        """Answer with the local planner. None means another handler should try."""
        assert payload.workspace is not None
        started = time.perf_counter()
        toolbox, bound = toolbox_for(payload, scope)
        earlier = parent.agent if parent else None
        planner = planner_for(payload.question, toolbox, parent, scope)
        reply = planner.respond()
        if reply and only_if and not only_if(planner, reply):
            return None, planner
        if reply is None and unless_hosted:
            # No model will answer this one, so give the closest facts or say what is missing.
            reply = unanswered(
                planner.offers(), payload.workspace, earlier, scope["_ai"], planner.nearest()
            )
        if reply is None:
            return None, planner
        answer = local_answer(
            payload,
            parent,
            toolbox,
            reply,
            depth=planner.depth,
            elapsed_ms=round((time.perf_counter() - started) * 1000),
        )
        if warning := scope.get("_assistant_model_warning"):
            answer.warnings.append(warning)
        token = snapshots.set(bound.state)
        try:
            return save(answer), planner
        finally:
            snapshots.reset(token)

    def document_answer(
        payload: AssistantRequest,
        parent: AssistantAnswer | None,
        scope: dict[str, Any],
        planner: Planner,
        found: Found,
    ) -> AssistantAnswer:
        """Quote a saved document here, with its page. Nothing leaves this computer."""
        toolbox, _ = toolbox_for(payload, scope)
        answer = local_answer(
            payload, parent, toolbox, quoted(found), depth=planner.depth, elapsed_ms=0
        )
        token = snapshots.set(scope)
        try:
            return save(answer.model_copy(update={"citations": [span_of(found.citation)]}))
        finally:
            snapshots.reset(token)

    async def hosted(
        payload: AssistantRequest,
        parent: AssistantAnswer | None,
        scope: dict[str, Any],
        planner: Planner,
        model: GroqFreePlanner,
        started: list[str],
        found: Found | None = None,
    ) -> AssistantAnswer | None:
        """Let the hosted model answer. None means it couldn't, and says why in the scope."""
        assert allowance is not None
        if interactive and (wait := seconds_to_wait()) > IQ_INTERACTIVE_SECONDS - ANSWERING:
            scope["_ai"] = "ai_waiting"
            scope["_assistant_model_warning"] = (
                f"Hosted AI can take its next question in {math.ceil(wait)} seconds."
            )
            return None
        began = time.perf_counter()
        toolbox, bound = toolbox_for(payload, scope)
        jobs.begin(
            payload.request_id,
            payload.book_id,
            payload.question,
            request_digest=scope["_request_digest"],
        )
        started.append(payload.request_id)
        scope["_job_digest"] = scope["_request_digest"]
        try:
            allowance.reserve(payload.request_id, HOSTED_TOKENS)
        except DomainError as refused:
            scope["_assistant_model_warning"] = str(refused)
            return None
        earlier = parent.agent if parent else None
        exchange = Exchange(
            payload.question,
            planner.u,
            toolbox,
            model,
            lambda request: planner_for(request, toolbox, parent, scope).understood(),
            earlier=earlier,
            before=shared_before(parent, planner),
            limits=HOSTED_LIMITS,
            depth=planner.depth,
            reader=planner_for(payload.question, toolbox, parent, scope),
        )
        reservation = ACTIVE_RESERVATION.set(payload.request_id)
        consent = iq_consent.set(True)
        dispatch = MODEL_DISPATCH.set(progress)
        token = snapshots.set(scope)
        try:
            toolbox.state  # noqa: B018 - binds the snapshot every request is checked against
            snapshots.set(bound.state)
            try:
                async with (
                    asyncio.timeout(IQ_INTERACTIVE_SECONDS if interactive else 140),
                    iq_turn_scope(True, HOSTED_LIMITS.writing),
                ):
                    task = asyncio.create_task(
                        explained(payload.question, found, model, HOSTED_LIMITS)
                        if found
                        else exchange.run()
                    )
                    exchanges[payload.request_id] = task
                    outcome = await task
            except asyncio.CancelledError:
                if not jobs.cancelled(payload.request_id, book=payload.book_id):
                    raise
                stopped = Reply("hosted", [block("limitation", "Stopped before an answer.")])
                answer = local_answer(
                    payload, parent, toolbox, stopped, depth=planner.depth, elapsed_ms=0
                )
                return save(answer.model_copy(update={"mode": "cancelled"}))
            finally:
                exchanges.pop(payload.request_id, None)
                allowance.finish(payload.request_id)
            if outcome.failure:
                # Say why in the person's words when the provider itself is what stopped.
                outcome.failure = unavailable_reason(await status()) or outcome.failure
                if not outcome.blocks:
                    if outcome.unconfirmed:
                        scope["_ai"] = "ai_unconfirmed"  # the reply says why
                    else:
                        scope["_assistant_model_warning"] = outcome.failure
                    return None
            progress("validating")
            # Its own words are about what it was asked, not about the page behind the chat.
            reply = (quoted(found) if found else outcome.reply) or Reply(
                "hosted",
                [],
                focus=Focus(
                    kind="open",
                    instruments=earlier.focus.instruments if earlier and earlier.focus else [],
                )
                if not outcome.ways
                else Focus(kind="goal", route="scenario", element="explore.goal"),
                ways=outcome.ways,
            )
            reply = replace(
                reply,
                blocks=outcome.blocks,
                routing="hosted" if outcome.written else reply.routing,
            )
            answer = local_answer(
                payload,
                parent,
                toolbox,
                reply,
                depth=planner.depth,
                elapsed_ms=round((time.perf_counter() - began) * 1000),
            )
            assert answer.agent is not None
            answer = answer.model_copy(
                update={
                    "agent": answer.agent.model_copy(update={"read_as": outcome.read_as}),
                    "citations": [span_of(found.citation)] if found else [],
                    "mode": "model" if outcome.written else answer.mode,
                    "warnings": [outcome.failure] if outcome.failure else [],
                    "model": model.model,
                    "actual_model": outcome.model,
                    "provider": model.provider_name,
                    "input_tokens": outcome.input_tokens,
                    "output_tokens": outcome.output_tokens,
                    "estimated_cost_usd": str(outcome.cost),
                }
            )
            logger.info(
                "hosted_turn id=%s model=%s tools=%s written=%s tokens=%s elapsed_ms=%s",
                payload.request_id,
                outcome.model or "none",
                ",".join(call.name for call in toolbox.calls),
                outcome.written,
                outcome.input_tokens + outcome.output_tokens,
                answer.elapsed_ms,
            )
            return save(answer)
        except TimeoutError:
            scope["_assistant_model_warning"] = "The AI took too long, so Kosh stopped waiting."
            return None
        finally:
            snapshots.reset(token)
            MODEL_DISPATCH.reset(dispatch)
            iq_consent.reset(consent)
            ACTIVE_RESERVATION.reset(reservation)

    async def may_converse(payload: AssistantRequest, scope: dict[str, Any]) -> bool:
        """Every condition for sending one question, checked again on the server."""
        if not (iq and payload.use_model and payload.consent and scope["_ai"] == "hosted"):
            return False
        current = service.state(assistant=True)
        return bool(current["sample"]) and (
            payload.confirm_synthetic_cloud_context or session_scope(current)
        )

    async def ask(
        payload: AssistantRequest, *, stream_revision: int | None = None
    ) -> AssistantAnswer:
        """Answer once. A hosted task that ends without a saved answer never stays open."""
        started: list[str] = []
        try:
            return await answer_question(payload, started, stream_revision=stream_revision)
        finally:
            for identity in started:
                jobs.transition(identity, "failed")

    async def answer_question(
        payload: AssistantRequest, started: list[str], *, stream_revision: int | None = None
    ) -> AssistantAnswer:
        notify = activity.get()
        if notify:
            notify("context_loaded")
        scope = book_scope(payload)
        if stream_revision is not None and stream_revision != scope["setup"]["revision"]:
            raise DomainError("The book changed before the question started.")
        scope["_request_digest"] = digest(payload.model_dump())
        previous_answer = load(payload.request_id)
        if previous_answer:
            if (
                not history_eligible(previous_answer)
                or previous_answer.book_id != payload.book_id
                or previous_answer.request_digest != scope["_request_digest"]
                or previous_answer.book_revision != scope["setup"]["revision"]
            ):
                raise DomainError(
                    "The request identity belongs to a different question or context."
                )
            return previous_answer
        stamp = asyncio.get_running_loop().time()
        while early_stops and early_stops[0][2] <= stamp:
            early_stops.popleft()
        if any(
            (book, identity) == (payload.book_id, payload.request_id)
            for book, identity, _ in early_stops
        ):
            raise DomainError("This request was stopped before work began.")
        parent = load(payload.parent_answer_id) if payload.parent_answer_id else None
        if payload.parent_answer_id and (
            not parent
            or parent.book_id != payload.book_id
            or (payload.conversation_id and parent.conversation_id != payload.conversation_id)
            or parent.as_of > payload.as_of
        ):
            raise DomainError("The previous turn is not in this book and conversation.")
        if payload.workspace and payload.tool_names is None:
            scope["_ai"] = ai_routing(await status(), payload)
            subject = local_intent(payload.question, AssistantContext(), None, payload.as_of)
            may_send = subject not in STAYS_HERE and await may_converse(payload, scope)
            found = (
                None
                if subject in STAYS_HERE
                else find(payload.question, payload.as_of, library.documents(), library.search)
                or source_of(payload.question, parent, library.documents())
            )
            # With a model at hand, answer here only what is certain. It reads the rest better.
            only_if = (
                Planner.final
                if may_send and payload.ask_model
                else Planner.sure
                if may_send or found
                else None
            )
            local, planner = converse(payload, parent, scope, only_if=only_if)
            if local:
                return local
            scope["_workspace"] = payload.workspace
            scope["_previous_turn"] = parent.agent if parent else None
            # A document leaves this computer only when the approval names its digest.
            private = found and not (
                iq
                and found.document.content_hash
                in iq[0].shared_documents(iq[1], service.store.directory)
            )
            if found and (private or not may_send):
                return document_answer(payload, parent, scope, planner, found)
            if may_send and isinstance(provider, GroqFreePlanner):
                answer = await hosted(payload, parent, scope, planner, provider, started, found)
                if answer:
                    return answer
                if scope["_ai"] == "hosted":
                    scope["_ai"] = "ai_unavailable"
                if found:
                    return document_answer(payload, parent, scope, planner, found)
            pointed = payload.context and payload.context.model_dump(
                exclude={"screen", "instrument", "chart"}, exclude_none=True
            )
            if subject != "source_search" and subject not in GUIDE_INTENTS and not pointed:
                last, _ = converse(payload, parent, scope, unless_hosted=True)
                if last:
                    return last
            # What follows reads this computer only.
            payload = payload.model_copy(update={"use_model": False, "consent": False})
        detached = explicitly_cleared_context(payload.context)
        selection = payload.context or (parent.context if parent else AssistantContext())
        if detached:
            selection = AssistantContext(
                screen=None if payload.navigation_screen == "ai" else payload.navigation_screen
            )
        if payload.context and selection.scenario_snapshot:
            raise DomainError("A captured exploration is assigned by Kosh. Send current inputs.")
        selection = selection.model_copy(update={"scenario_snapshot": None})
        draft = payload.scenario_draft
        goal_preview = draft is not None and draft.kind == "goal" and selection.chart == "goal-path"
        allowed_draft_scope = (
            selection.screen == "scenario"
            and (
                (selection.chart is None and selection.selected_date is None)
                or (goal_preview and selection.selected_date is not None)
            )
            or (
                selection.screen == "overview"
                and selection.chart == "goal-path"
                and (goal_preview or (payload.scenario_pending and selection.selected_date is None))
            )
        )
        if (draft or payload.scenario_pending) and (
            not payload.context
            or not allowed_draft_scope
            or selection.model_dump(exclude={"screen", "chart", "selected_date"}, exclude_none=True)
            or (draft and payload.scenario_pending)
        ):
            raise DomainError("Choose one current goal preview or exploration.")
        intent = local_intent(payload.question, selection, parent, payload.as_of, detached=detached)
        # The question's own subject wins over whatever an earlier topic left selected.
        new_subject = (
            changes_subject(payload.question, selection)
            if intent is None and payload.tool_names is None
            else None
        )
        if new_subject:
            # A selection from another book is refused even when the question replaces it.
            require_owned(
                selection,
                service.state(
                    assistant=True,
                    run_id=selection.experiment_id,
                    scenario_id=selection.scenario_id,
                ),
            )
            selection, draft = AssistantContext(screen=selection.screen), None
            payload = payload.model_copy(
                update={"context": selection, "scenario_draft": None, "scenario_pending": None}
            )
            intent = local_intent(payload.question, AssistantContext(), None, payload.as_of)
        elif (
            intent == "context_followup_unknown"
            and explanation_request(payload.question) == "simple"
            and parent
            and parent.as_of == payload.as_of
            and not detached
            and not draft
            and not payload.scenario_pending
            and not (iq and payload.use_model and payload.consent)
        ):
            # Without a model, restate the previous answer from the same checked read.
            plain = plain_replay(parent, selection)
            if plain:
                intent = plain
                selection = parent.context.model_copy(update={"scenario_snapshot": None})
        if (
            intent == "source_search"
            or model_identity_question(payload.question)
            or (
                intent in GUIDE_INTENTS
                and (not payload.tool_names or intent != "order_unavailable")
                and not (intent == "education_sip" and iq and payload.use_model and payload.consent)
            )
        ):
            clean = payload.model_copy(
                update={
                    "context": AssistantContext(screen=selection.screen),
                    "tool_names": None,
                    "use_model": False,
                    "consent": False,
                    "scenario_draft": None,
                    "scenario_pending": None,
                }
            )
            token = snapshots.set(scope)
            try:
                if intent == "source_search":
                    scope["_library_hash"] = library.snapshot_hash()
                    key = digest(
                        [
                            VERSION,
                            "excerpts",
                            scope["setup"],
                            scope["_library_hash"],
                            clean.model_dump(exclude={"request_id"}),
                        ]
                    )
                    cached_answer = cached_reply(key, clean)
                    if cached_answer:
                        return cached_answer
                answer = await runtime_for(payload.book_id).ask(
                    clean, detached=detached, resolved_intent=intent
                )
                if intent == "source_search" and answer.mode == "deterministic":
                    remember_reply(key, answer, scope)
                return answer
            finally:
                snapshots.reset(token)
        if intent == "strategy_sample" and not payload.tool_names:
            selection = AssistantContext(
                screen="lab", chart="strategy", strategy_family="sma", strategy_view="equity"
            )
            draft = None
            payload = payload.model_copy(update={"use_model": False, "consent": False})
        elif (
            intent in {"strategy_simple", "strategy_followup", "strategy_cost_comparison"}
            and parent
            and parent.context.experiment_id
            and (intent != "strategy_cost_comparison" or not selection.experiment_id)
        ):
            earlier = parent.context
            changed = selection.experiment_id is not None and (
                selection.experiment_id != earlier.experiment_id
                or selection.strategy_family not in {None, earlier.strategy_family}
                or selection.selected_date != earlier.selected_date
            )
            if (
                detached
                or changed
                or not isinstance(parent.view, StrategyView)
                or not valid_view(parent)
            ):
                intent = "context_followup_unknown"
                selection = AssistantContext(screen=selection.screen)
            elif parent.book_revision != scope["setup"]["revision"]:
                raise DomainError("The book changed. Reopen the experiment in Strategy Studio.")
            else:
                if not selection.experiment_id:
                    selection = earlier
                draft = None
        current = service.state(
            assistant=True, run_id=selection.experiment_id, scenario_id=selection.scenario_id
        )
        for shared in SHARED:
            if shared in scope:
                current[shared] = scope[shared]
        if intent == "strategy_sample" and not current["sample"]:
            intent = "strategy_review"
        if current["setup"]["book_id"] != payload.book_id or (
            current["setup"]["revision"] != scope["setup"]["revision"]
        ):
            raise DomainError("This book changed. Refresh before asking again.")
        if intent == "scenario_gap":
            # Recalculate an attached preview. Only an unmodified follow-up can reuse a result.
            if (
                not parent
                or not isinstance(parent.view, GoalView)
                or not valid_view(parent)
                or parent.book_revision != current["setup"]["revision"]
                or parent.as_of != payload.as_of
                or parent.as_of != current["as_of"]
                or parent.view.goal_id != (current["active_goal"] or {}).get("id")
                or selection.goal_id not in {None, parent.view.goal_id}
                or payload.scenario_pending
                or (draft and draft.kind != "goal")
                or (
                    not draft
                    and selection.selected_date not in {None, parent.context.selected_date}
                )
            ):
                raise DomainError("The goal changed. Review your current comparison in Explore.")
            if not draft:
                # Contribution tool refs stay short on the wire. The checked component
                # hash binds the complete alternative and its baseline to this snapshot.
                previous = parent.view
                if len(previous.result_id) != 64:
                    previous = previous.model_copy(update={"result_id": previous.component_id})
                current["_gap_view"] = previous
                current["_gap_stale"] = any(
                    f.status == "stale" for t in parent.tools for f in t.figures
                )
                selection = AssistantContext(
                    screen=selection.screen, scenario_snapshot=previous.result_id
                )
        # A demonstration is a transient plan. Recalculate it and verify its original fingerprint.
        if (
            intent in {"scenario_simple", "scenario_followup", "scenario_change"}
            and not detached
            and not payload.scenario_pending
            and parent
            and isinstance(parent.view, GoalView)
            and parent.context.scenario_snapshot == parent.view.result_id
            and selection.scenario_id is None
            and selection.selected_date in {None, parent.context.selected_date}
            and draft is None
        ):
            if (
                parent.book_revision != current["setup"]["revision"]
                or parent.as_of != payload.as_of
            ):
                raise DomainError("The book changed. Review this comparison again in Explore.")
            draft = ScenarioRequest(
                base_revision=parent.book_revision,
                plan=Plan.model_validate(
                    {
                        **current["plan"],
                        "monthly": parent.view.monthly,
                        "annual_return": parent.view.annual_return,
                        "target_date": parent.view.points[-1].date,
                    }
                ),
            )
            selection = parent.context.model_copy(update={"scenario_snapshot": None})
        if intent == "scenario_example":
            if draft and (draft.kind == "allocation" or draft.plan.model_dump() != current["plan"]):
                intent = "scenario_comparison"
            elif current["sample"] and current["active_goal"] and not payload.scenario_pending:
                intent = "scenario_contribution"
                current["_contribution_example"] = True
            else:
                intent = "explore"
                draft = None
                selection = AssistantContext(screen="scenario")
            payload = payload.model_copy(
                update={"tool_names": None, "use_model": False, "consent": False}
            )
        if intent in {"capabilities", "product_help", "context_followup_unknown"}:
            payload = payload.model_copy(update={"tool_names": None})
        elif payload.tool_names is not None:
            intent = None
        if (
            draft
            and payload.tool_names == ["get_scenario"]
            and re.search(r"\bcompare\b.*\b(?:saved|confirmed) plan\b", payload.question, re.I)
        ):
            intent = "scenario_comparison"
        selected_subject = refers_to_selection(payload.question)
        topic = asks_about_finances(payload.question) or selected_subject
        scenario_subject = selected_subject or bool(
            re.search(r"\b(?:draft|scenario|exploration|assumption|path)\b", payload.question, re.I)
        )
        if (
            draft
            and not scenario_subject
            and not (intent and intent.startswith("scenario_"))
            and not payload.tool_names
        ):
            draft = None
            selection = AssistantContext(screen=selection.screen)
        if intent == "context_followup_unknown":
            draft = None
            selection = AssistantContext(screen=selection.screen)
        iq_context = (
            (
                selection.screen in {None, "overview", "scenario"}
                or (not topic and selection.screen != "journal")
            )
            and not selection.article_id
            and not selection.paper_order_id
            and not selection.experiment_id
            and (not payload.scenario_pending or not topic)
            and (not draft or draft.kind == "goal")
        )
        if (
            iq
            and iq_context
            and payload.use_model
            and payload.consent
            and not payload.confirm_synthetic_cloud_context
        ):
            if not session_scope(current):
                raise DomainError(
                    "Live AI is no longer authorized for this book or data scope. "
                    "Select local help or check the model status."
                )
            effective = await status()
            if effective == "ready":
                payload = payload.model_copy(update={"confirm_synthetic_cloud_context": True})
            else:
                current["_assistant_model_warning"] = unavailable_reason(effective)
                payload = payload.model_copy(update={"use_model": False, "consent": False})
        iq_turn = bool(
            iq
            and payload.use_model
            and payload.consent
            and payload.confirm_synthetic_cloud_context
            and current["sample"]
            and iq_context
            and (
                intent != "scenario_contribution"
                or (
                    current["active_goal"]
                    and not selection.scenario_id
                    and not (
                        parent
                        and parent.context.scenario_snapshot
                        and not draft
                        and (payload.context is None or selection.screen == "scenario")
                    )
                )
            )
            and (intent is None or intent in IQ_FINANCIAL_INTENTS or intent == "education_sip")
        )
        if not iq_turn and intent == "scenario_contribution" and current["active_goal"]:
            if (
                selection.scenario_id
                or (draft and draft.kind != "goal")
                or (
                    not draft
                    and parent
                    and parent.context.scenario_snapshot
                    and (payload.context is None or selection.screen == "scenario")
                )
            ):
                raise DomainError(
                    "Open a current goal draft in Explore before changing its contribution. "
                    "To compare with the confirmed plan instead, clear the selected context."
                )
            increase = (
                decimal("5000")
                if current.get("_contribution_example")
                else contribution_increase(payload.question)
            )
            assert increase is not None
            base = (
                draft.plan
                if draft and draft.kind == "goal"
                else Plan.model_validate(current["plan"])
            )
            updated = money(decimal(base.monthly, nonnegative=True) + increase)
            decimal(updated, nonnegative=True)
            draft = ScenarioRequest(
                kind="goal",
                plan=base.model_copy(update={"monthly": updated}),
                base_revision=draft.base_revision if draft else current["setup"]["revision"],
            )
            selection = AssistantContext(
                screen=selection.screen, chart="goal-path", selected_date=selection.selected_date
            )
        elif not iq_turn and intent == "scenario_contribution":
            draft = None
        if (
            not intent
            and selection.article_id
            and research.selected_news_metadata(
                selection.instrument, payload.as_of, selection.article_id
            )
        ):
            payload = payload.model_copy(update={"use_model": False, "consent": False})
        if (
            (not iq_turn and (not needs_model(intent) or draft))
            or (payload.scenario_pending and topic)
            or model_identity_question(payload.question)
            or (iq is not None and not iq_turn)
        ):
            payload = payload.model_copy(update={"use_model": False, "consent": False})
        if intent in JOURNEY_INTENTS or intent in {
            "portfolio_allocation",
            "portfolio_exposure",
            "portfolio_priority",
            "portfolio_value",
            "portfolio_performance",
            "portfolio_profit",
            "portfolio_cash",
            "return_history",
            "education_sip",
            "order_unavailable",
        }:
            selection = AssistantContext(screen=selection.screen)
        elif draft and intent not in {
            "capabilities",
            "product_help",
            "education_concept",
            "explore_comparison",
            "explore_date",
            "context_followup_unknown",
        }:
            if (
                draft.base_revision != current["setup"]["revision"]
                or payload.as_of != current["as_of"]
            ):
                raise DomainError(
                    "The exploration context changed. Refresh and review the current result."
                )
            proposed = draft.plan.model_dump()
            edits = {key: proposed[key] for key in ("monthly", "target_date", "annual_return")}
            plan = current["plan"] | edits
            if proposed != plan or (draft.kind == "goal") != bool(current["active_goal"]):
                raise DomainError("Only Explore assumptions and proposed weights can change here.")
            result = service.scenario(
                Plan.model_validate(plan),
                draft.weights,
                draft.kind,
                compare_saved=True,
                expected_state=current,
            )
            if (
                draft.kind == "goal"
                and (result.get("calculation") or {}).get("scenario_value") is None
                or draft.kind == "allocation"
                and not result["allocation"]
            ):
                raise DomainError("This exploration needs a complete, valid preview.")
            fingerprint = hashlib.sha256(
                encode(
                    {
                        "book": payload.book_id,
                        "revision": draft.base_revision,
                        "as_of": payload.as_of,
                        "plan": plan,
                        "weights": draft.weights,
                        "result": result,
                        **({"screen": selection.screen} if selection.screen != "scenario" else {}),
                        **(
                            {"selected_date": selection.selected_date}
                            if selection.selected_date
                            else {}
                        ),
                    }
                ).encode()
            ).hexdigest()
            if (
                intent in {"scenario_change", "scenario_followup", "scenario_simple"}
                and parent
                and parent.tools
                and (
                    parent.context.scenario_snapshot != fingerprint
                    or parent.context.selected_date != selection.selected_date
                )
            ):
                raise DomainError(
                    "The exploration changed. Ask to compare the current result "
                    "with the saved plan."
                )
            current["assistant_scenario"] = {
                "id": fingerprint,
                "created_at": current["as_of"],
                "result": result,
                "plan": plan,
                "baseline_goal_id": (current["active_goal"] or {}).get("id"),
            }
            selection = selection.model_copy(update={"scenario_snapshot": fingerprint})
        elif draft and selection.selected_date:
            selection = AssistantContext(screen=selection.screen)
        if (
            payload.use_model
            and provider
            and not isinstance(provider, OllamaPlanner)
            and not current["sample"]
        ):
            raise DomainError("Free-model consent currently covers synthetic books only.")
        if (
            payload.use_model
            and isinstance(provider, GroqFreePlanner)
            and not payload.confirm_synthetic_cloud_context
        ):
            raise DomainError(
                "Confirm that the question and context are entirely synthetic before using Groq."
            )
        scenario_basis: dict[str, Any] = next(
            (s for s in current["scenarios"] if s["id"] == selection.scenario_id), {}
        )
        selection = selection.model_copy(
            update={
                "profile_version": current["profiles"][0]["id"] if current["profiles"] else None,
                "source_version": current["portfolio_version"],
                "goal_version": selection.goal_id
                or scenario_basis.get("baseline_goal_id")
                or (current["active_goal"] or {}).get("id"),
            }
        )
        historical_source_only = (
            payload.tool_names == []
            and payload.as_of < current["as_of"]
            and not any(
                selection.model_dump(
                    exclude={"profile_version", "source_version", "goal_version"}
                ).values()
            )
        )
        if historical_source_only:
            selection = selection.model_copy(
                update={"profile_version": None, "source_version": None, "goal_version": None}
            )
        payload = payload.model_copy(update={"context": selection})
        if selection.action_id:
            if selection.action_id not in {a.id for a in action_snapshot(service).actions}:
                raise DomainError("This action is stale or belongs to another book.")
            if not intent and payload.tool_names is None:
                payload = payload.model_copy(
                    update={"tool_names": ["get_recommended_actions", "get_goal"]}
                )
        if not intent and topic and selection.chart == "activity" and payload.tool_names is None:
            payload = payload.model_copy(
                update={"tool_names": ["get_activity", "get_investor_memory"]}
            )
        if (
            not intent
            and payload.tool_names is None
            and (topic or new_subject or gold_etf_research(payload.question))
        ):
            names: list[str] | None = None
            if new_subject and not iq_turn:
                names = [SUBJECT_READS[new_subject]]
            elif gold_etf_research(payload.question) and not selection.article_id:
                names = []
                selection = AssistantContext(screen=selection.screen)
                payload = payload.model_copy(update={"context": selection})
            elif selection.experiment_id:
                names = ["get_experiment"]
            elif selection.scenario_id or selection.scenario_snapshot or payload.scenario_pending:
                names = ["get_scenario"]
            elif selection.paper_order_id or selection.chart == "paper-funding":
                names = ["get_paper_risk"]
            elif selection.article_id:
                names = ["get_portfolio_research"]
            elif selection.goal_id or selection.chart == "goal-path":
                names = (
                    ["get_holdings", "inspect_coverage", "get_goal"]
                    if selection.instrument and not selection.screen and not payload.use_model
                    else ["get_goal"]
                )
            elif selection.screen == "overview" and re.search(
                r"\b(missing|coverage|freshness|stale)\b", payload.question, re.I
            ):
                names = ["inspect_coverage"]
            elif selection.instrument or selection.chart in {"allocation", "cash", "valuation"}:
                names = explanation_reads(payload.question, selection.model_dump()) or [
                    "get_holdings"
                ]
            elif selection.screen == "lab":
                names = ["get_experiment"]
            elif not iq_turn:
                names = explanation_reads(payload.question, selection.model_dump())
                if not names and not payload.use_model:
                    names = None
            if names is None and selection.screen == "scenario" and not payload.use_model:
                names = []
            if names is not None:
                payload = payload.model_copy(update={"tool_names": names})
        if selection.experiment_id:
            view = selection.strategy_view
            if re.search(r"\b(costs?|fees?|commission|slippage)\b", payload.question, re.I):
                view = "costs"
            elif re.search(r"\b(drawdown|draw down|peak.to.trough)\b", payload.question, re.I):
                view = "drawdown"
            if view != selection.strategy_view:
                selection = selection.model_copy(update={"strategy_view": view})
                payload = payload.model_copy(update={"context": selection})
        if not iq_turn and payload.use_model and payload.tool_names is not None:
            names = list(
                dict.fromkeys(
                    [
                        *payload.tool_names,
                        *([] if historical_source_only else ["get_investor_memory"]),
                    ]
                )
            )
            if len(names) > 8:
                raise DomainError("Narrow the read scope to leave room for confirmed memory.")
            payload = payload.model_copy(update={"tool_names": names})
        if selection:
            require_owned(selection, current)
        if selection.experiment_id:
            selected_run = next(r for r in current["runs"] if r["id"] == selection.experiment_id)
            selected_result = selected_run.get("result") or {}
            specification = selected_run.get("specification") or {}
            if intent in {"strategy_simple", "strategy_followup", "strategy_cost_comparison"} and (
                selected_run.get("status") != "completed"
                or specification.get("book_id") != payload.book_id
                or specification.get("book_revision") != current["setup"]["revision"]
            ):
                raise DomainError(
                    "This result is from an earlier book version. Review it in Strategy Studio."
                )
            if (
                payload.use_model
                and isinstance(provider, GroqFreePlanner)
                and (selected_result.get("dataset", {}).get("synthetic") is not True)
            ):
                raise DomainError("Imported strategy results stay local.")
            if selection.selected_date:
                selected_family = selection.strategy_family
                series = selected_result.get("families", {})
                series = {**series, "baseline": selected_result.get("baseline") or {}}
                curves = [series.get(selected_family, {})] if selected_family else series.values()
                if not any(
                    item["date"] == selection.selected_date
                    for curve in curves
                    for item in curve.get("curve", [])
                ):
                    raise DomainError("Select a date in this experiment’s chart.")
        if selection and selection.paper_order_id:
            paper_view = PaperService(service.store).inspection(selection.paper_order_id)
            order = paper_view["order"]
            if book_date(order["created_at"]) > payload.as_of:
                raise DomainError("Paper decision was unavailable at this as-of date.")
            if payload.as_of != paper_view["as_of"]:
                raise DomainError(
                    "Current paper fills and cash cannot be backdated. Select today's date."
                )
            current["selected_paper_order"] = order
            current["selected_paper_view"] = paper_view
        if selection.selected_date and selection.chart == "goal-path":
            selected_scenario = current.get("assistant_scenario") or next(
                (s for s in current["scenarios"] if s["id"] == selection.scenario_id), None
            )
            points = (
                (selected_scenario or {}).get("result") or current.get("goal_status") or {}
            ).get("points", [])
            if not any(p["date"] == selection.selected_date for p in points):
                raise DomainError("The pinned date is outside this path. Select a current point.")
        # Resolved financial reads never consult the document library.
        if intent is None:
            current["_library_hash"] = library.snapshot_hash()
        token = snapshots.set(current)
        reserved = False
        job_started = False
        reservation_token = ACTIVE_RESERVATION.set(payload.request_id)
        try:
            key = hashlib.sha256(
                encode(
                    {
                        "book": payload.book_id,
                        "operation": payload.request_id if intent == "strategy_sample" else None,
                        "revision": current["setup"]["revision"],
                        "portfolio": current["portfolio"],
                        "as_of": payload.as_of,
                        "question": payload.question,
                        "selection": selection.model_dump(),
                        "navigation_screen": payload.navigation_screen,
                        "detached": detached,
                        "parent": payload.parent_answer_id,
                        "conversation": payload.conversation_id,
                        "tools": payload.tool_names,
                        "model": settings.model if settings and payload.use_model else None,
                        "model_digest": settings.digest if settings else None,
                        "model_endpoint": settings.endpoint if settings else None,
                        "model_requested": payload.use_model,
                        "synthetic_confirmed": payload.confirm_synthetic_cloud_context,
                        "consent": payload.consent,
                        "library": current.get("_library_hash"),
                        "articles": [a.id for a in research.relevant(selection.instrument)]
                        if selection.article_id
                        or intent in {"article_publication", "news_availability"}
                        or "get_portfolio_research" in (payload.tool_names or [])
                        else [],
                        "runs": [(r["id"], r["status"]) for r in current["runs"]],
                        "paper": current.get("selected_paper_view"),
                        "runtime": VERSION,
                        **({"iq": IQ_RUNTIME_VERSION} if iq_turn else {}),
                    }
                ).encode()
            ).hexdigest()
            cached_answer = cached_reply(key, payload)
            if cached_answer:
                return cached_answer
            if payload.use_model and payload.consent and allowance and not load(payload.request_id):
                jobs.begin(
                    payload.request_id,
                    payload.book_id,
                    payload.question,
                    request_digest=current["_request_digest"],
                )
                current["_job_digest"] = current["_request_digest"]
                job_started = True
                jobs.transition(payload.request_id, "context_loaded")
                tokens = 46000
                if isinstance(provider, OllamaPlanner):
                    needed = explanation_reads(payload.question, selection.model_dump())
                    one_call = needed is not None and set(needed) <= set(payload.tool_names or [])
                    tokens = CONTEXT_TOKENS * (1 if one_call else Budget().model_steps)
                try:
                    allowance.reserve(payload.request_id, tokens)
                    reserved = True
                except DomainError as exc:
                    if not str(exc).startswith("Daily model allowance is exhausted."):
                        raise
                    current["_assistant_model_warning"] = (
                        "Today's model allowance is used up. This answer uses local records."
                    )
                    payload = payload.model_copy(update={"use_model": False, "consent": False})
            iq_token = iq_consent.set(
                payload.use_model
                and payload.consent
                and payload.confirm_synthetic_cloud_context
                and current["sample"]
            )
            try:
                answer = await runtime_for(payload.book_id).ask(
                    payload, detached=detached, resolved_intent=intent
                )
            finally:
                iq_consent.reset(iq_token)
            if iq:
                logger.info(
                    "assistant_turn id=%s intent=%s mode=%s model=%s tools=%s elapsed_ms=%s",
                    payload.request_id,
                    intent or "unresolved",
                    answer.mode,
                    answer.actual_model or "none",
                    ",".join(read.name for read in answer.tools),
                    answer.elapsed_ms,
                )
            if (
                answer.mode in {"model", "deterministic"}
                and not current.get("_assistant_model_warning")
                and not model_identity_question(payload.question)
            ):
                remember_reply(key, answer, current)
            return answer
        finally:
            if job_started:
                jobs.transition(payload.request_id, "failed")
            if reserved and allowance:
                allowance.finish(payload.request_id)
            ACTIVE_RESERVATION.reset(reservation_token)
            snapshots.reset(token)

    @router.post("/ask/{request_id}/cancel")
    async def cancel(
        payload: CancelQuestion,
        request_id: str = Path(min_length=8, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$"),
    ) -> dict[str, bool]:
        with service.store.transaction() as db:
            book = service.setup(db)
        if payload.book_id != book.book_id:
            raise DomainError("The conversation belongs to another local book.")
        jobs.transition(request_id, "cancelled", book=book.book_id)
        runtime = runtimes.get(book.book_id)
        if task := exchanges.get(request_id):
            task.cancel()
        cancelled = (runtime.cancel(request_id) if runtime else False) or jobs.cancelled(
            request_id, book=book.book_id
        )
        if not cancelled and not load(request_id):
            early_stops.append((book.book_id, request_id, asyncio.get_running_loop().time() + 65))
        return {"cancelled": cancelled}

    async def connection() -> connections.Connection:
        return connections.Connection.model_validate((await model_status())["connection"])

    router.include_router(connections.connection_routes(connection))
    return router
