"""Bounded document, retrieval and read-only research contracts."""

from typing import Literal

from pydantic import Field

from kosh.api_types import Contract, Figure

ToolName = Literal["portfolio", "changes", "reconciliation", "goals", "journal", "experiment"]


class DocumentInput(Contract):
    source_key: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9][a-z0-9._-]+$")
    edition: str = Field(min_length=1, max_length=40)
    filename: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=3, max_length=160)
    publisher: str = Field(min_length=2, max_length=120)
    identifier: str = Field(min_length=2, max_length=400)
    published: str | None = None
    effective: str | None = None
    accessed: str | None = None
    review_after: str | None = None
    rights: Literal["unknown", "user-supplied", "MIT", "CC0", "CC-BY-4.0"] = "unknown"
    rights_note: str = Field(default="", max_length=500)
    supersedes_id: str | None = None
    instruments: list[str] = Field(default_factory=list, max_length=4)
    claim_key: str = Field(default="", max_length=100)
    claim_span: str = Field(default="", max_length=500)
    content: str = Field(min_length=20, max_length=150000)
    extraction_id: str | None = Field(default=None, max_length=80)


class SourceDocument(DocumentInput):
    id: str
    content_hash: str
    created_at: str
    parser_version: str
    chunk_version: str
    passage_count: int
    status: str
    warnings: list[str]
    original_hash: str | None = None
    mime: str | None = None
    byte_size: int | None = None


class Citation(Contract):
    passage_id: str
    document_id: str
    source_key: str
    edition: str
    title: str
    publisher: str
    identifier: str
    content_hash: str
    published: str | None
    effective: str | None
    accessed: str | None
    rights: str
    rights_note: str
    locator: str
    start: int
    end: int
    text: str
    status: str
    reason: str
    score: str | None = None


class SearchInput(Contract):
    query: str = Field(min_length=2, max_length=600)
    as_of: str
    limit: int = Field(default=5, ge=1, le=8)
    include_undated: bool = False
    document_id: str | None = Field(default=None, max_length=80)
    method: Literal["fts5-bm25-v1", "token-overlap-v1"] = "fts5-bm25-v1"


class ReindexResult(Contract):
    passage_count: int = Field(ge=0)


class SearchResult(Contract):
    query: str
    as_of: str
    method: str
    snapshot_hash: str
    citations: list[Citation]
    excluded: dict[str, int]
    conflicts: list[str]
    reason: str


class Coverage(Contract):
    subject: str
    kind: str
    status: str
    passage_count: int
    latest_date: str | None
    reason: str
    passage_ids: list[str]


class LibraryOverview(Contract):
    documents: list[SourceDocument]
    coverage: list[Coverage]
    as_of: str
    snapshot_hash: str
    model_available: bool
    provider: str
    policy: str


class ToolDatum(Contract):
    ref: str
    label: str
    figure: Figure
    period_start: str | None = None
    period_end: str | None = None


class ToolResult(Contract):
    tool: ToolName
    as_of: str
    method_version: str
    data: list[ToolDatum]
    explanation: str
    record_links: list[str]


class ConversationContext(Contract):
    instrument: str | None = Field(default=None, max_length=80)
    goal_id: str | None = None
    period_start: str | None = None
    period_end: str | None = None


class AskInput(Contract):
    request_id: str = Field(min_length=8, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    question: str = Field(min_length=3, max_length=600)
    as_of: str
    tool: ToolName | None = None
    use_model: bool = False
    consent: bool = False
    conversation_id: str | None = Field(default=None, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    parent_answer_id: str | None = None
    context: ConversationContext | None = None


class NumericReference(Contract):
    ref: str
    value: str
    unit: str
    as_of: str
    period_start: str | None
    period_end: str | None


class ModelClaim(Contract):
    text: str = Field(min_length=3, max_length=600)
    passage_ids: list[str] = Field(max_length=4)


class ModelExplanation(Contract):
    summary: str = Field(min_length=3, max_length=1000)
    claims: list[ModelClaim] = Field(max_length=4)
    numerical_references: list[NumericReference] = Field(max_length=12)
    uncertainty: str = Field(max_length=1000)


class ResearchAnswer(Contract):
    id: str
    question: str
    as_of: str
    created_at: str
    conversation_id: str | None = None
    parent_answer_id: str | None = None
    context: ConversationContext | None = None
    mode: Literal["deterministic", "model", "refusal", "unavailable", "cancelled"]
    summary: str
    reason: str
    citations: list[Citation]
    tools: list[ToolResult]
    explanation: ModelExplanation | None
    snapshot_hash: str
    prompt_version: str
    warnings: list[str]
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: str | None = None


class AnswerJournalInput(Contract):
    answer_id: str
    title: str = Field(min_length=3, max_length=120)
    body: str = Field(min_length=10, max_length=4000)
    review_date: str


class ExtractionInput(Contract):
    request_id: str = Field(min_length=8, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    filename: str = Field(min_length=1, max_length=120)
    data_base64: str = Field(min_length=4, max_length=27962028)


class ExtractionTask(Contract):
    id: str
    filename: str
    state: Literal[
        "queued", "validating", "extracting", "ready", "indexing", "indexed", "failed", "cancelled"
    ]
    created_at: str
    content: str | None = None
    mime: str | None = None
    original_hash: str
    byte_size: int
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    document_id: str | None = None
