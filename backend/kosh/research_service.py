"""Research orchestration: dated retrieval, explicit tools, bounded optional explanation."""

import asyncio
import re
from contextlib import closing

from kosh.answer_policy import PROMPT_VERSION, choose_tool, refusal, validate_explanation
from kosh.common import DomainError, day, now, today
from kosh.companion import grounded_summary, plan_reads, render_numbers
from kosh.desk import DeskService
from kosh.library import Library
from kosh.provider import ExplanationProvider, LocalOnlyExplanation
from kosh.research_contracts import (
    AskInput,
    ConversationContext,
    Coverage,
    LibraryOverview,
    ResearchAnswer,
    SearchInput,
)
from kosh.research_tools import ResearchTools, read_activity_period
from kosh.storage import decode, encode
from kosh.workspace import read_workspace


class ResearchService:
    def __init__(
        self, desk: DeskService, library: Library, provider: ExplanationProvider | None = None
    ) -> None:
        self.desk, self.library = desk, library
        self.tools = ResearchTools(desk)
        self.provider = provider or LocalOnlyExplanation()
        self.running: dict[str, asyncio.Task[ResearchAnswer]] = {}

    def overview(self) -> LibraryOverview:
        docs = self.library.documents()
        date = today().isoformat()
        book = self.desk.desk()
        coverage = []
        subjects = [(h.instrument, "holding", h.instrument) for h in book.portfolio.holdings]
        subjects += [
            (j.title, "journal", j.research_snapshot.claim if j.research_snapshot else j.title)
            for j in book.journal[:8]
        ]
        for subject, kind, query in subjects:
            matches = self.library.search(SearchInput(query=query, as_of=date, limit=8))
            # An exact instrument mention is stronger than a generic title/keyword match.
            candidates = (
                [p for p in matches.citations if subject in p.text]
                if kind == "holding"
                else matches.citations
            )
            dated = [p for p in candidates if p.status == "dated"]
            status = (
                "conflicting"
                if matches.conflicts and candidates
                else "dated"
                if dated
                else "stale"
                if candidates
                else "missing"
            )
            coverage.append(
                Coverage(
                    subject=subject,
                    kind=kind,
                    status=status,
                    passage_count=len(candidates),
                    latest_date=max((p.published for p in candidates if p.published), default=None),
                    reason=(
                        "Candidate passages mention this subject; coverage does not certify "
                        "support or factual truth."
                    )
                    if candidates
                    else (
                        "No eligible dated passage covers this subject. Import a relevant "
                        "source or retain the gap."
                    ),
                    passage_ids=[p.passage_id for p in candidates],
                )
            )
        return LibraryOverview(
            documents=docs,
            coverage=coverage,
            as_of=date,
            snapshot_hash=self.library.snapshot_hash(docs),
            model_available=self.provider.available,
            provider=(
                "Optional OpenAI structured explanation; disabled unless configured and consented."
            ),
            policy=(
                "Local text/Markdown only. Dates and rights are entered provenance, "
                "not independently verified. Search scores are not confidence. "
                "Removal keeps already preserved answer/journal citations and "
                "identity tombstones."
            ),
        )

    def answers(self) -> list[ResearchAnswer]:
        with closing(self.library.store.connect()) as db:
            return [
                ResearchAnswer.model_validate(decode(r[0]))
                for r in db.execute(
                    "SELECT payload FROM research_answers ORDER BY created_at DESC LIMIT 30"
                )
            ]

    def get_answer(self, answer_id: str) -> ResearchAnswer | None:
        with closing(self.library.store.connect()) as db:
            row = db.execute(
                "SELECT payload FROM research_answers WHERE id=?", (answer_id,)
            ).fetchone()
        return ResearchAnswer.model_validate(decode(row[0])) if row else None

    def save(self, answer: ResearchAnswer) -> ResearchAnswer:
        with self.library.store.transaction() as db:
            old = db.execute(
                "SELECT payload FROM research_answers WHERE id=?", (answer.id,)
            ).fetchone()
            if old:
                return ResearchAnswer.model_validate(decode(old[0]))
            db.execute(
                "INSERT INTO research_answers VALUES(?,?,?)",
                (answer.id, answer.created_at, encode(answer.model_dump())),
            )
        return answer

    async def ask(self, request: AskInput) -> ResearchAnswer:
        day(request.as_of)
        if day(request.as_of) > today():
            raise DomainError("Evidence questions cannot be future dated.")
        if request.conversation_id:
            if request.parent_answer_id:
                parent = self.get_answer(request.parent_answer_id)
                if not parent or parent.conversation_id != request.conversation_id:
                    raise DomainError("The previous turn does not belong to this conversation.")
                if request.context is None:
                    request.context = parent.context
            context = request.context or ConversationContext()
            book = self.desk.desk()
            for part in book.composition.parts:
                if part.id.lower() in request.question.lower() or (
                    part.id.startswith("KOSH-") and part.id[5:].lower() in request.question.lower()
                ):
                    context.instrument = part.id
            if context.instrument and context.instrument not in {
                p.id for p in book.composition.parts
            }:
                raise DomainError("The selected holding is not in this book.")
            if context.goal_id and context.goal_id not in {
                g.id for g in book.goals if g.approved_at
            }:
                raise DomainError("The selected goal is not approved in this book.")
            if context.period_start or context.period_end:
                if not context.period_start or not context.period_end:
                    raise DomainError("A selected period needs both dates.")
                if day(context.period_start) > day(context.period_end):
                    raise DomainError("The selected period is reversed.")
            request.context = context
        previous = self.get_answer(request.request_id)
        if previous:
            if previous.question != request.question or previous.as_of != request.as_of:
                raise DomainError("Request identity is already used by a different question.")
            return previous
        if self.running:
            raise DomainError(
                "One research request is already running. Cancel it or wait before "
                "starting another."
            )
        task = asyncio.create_task(self._answer(request))
        self.running[request.request_id] = task
        try:
            return await task
        except asyncio.CancelledError:
            result = self.base(request)
            result.mode, result.summary = "cancelled", "The explanation request was cancelled."
            result.reason = (
                "No retry or decision write occurred. A provider request already sent"
                " may still be billed."
            )
            return self.save(result)
        finally:
            self.running.pop(request.request_id, None)

    def cancel(self, request_id: str) -> dict[str, str]:
        task = self.running.get(request_id)
        if task:
            task.cancel()
        return {"status": "cancellation requested" if task else "no running request"}

    def base(self, request: AskInput) -> ResearchAnswer:
        return ResearchAnswer(
            id=request.request_id,
            question=request.question,
            conversation_id=request.conversation_id,
            parent_answer_id=request.parent_answer_id,
            context=request.context,
            as_of=request.as_of,
            created_at=now(),
            mode="deterministic",
            summary="",
            reason="",
            citations=[],
            tools=[],
            explanation=None,
            snapshot_hash=self.library.snapshot_hash(),
            prompt_version=PROMPT_VERSION,
            warnings=["Supplied dated records. No brokerage capability or live market feed."],
        )

    async def _answer(self, request: AskInput) -> ResearchAnswer:
        answer = self.base(request)
        explicit_dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", request.question)
        if explicit_dates and any(d != request.as_of for d in explicit_dates):
            answer.mode, answer.summary, answer.reason = (
                "refusal",
                "Clarify the evidence date.",
                (
                    "A date in the question differs from the as-of control. Select the "
                    "intended date explicitly."
                ),
            )
            return self.save(answer)
        blocked = refusal(request.question)
        if blocked:
            answer.mode, answer.summary, answer.reason = (
                "refusal",
                "This question needs evidence Kosh cannot supply.",
                blocked,
            )
            return self.save(answer)
        result = self.library.search(SearchInput(query=request.question, as_of=request.as_of))
        answer.citations, answer.snapshot_hash = result.citations, result.snapshot_hash
        selected = request.tool or choose_tool(request.question)
        planned = (
            plan_reads(request.question, followup=bool(request.parent_answer_id))
            if request.conversation_id
            else ([selected] if selected else [])
        )
        if planned:
            try:
                answer.tools = [self.tools.read(name, request.as_of) for name in planned]
                ctx = request.context
                if ctx and ctx.period_start and ctx.period_end and "changes" in planned:
                    answer.tools = [
                        read_activity_period(
                            self.desk, ctx.period_start, ctx.period_end, request.as_of
                        )
                        if t.tool == "changes"
                        else t
                        for t in answer.tools
                    ]

            except DomainError as exc:
                answer.mode, answer.summary, answer.reason = (
                    "refusal",
                    "That dated calculation is unavailable.",
                    str(exc),
                )
                return self.save(answer)
        answer.warnings += result.conflicts
        answer.warnings += sorted({p.reason for p in result.citations if p.status != "dated"})
        if result.conflicts and not (request.conversation_id and answer.tools):
            answer.mode, answer.summary = "refusal", "The entered source assertions disagree."
            answer.reason = (
                " ".join(result.conflicts) + " No merged factual claim or model request was made."
            )
            return self.save(answer)
        if not answer.tools and not answer.citations:
            answer.mode, answer.summary, answer.reason = (
                "refusal",
                "No dated evidence supports an answer here.",
                result.reason,
            )
            return self.save(answer)
        if not answer.tools and all(p.status != "dated" for p in answer.citations):
            answer.mode, answer.summary = "refusal", "Only old or undated source context was found."
            answer.reason = (
                "The excerpts remain inspectable, but they cannot be presented as current evidence."
            )
            return self.save(answer)
        answer.summary = (
            answer.tools[0].explanation
            if answer.tools
            else (
                "These exact dated passages are candidate evidence for your question."
                " Read their scope and source before treating a match as support."
            )
        )
        if request.conversation_id and answer.tools:
            answer.summary = grounded_summary(request, answer.tools)
        answer.reason = (
            "Deterministic evidence summary · model unavailable or not requested."
            " No model prose or automatic factual synthesis."
        )
        if not request.use_model:
            return self.save(answer)
        if not request.consent:
            answer.mode, answer.reason = (
                "unavailable",
                (
                    "Private context was not sent: explicit per-request consent is "
                    "required. Local tool results remain below."
                ),
            )
            return self.save(answer)
        if not self.provider.available:
            answer.mode, answer.reason = (
                "unavailable",
                (
                    "Model unavailable: the optional server adapter is not configured. No"
                    " external request occurred. Local tools and passages remain useful."
                ),
            )
            return self.save(answer)
        if result.conflicts or any(
            p.status != "dated" or p.rights == "unknown" for p in answer.citations
        ):
            answer.mode, answer.reason = (
                "unavailable",
                (
                    "Model context contains old, undated or rights-unknown passages. "
                    "Narrow the question or clarify provenance before sending it."
                ),
            )
            return self.save(answer)
        with closing(self.desk.store.connect()) as memory_db:
            memory = read_workspace(self.desk, memory_db)
        history = []
        parent_id = request.parent_answer_id
        for _ in range(2):
            parent_turn = self.get_answer(parent_id) if parent_id else None
            if not parent_turn or parent_turn.conversation_id != request.conversation_id:
                break
            history.append(
                {"question": parent_turn.question, "summary": parent_turn.summary[:1200]}
            )
            parent_id = parent_turn.parent_answer_id
        context: dict[str, object] = {
            "previous_turns": history,
            "approved_preference": memory.constraints
            if memory.complete and memory.memory_enabled
            else "",
            "question": request.question,
            "selected_context": request.context.model_dump() if request.context else None,
            "as_of": request.as_of,
            "passages": [
                {
                    "id": p.passage_id,
                    "text": p.text,
                    "published": p.published,
                    "effective": p.effective,
                    "status": p.status,
                }
                for p in answer.citations[:3]
            ],
            "tools": [
                {
                    "tool": r.tool,
                    "method": r.method_version,
                    "values": [
                        {
                            "ref": d.ref,
                            "value": d.figure.value,
                            "unit": d.figure.unit,
                            "as_of": d.figure.as_of,
                            "status": d.figure.status,
                            "reason": d.figure.reason,
                            "period_start": d.period_start,
                            "period_end": d.period_end,
                        }
                        for d in r.data
                    ],
                }
                for r in answer.tools
            ],
        }
        try:
            async with asyncio.timeout(20):
                output = await self.provider.complete(context)
            answer.model, answer.input_tokens, answer.output_tokens = (
                output.model,
                output.input_tokens,
                output.output_tokens,
            )
            answer.estimated_cost_usd = output.estimated_cost_usd
            validate_explanation(output.explanation, answer.tools, answer.citations[:3])
            answer.mode, answer.explanation = "model", output.explanation
            answer.summary = render_numbers(output.explanation.summary, answer)
            answer.explanation = output.explanation.model_copy(
                update={
                    "summary": answer.summary,
                    "uncertainty": render_numbers(output.explanation.uncertainty, answer),
                }
            )
            answer.reason = (
                "Model explanation accepted after structural/citation and exact "
                "numeric-reference checks. Qualitative entailment is not "
                "mathematically proven; inspect the exact cited passages."
            )
        except (DomainError, TimeoutError) as exc:
            answer.mode, answer.reason = (
                "unavailable",
                str(exc) or "The model explanation timed out. No retry was made.",
            )
        return self.save(answer)
