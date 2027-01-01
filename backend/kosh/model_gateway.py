"""Configured Responses transport and atomic book-local allowances. Closed by default."""

import asyncio
import json
import math
import os
import time
from collections.abc import Sequence
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from kosh.agent.briefs import TASK
from kosh.agent.hosted import Call, Completion, Effort
from kosh.assistant_jobs import AssistantJobs
from kosh.assistant_runtime import (
    IQ_TURN,
    VERSION,
    AnswerBlock,
    Budget,
    IQTransport,
    ModelDraft,
    ModelEvidenceError,
    ModelTransportError,
    OpenAIReadPlanner,
    ProviderStep,
    Quote,
    SourceSpan,
    _strict_schema,
    guided_strategy_request,
    message_texts,
    reported_model,
)
from kosh.common import DomainError
from kosh.connections import Connection, Mode
from kosh.contracts import Contract
from kosh.iq_quota import IQModelWindow, IQQuota
from kosh.provider_config import (
    GROQ_CHALLENGER,
    GROQ_MODEL,
    GROQ_MODELS,
    GROQ_POLICY,
    GROQ_RESPONSES,
    offline,
)
from kosh.storage import SQLiteStore

# The only envelopes an approved session may send.
IQ_TASKS = {"iq_financial", TASK}
TEMPERATURE = 0.5  # Groq's advice for tool use is 0 to 0.5, and for reasoning models 0.5 to 0.7
ACTIVE_RESERVATION: ContextVar[str | None] = ContextVar("model_reservation", default=None)
ModelStatus = Literal[
    "not_configured",
    "missing_key",
    "invalid_key",
    "provider_off",
    "generation_disabled",
    "model_not_allowed",
    "quota_exhausted",
    "provider_timeout",
    "provider_error",
    "ready",
]


def groq_configuration_status() -> ModelStatus:
    if offline() or os.getenv("KOSH_OLLAMA_ENABLED") == "1":
        return "provider_off"
    enabled = os.environ.get("KOSH_FREE_MODEL_ENABLED")
    key_present = bool(os.environ.get("GROQ_API_KEY", "").strip())
    if enabled != "1":
        return "provider_off" if enabled == "0" or key_present else "not_configured"
    if any(
        os.environ.get(name) != GROQ_POLICY[name]
        for name in ("KOSH_FREE_MODEL_PLAN", "KOSH_FREE_MODEL_CONSENT")
    ):
        return "generation_disabled"
    return "ready" if key_present else "missing_key"


@dataclass(frozen=True)
class ModelSettings:
    model: str
    key: str = field(repr=False)
    input_rate: Decimal
    output_rate: Decimal
    turn_usd: Decimal
    daily_usd: Decimal
    daily_tokens: int = 100000
    daily_calls: int = 20
    endpoint: str = ""
    digest: str = ""

    @classmethod
    def environment(cls) -> "ModelSettings | None":
        if offline():
            return None
        if os.environ.get("KOSH_OLLAMA_ENABLED") == "1":
            from kosh.ollama_gateway import checked_digest, local_endpoint

            model = os.environ.get("KOSH_OLLAMA_MODEL", "").strip()
            if not model or model.endswith(":latest") or "cloud" in model.casefold():
                raise DomainError(
                    "Configure an explicit installed local model tag, never cloud/latest."
                )
            return cls(
                model,
                "",
                Decimal(0),
                Decimal(0),
                Decimal(0),
                Decimal(0),
                endpoint=local_endpoint(
                    os.environ.get("KOSH_OLLAMA_URL", "http://127.0.0.1:11434")
                ),
                digest=checked_digest(os.environ.get("KOSH_OLLAMA_DIGEST", "")),
            )
        # Paid legacy flags never enable production inference under the owner's $0 policy.
        if groq_configuration_status() != "ready":
            return None
        return cls.free(os.environ["GROQ_API_KEY"].strip())

    @classmethod
    def free(cls, key: str = "") -> "ModelSettings":
        """The one hosted model, at no cost. Nothing else may be spent."""
        return cls(GROQ_MODEL, key, Decimal(0), Decimal(0), Decimal(0), Decimal(0))


class ModelAllowance:
    def __init__(
        self,
        store: SQLiteStore,
        settings: ModelSettings,
        *,
        turn_calls: Literal[2, 4] = 4,
        jobs: AssistantJobs | None = None,
    ) -> None:
        self.store, self.settings = store, settings
        self.turn_calls = turn_calls
        self.jobs = jobs

    def reserve(self, identity: str, tokens: int) -> None:
        with self.store.transaction() as db:
            rows = db.execute(
                "SELECT * FROM model_allowances WHERE day=?",
                (datetime.now(UTC).date().isoformat(),),
            )
            cost, count, used_tokens = Decimal(0), 0, 0
            for row in rows:
                settled = row["status"] == "settled"
                cost += Decimal(row["cost_usd"] if settled else row["reserved_usd"])
                used_tokens += (
                    row["input_tokens"] + row["output_tokens"]
                    if settled
                    else row["reserved_tokens"]
                )
                count += row["calls"] if settled else 4
            if (
                cost + self.settings.turn_usd > self.settings.daily_usd
                or used_tokens + tokens > self.settings.daily_tokens
                or count + self.turn_calls > self.settings.daily_calls
            ):
                raise DomainError(
                    "Daily model allowance is exhausted. Local reads remain available."
                )
            if db.execute("SELECT 1 FROM model_allowances WHERE id=?", (identity,)).fetchone():
                raise DomainError("This model request already has a reservation.")
            db.execute(
                "INSERT INTO model_allowances(id,day,status,reserved_usd,reserved_tokens) "
                "VALUES(?,?,'reserved',?,?)",
                (
                    identity,
                    datetime.now(UTC).date().isoformat(),
                    str(self.settings.turn_usd),
                    tokens,
                ),
            )

    def attempted(self) -> None:
        with self.store.transaction() as db:
            if offline():
                raise DomainError("Offline mode disables model requests.")
            # Serialize the final send decision with cancellation from another process.
            if self.jobs:
                self.jobs.require_active(db, ACTIVE_RESERVATION.get())
            updated = db.execute(
                "UPDATE model_allowances SET status='uncertain' "
                "WHERE id=? AND status='reserved' AND calls<?",
                (ACTIVE_RESERVATION.get(), self.turn_calls),
            )
            if not updated.rowcount:
                raise DomainError("Model use requires an active, unspent reservation.")

    def record(self, incoming: int, outgoing: int, cost: Decimal) -> None:
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT * FROM model_allowances WHERE id=?", (ACTIVE_RESERVATION.get(),)
            ).fetchone()
            if not row or row["status"] == "settled" or row["calls"] >= self.turn_calls:
                raise DomainError("Model use has no durable reservation.")
            total = Decimal(row["cost_usd"]) + cost
            if (
                total > Decimal(row["reserved_usd"])
                or row["input_tokens"] + row["output_tokens"] + incoming + outgoing
                > row["reserved_tokens"]
            ):
                raise DomainError("Reported model usage exceeds its reservation; allowance held.")
            db.execute(
                "UPDATE model_allowances SET calls=calls+1,input_tokens=input_tokens+?,"
                "output_tokens=output_tokens+?,cost_usd=?,status='reserved' WHERE id=?",
                (incoming, outgoing, str(total), row["id"]),
            )

    def finish(self, identity: str) -> None:
        # Lost responses may be billable; unknown usage retains the full reservation.
        with self.store.transaction() as db:
            db.execute(
                "UPDATE model_allowances SET status='settled' WHERE id=? AND status='reserved'",
                (identity,),
            )

    def status(self) -> dict[str, Any]:
        with closing(self.store.connect()) as db:
            rows = list(
                db.execute(
                    "SELECT * FROM model_allowances WHERE day=?",
                    (datetime.now(UTC).date().isoformat(),),
                )
            )
        charged = sum(
            (
                Decimal(r["cost_usd"] if r["status"] == "settled" else r["reserved_usd"])
                for r in rows
            ),
            Decimal(0),
        )
        tokens = sum(
            r["input_tokens"] + r["output_tokens"]
            if r["status"] == "settled"
            else r["reserved_tokens"]
            for r in rows
        )
        calls = sum(r["calls"] if r["status"] == "settled" else 4 for r in rows)
        return {
            "daily_usd": str(self.settings.daily_usd),
            "used_or_held_usd": str(charged),
            "remaining_usd": str(max(Decimal(0), self.settings.daily_usd - charged)),
            "uncertain_requests": sum(r["status"] != "settled" for r in rows),
            "turn_usd": str(self.settings.turn_usd),
            "turn_calls": self.turn_calls,
            "turn_tokens": 46000,
            "turn_seconds": 45,
            "daily_tokens": self.settings.daily_tokens,
            "remaining_tokens": max(0, self.settings.daily_tokens - tokens),
            "daily_calls": self.settings.daily_calls,
            "remaining_calls": max(0, self.settings.daily_calls - calls),
        }


class ModelBudgetReport(Contract):
    daily_usd: str
    used_or_held_usd: str
    remaining_usd: str
    uncertain_requests: int
    turn_usd: str
    turn_calls: int
    turn_tokens: int
    turn_seconds: int
    daily_tokens: int
    remaining_tokens: int
    daily_calls: int
    remaining_calls: int


class ModelAvailability(Contract):
    available: bool
    status: ModelStatus
    provider: str
    model: str | None
    budget: ModelBudgetReport | None
    sharing: str
    usage_policy: str
    iq_bounded_development: bool = False
    synthetic_session_consent: bool = False
    session_expires_at: float | None = None
    # The plan's minute limit can make the next question wait.
    next_question_at: float | None = None
    backup_model: str | None = None
    preview_only: bool = False
    unavailable_reason: str | None = None
    connection: Connection
    mode: Mode | None = None


class ResponsesPlanner(OpenAIReadPlanner):
    """Attach durable metering to the existing reviewed transport."""

    def __init__(
        self,
        settings: ModelSettings,
        allowance: ModelAllowance,
        transport: Any = None,
    ) -> None:
        super().__init__(
            model=settings.model,
            input_usd_per_million=settings.input_rate,
            output_usd_per_million=settings.output_rate,
            enabled=True,
            transport=transport,
            before_request=None
            if getattr(transport, "manages_dispatch_activity", False)
            else allowance.attempted,
            record_usage=allowance.record,
        )


class GuidedStrategyReply(Contract):
    recipe: Literal["sma_cross", "sma_50_200"]


def guided_strategy_sources(messages: list[dict[str, Any]]) -> list[SourceSpan]:
    for message in messages:
        if message.get("role") != "user":
            continue
        try:
            envelope = json.loads(message["content"])
            if envelope.get("task") == "strategy_design" or guided_strategy_request(
                envelope["question"], envelope["selection"].get("chart")
            ):
                return [
                    SourceSpan.model_validate(source)
                    for source in envelope["sources"]
                    if source["passage_id"].startswith("kosh:daily-rule:v1:")
                ]
        except (KeyError, AttributeError, TypeError, ValueError):
            return []
    return []


def qwen_chat_body(body: dict[str, Any]) -> dict[str, Any]:
    messages = []
    for message in body["input"]:
        if message.get("role") not in {"developer", "user"} or not isinstance(
            message.get("content"), str
        ):
            raise ModelEvidenceError("Qwen requires a separate checked synthesis request.")
        messages.append(
            {
                "role": "system" if message["role"] == "developer" else "user",
                "content": message["content"],
            }
        )
    chat = {
        "model": GROQ_CHALLENGER,
        "max_completion_tokens": body["max_output_tokens"],
        "reasoning_effort": "none",
        "messages": messages,
    }
    if body.get("tools"):
        chat["tools"] = [
            {"type": "function", "function": {k: v for k, v in definition.items() if k != "type"}}
            for definition in body["tools"]
        ]
        chat["tool_choice"] = "auto"
    elif GroqFreePlanner.iq_task(body["input"]) and "education" in json.loads(
        messages[1]["content"]
    ):
        # The strict sentence-array request failed upstream validation. Kosh still checks
        # the exact response shape and every sentence against the cited source.
        messages[0]["content"] += ' Return only JSON with a "sentences" array of strings.'
        chat["response_format"] = {"type": "json_object"}
    else:
        schema = body["text"]["format"]
        chat["response_format"] = {
            "type": "json_schema",
            "json_schema": {k: v for k, v in schema.items() if k != "type"},
        }
    return chat


def qwen_chat_response(data: dict[str, Any]) -> dict[str, Any]:
    try:
        (choice,) = data["choices"]
        message = choice["message"]
        finish = choice["finish_reason"]
        if message.get("refusal") or finish not in {"stop", "tool_calls"}:
            raise ModelEvidenceError("The provider response was incomplete or refused.")
        calls = message.get("tool_calls") or []
        if not isinstance(calls, list) or bool(calls) != (finish == "tool_calls"):
            raise ValueError
        output = []
        for call in calls:
            function = call["function"]
            if call["type"] != "function" or not all(
                isinstance(v, str) and v
                for v in (call["id"], function["name"], function["arguments"])
            ):
                raise ValueError
            output.append(
                {
                    "type": "function_call",
                    "call_id": call["id"],
                    "name": function["name"],
                    "arguments": function["arguments"],
                }
            )
        if not calls:
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                raise ModelEvidenceError("The provider returned no visible answer.")
            output.append(
                {"type": "message", "content": [{"type": "output_text", "text": content}]}
            )
        return {
            "model": data["model"],
            "status": "completed",
            "output": output,
            "usage": {
                "input_tokens": data["usage"]["prompt_tokens"],
                "output_tokens": data["usage"]["completion_tokens"],
            },
        }
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ModelEvidenceError("The provider returned invalid chat completion data.") from exc


class GroqFreePlanner(ResponsesPlanner):
    """One fixed free-plan path. No built-in paid tools, routing or paid fallback."""

    endpoint = GROQ_RESPONSES
    key_environment = "GROQ_API_KEY"
    supports_store = False

    provider_name = "Groq"
    pause = 2.0  # seconds between requests while the provider has room

    def __init__(
        self,
        settings: ModelSettings,
        allowance: ModelAllowance,
        transport: Any = None,
        *,
        backup: "GroqFreePlanner | None" = None,
    ) -> None:
        spec = GROQ_MODELS.get(settings.model)
        if spec is None:
            raise DomainError("The Groq model is not allowlisted.")
        if spec.preview_only and not isinstance(transport, IQTransport):
            raise DomainError("The preview model requires its pinned synthetic evaluation run.")
        if isinstance(transport, IQTransport) and transport.quota.model != settings.model:
            raise DomainError("The model does not match its pinned synthetic evaluation run.")
        if backup and (
            settings.model != GROQ_MODEL
            or not isinstance(transport, IQTransport)
            or not transport.interactive
            or not isinstance(backup.transport, IQTransport)
            or not backup.transport.interactive
            or backup.transport.quota.model != GROQ_CHALLENGER
            or not isinstance(transport.quota, IQQuota)
            or not isinstance(backup.transport.quota, IQQuota)
            or transport.quota.config.get("evaluation_backup") != backup.model
            or transport.quota.digest != backup.transport.quota.digest
            or transport.quota.ledger.resolve() != backup.transport.quota.ledger.resolve()
            or transport.stage != backup.transport.stage
        ):
            raise DomainError(
                "The backup model requires the same approved synthetic run and ledger."
            )
        self.endpoint, self.preview_only, self.backup = spec.endpoint, spec.preview_only, backup
        super().__init__(settings, allowance, transport)
        self.last_status: ModelStatus = "ready"
        self.next_request = 0.0
        self.requests_exhausted = False

    @staticmethod
    def explanation(messages: list[dict[str, Any]]) -> Any:
        from kosh.ollama_explanation import prepare_explanation

        if any(m.get("type") == "function_call_output" for m in messages):
            return None
        for message in messages:
            if message.get("role") == "user":
                try:
                    envelope = json.loads(message["content"])
                except (ValueError, TypeError, KeyError):
                    return None
                return (
                    prepare_explanation(
                        envelope, full_evidence=envelope.get("runtime_version") == VERSION
                    )
                    if isinstance(envelope, dict)
                    else None
                )
        return None

    @staticmethod
    def iq_task(messages: list[dict[str, Any]]) -> bool:
        user = next((message for message in messages if message.get("role") == "user"), {})
        try:
            envelope = json.loads(user["content"])
            return isinstance(envelope, dict) and envelope.get("task") in IQ_TASKS
        except (TypeError, ValueError, KeyError):
            return False

    def ignores_tool_commentary(self, messages: list[dict[str, Any]]) -> bool:
        return self.iq_task(messages)

    def shape_body(self, body: dict[str, Any]) -> dict[str, Any]:
        from kosh.ollama_explanation import POLICY

        if any(tool.get("type") != "function" for tool in body["tools"]):
            raise DomainError("Groq permits only Kosh's registered local read functions.")
        body["reasoning"] = {"effort": "low"}
        if self.iq_task(body["input"]):
            from kosh.iq_agent import reply_schema, synthesis_messages

            body.pop("parallel_tool_calls", None)
            if body["tools"]:
                body["max_output_tokens"] = min(body["max_output_tokens"], 420)
                body.pop("text")
                body["tool_choice"] = "auto"
                for definition in body["tools"]:
                    definition.pop("strict", None)
                    parameters = definition["parameters"]
                    parameters.pop("title", None)
                    for field in parameters.get("properties", {}).values():
                        field.pop("title", None)
            else:
                body["max_output_tokens"] = min(body["max_output_tokens"], 700)
                body.pop("tools")
                body["input"] = synthesis_messages(body["input"])
                if "conversation" in json.loads(body["input"][1]["content"]):
                    body["max_output_tokens"] = min(body["max_output_tokens"], 420)
                body["text"]["format"]["schema"] = _strict_schema(reply_schema(body["input"]))
            return qwen_chat_body(body) if self.model == GROQ_CHALLENGER else body
        if self.model == GROQ_CHALLENGER:
            raise DomainError("The preview model accepts only scoped financial evaluation.")
        research = guided_strategy_sources(body["input"])
        if research:
            prompt = next(m for m in body["input"] if m.get("role") == "user")
            question = json.loads(prompt["content"])["question"]
            body["input"] = [
                {
                    "role": "developer",
                    "content": (
                        "Choose one supported crossover for the user's requested horizon. "
                        "Prefer the simpler warmup when the user has given no horizon. "
                        "Do not invent rules or execute any action. Return only the recipe ID."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "question": question,
                            "catalogue": [
                                {
                                    "recipe": source.passage_id.rsplit(":", 1)[-1],
                                    "evidence": source.text,
                                }
                                for source in research
                            ],
                        }
                    ),
                },
            ]
            body["text"]["format"]["schema"] = _strict_schema(
                GuidedStrategyReply.model_json_schema()
            )
            body["tools"] = []
            body.pop("parallel_tool_calls", None)
            return body
        explanation = self.explanation(body["input"])
        if explanation:
            body["input"] = [
                {"role": "developer", "content": POLICY},
                {"role": "user", "content": json.dumps(explanation.context)},
            ]
            body["text"]["format"]["schema"] = _strict_schema(explanation.schema())
            body["tools"] = []
            body.pop("parallel_tool_calls", None)
            return body
        # Groq documents schema-constrained output and tool use as separate modes.
        has_results = any(m.get("type") == "function_call_output" for m in body["input"])
        if body["tools"] and not has_results:
            body.pop("text")
            body["tool_choice"] = "required"
        else:
            body["tools"] = []
            body.pop("parallel_tool_calls", None)
        return body

    def encode_payload(self, body: dict[str, Any]) -> bytes:
        if self.model == GROQ_CHALLENGER or self.iq_task(body["input"]):
            return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        return super().encode_payload(body)

    async def converse(
        self,
        messages: Sequence[dict[str, str]],
        tools: list[dict[str, Any]],
        max_output: int,
        *,
        schema: dict[str, Any] | None = None,
        effort: Effort = "low",
    ) -> Completion:
        """
        One plain request for the assistant's hosted turn: at most one call, or text.

        Groq allows a strict schema or tools in one request, not both. It answers a forced tool
        call that the model declines with an error, so the choice of tool is always "auto".
        """
        if tools and schema:
            raise DomainError("A request can use tools or a schema, not both.")
        body: dict[str, Any] = {
            "model": self.model,
            "max_output_tokens": max_output,
            "input": list(messages),
            "reasoning": {"effort": effort},
            "temperature": TEMPERATURE,
        }
        if schema:
            shape = {"type": "json_schema", "name": "reply", "strict": True, "schema": schema}
            body["text"] = {"format": shape}
        if tools:
            body |= {"tools": tools, "tool_choice": "auto"}
        await self._admit(Budget())
        try:
            data, incoming, outgoing, cost = await self.send(body, max_output, Budget())
        except ModelTransportError as exc:
            self.last_status = "provider_timeout" if exc.timed_out else "provider_error"
            raise
        self._require_model(reported_model(data))
        call: Call | None = None
        texts: list[str] = []
        try:
            for item in data["output"]:
                if item["type"] == "function_call":
                    # Calls run one at a time, so only the first counts.
                    call = call or Call(
                        str(item["call_id"]), str(item["name"]), str(item["arguments"])
                    )
                elif item["type"] == "message":
                    texts.extend(message_texts(item))
                elif item["type"] != "reasoning":
                    raise DomainError("The provider used an unsupported output capability.")
        except (KeyError, TypeError) as exc:
            raise ModelEvidenceError("The provider returned an invalid response.") from exc
        return Completion(call, "".join(texts), incoming, outgoing, cost, reported_model(data))

    def normalize_response(self, data: dict[str, Any]) -> dict[str, Any]:
        return qwen_chat_response(data) if self.model == GROQ_CHALLENGER else data

    def draft_from_text(self, content: str, messages: list[dict[str, Any]]) -> ModelDraft:
        if self.iq_task(messages):
            from kosh.iq_agent import draft_from_reply

            return draft_from_reply(content, messages)
        research = guided_strategy_sources(messages)
        if research:
            from kosh.strategy_dsl import builtins

            try:
                reply = GuidedStrategyReply.model_validate_json(content)
            except ValueError as exc:
                raise ModelEvidenceError("Invalid guided strategy proposal.") from exc
            source = next((s for s in research if s.passage_id.endswith(f":{reply.recipe}")), None)
            if source is None:
                raise ModelEvidenceError("Guided proposal used an ineligible source.")
            return ModelDraft(
                blocks=[
                    AnswerBlock(
                        category="education", text=source.text, citation_ids=[source.passage_id]
                    ),
                    AnswerBlock(
                        category="limitation",
                        text=(
                            "Review the rule before running it on fictional prices. "
                            "Performance is unknown."
                        ),
                    ),
                ],
                quotes=[Quote(passage_id=source.passage_id, text=source.text)],
                strategy_json=json.dumps(builtins()[reply.recipe], sort_keys=True),
            )
        explanation = self.explanation(messages)
        return (
            explanation.draft(content)
            if explanation
            else super().draft_from_text(content, messages)
        )

    def check_response(self, response: Any) -> None:
        if response.status_code == 429:
            self.last_status = "quota_exhausted"
            delay = response.headers.get("retry-after", "")
            detail = (
                f" Provider retry interval: {delay} seconds."
                if (len(delay) <= 12 and delay.isdecimal())
                else ""
            )
            raise DomainError(
                f"Groq free-plan rate limit.{detail} This session has stopped. "
                "No retry or paid fallback was made."
            )
        if response.status_code == 401:
            self.last_status = "invalid_key"
            raise DomainError("Groq credentials are unavailable or invalid; no retry was made.")
        if response.status_code == 403:
            self.last_status = "model_not_allowed"
            raise DomainError("Groq model permission was denied; no retry was made.")
        if response.status_code != 200:
            self.last_status = "provider_error"
        super().check_response(response)
        # Headers describe organization-wide RPD/TPM, not a per-book allowance.
        if "x-ratelimit-remaining-requests" in response.headers:
            try:
                self.requests_exhausted = (
                    int(response.headers["x-ratelimit-remaining-requests"]) <= 0
                )
            except ValueError:
                self.requests_exhausted = True
        if "x-ratelimit-remaining-tokens" in response.headers:
            try:
                remaining = int(response.headers["x-ratelimit-remaining-tokens"])
            except ValueError:
                remaining = 0
            self.next_request = max(
                self.next_request, time.monotonic() + (60 if remaining < 1500 else self.pause)
            )

    async def step(
        self, messages: list[dict[str, Any]], definitions: list[dict[str, Any]], remaining: Budget
    ) -> ProviderStep:
        self._require_open()
        held = IQ_TURN.get()
        if self.backup and held and held[0][0].model == self.backup.model:
            return await self.backup.step(messages, definitions, remaining)
        wait = await self._admit(remaining)
        try:
            step = await super().step(
                messages, definitions, replace(remaining, seconds=remaining.seconds - wait)
            )
        except IQModelWindow:
            if not self.backup or held is None or held:
                raise
            return await self.backup.step(
                messages, definitions, replace(remaining, seconds=remaining.seconds - wait)
            )
        except ModelTransportError as exc:
            self.last_status = "provider_timeout" if exc.timed_out else "provider_error"
            raise
        self._require_model(step.actual_model)
        # Reasoning stays private and is never replayed into conversation history.
        return replace(
            step, continuation=[m for m in step.continuation if m.get("type") != "reasoning"]
        )

    def reopen(self) -> None:
        """Forget an earlier error. Only for everyday use, whose own ledger decides the pause."""
        self.last_status = "ready"
        self.requests_exhausted = False

    def _require_open(self) -> None:
        if offline():
            raise DomainError("Offline mode disables model requests.")
        if self.last_status == "quota_exhausted":
            raise DomainError("Groq free-plan rate limit. This session has stopped.")

    def _require_model(self, reported: str | None) -> None:
        if reported and reported != self.model:
            self.last_status = "provider_error"
            raise ModelEvidenceError("The provider reported a different model than requested.")
        self.last_status = "ready"

    async def _admit(self, remaining: Budget) -> float:
        """Wait for the provider's own window, or refuse when it is too far away."""
        self._require_open()
        if self.requests_exhausted:
            raise DomainError(
                "Groq free-plan daily request limit is exhausted; "
                "verify the organization reset before restarting this provider."
            )
        wait = max(0.0, self.next_request - time.monotonic())
        if wait >= remaining.seconds:
            raise DomainError(
                f"Groq free-plan rate limit; retry after {math.ceil(wait)} seconds. "
                "No provider request was made."
            )
        if wait:
            await asyncio.sleep(wait)
        return wait

    @property
    def available(self) -> bool:
        # Never fall back to httpx's default network transport without a scoped quota.
        return (
            self.enabled and self.transport is not None and groq_configuration_status() == "ready"
        )

    @property
    def status(self) -> ModelStatus:
        if self.requests_exhausted:
            return "quota_exhausted"
        return self.last_status
