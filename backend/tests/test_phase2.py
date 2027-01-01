"""Boundary and connected-product regressions; providers are deliberately fake."""

import asyncio
import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kosh import common
from kosh import contracts as c
from kosh.answer_policy import validate_explanation
from kosh.common import DomainError
from kosh.desk import DeskService
from kosh.desk_insights import activity_detail, checkpoint, preview
from kosh.insights import allocation_percentages, target_after_months
from kosh.library import Library, parse_passages
from kosh.main import create_app
from kosh.provider import OpenAIExplanation, ProviderResult
from kosh.research_contracts import (
    AskInput,
    DocumentInput,
    ModelClaim,
    ModelExplanation,
    NumericReference,
    SearchInput,
)
from kosh.research_service import ResearchService
from kosh.research_tools import ResearchTools
from kosh.sample_library import load_sample_library
from kosh.strategy_language import interpret_strategy
from test_imports import approve_sample, stage

DATE = "2026-11-20"


@pytest.fixture(autouse=True)
def phase2_fixture_clock(monkeypatch):
    # Dated current-book and ingestion tests share a business day during overnight runs.
    stamp = datetime.fromisoformat(DATE).replace(tzinfo=UTC)

    class FixtureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return stamp.astimezone(tz) if tz is not None else stamp.replace(tzinfo=None)

    monkeypatch.setattr(common, "datetime", FixtureDateTime)


def document(**changes: object) -> DocumentInput:
    return DocumentInput.model_validate(
        {
            "source_key": "test-primer",
            "edition": "1",
            "filename": "primer.md",
            "title": "Accounting primer",
            "publisher": "Authored test",
            "identifier": "local:test",
            "published": "2026-10-01",
            "effective": None,
            "accessed": DATE,
            "rights": "MIT",
            "rights_note": "Authored fixture under MIT.",
            "content": (
                "# Cash\n\nCash is part of the recorded portfolio.\n\n"
                "Basis records acquisition cost, not a price forecast."
            ),
            **changes,
        }
    )


def test_document_exact_identity_spans_restart_and_duplicate_protection(
    service: DeskService,
) -> None:
    library = Library(service.store)
    source = library.ingest(document())
    assert library.ingest(document()).id == source.id
    with pytest.raises(DomainError, match="different content"):
        library.ingest(document(content=source.content + " amended"))
    with pytest.raises(DomainError, match="different content"):
        library.ingest(document(publisher="Different provenance"))
    reopened = Library(service.store)
    result = reopened.search(SearchInput(query="cash", as_of=DATE))
    citation = result.citations[0]
    assert source.content[citation.start : citation.end] == citation.text
    assert hashlib.sha256(source.content.encode()).hexdigest() == citation.content_hash
    assert reopened.passage(citation.passage_id) == citation.model_copy(update={"score": None})
    with service.store.transaction() as db:
        row = db.execute(
            "SELECT payload FROM source_passages WHERE id=?", (citation.passage_id,)
        ).fetchone()
        altered = json.loads(row[0])
        altered["text"] = "A fabricated extract"
        db.execute(
            "UPDATE source_passages SET payload=? WHERE id=?",
            (json.dumps(altered), citation.passage_id),
        )
    with pytest.raises(DomainError, match="integrity"):
        reopened.passage(citation.passage_id)


@pytest.mark.parametrize(
    "content",
    [
        "x" * 150001,
        "<script>bad</script>",
        "```python\npass\n```",
        "plain\x00binary",
        "[local](/etc/passwd)",
        "bad\x03control",
    ],
)
def test_ingestion_rejects_unsafe_or_unbounded_content(content: str) -> None:
    with pytest.raises(DomainError):
        parse_passages(content)


@pytest.mark.parametrize("filename", ["../secret.txt", "/etc/book.md", "book.pdf", "bad\nname.txt"])
def test_ingestion_never_reads_a_server_path(service: DeskService, filename: str) -> None:
    with pytest.raises(DomainError):
        Library(service.store).ingest(document(filename=filename))


def test_asof_requires_local_availability_and_amendments_do_not_revive(
    service: DeskService,
) -> None:
    library = Library(service.store, clock=lambda: "2026-10-02T00:00:00+00:00")
    old = library.ingest(document(accessed="2026-10-02"))
    assert not library.search(SearchInput(query="cash", as_of="2026-10-01")).citations
    assert library.search(SearchInput(query="cash", as_of="2026-10-02")).citations
    library.clock = lambda: "2026-10-20T00:00:00+00:00"
    amended = library.ingest(
        document(
            edition="2",
            published="2026-10-20",
            accessed="2026-10-20",
            supersedes_id=old.id,
            content="Cash has a corrected accounting definition in this edition.",
        )
    )
    assert {
        p.document_id
        for p in library.search(SearchInput(query="cash", as_of="2026-10-10")).citations
    } == {old.id}
    assert {
        p.document_id for p in library.search(SearchInput(query="cash", as_of=DATE)).citations
    } == {amended.id}
    library.remove(amended.id)
    assert not library.search(SearchInput(query="cash", as_of=DATE)).citations
    assert library.search(SearchInput(query="cash", as_of="2026-10-10")).citations
    with pytest.raises(DomainError, match="removed"):
        library.ingest(document(edition="2"))


def test_unknown_and_stale_sources_stay_explicit(service: DeskService) -> None:
    library = Library(service.store)
    unknown = library.ingest(
        document(published=None, accessed=None, rights="unknown", rights_note="")
    )
    assert unknown.status == "undated" and "Rights remain unknown." in unknown.warnings
    assert not library.search(SearchInput(query="cash", as_of=DATE)).citations
    assert (
        library.search(SearchInput(query="cash", as_of=DATE, include_undated=True))
        .citations[0]
        .status
        == "undated"
    )
    library.remove(unknown.id)
    library.ingest(document(edition="old", published="2025-01-01", accessed=DATE))
    research = ResearchService(service, library)
    answer = asyncio.run(
        research.ask(
            AskInput(request_id="old-evidence", question="Explain basis definition", as_of=DATE)
        )
    )
    assert answer.mode == "refusal" and answer.citations[0].status == "stale"


def test_conflicts_are_not_merged_or_sent_to_model(service: DeskService) -> None:
    library = Library(service.store)
    library.ingest(
        document(claim_key="scope", claim_span="Cash is part of the recorded portfolio.")
    )
    library.ingest(
        document(
            source_key="counter",
            claim_key="scope",
            claim_span="Cash is excluded from this account.",
            content="Cash is excluded from this account. This contradicts the entered definition.",
        )
    )
    answer = asyncio.run(
        ResearchService(service, library).ask(
            AskInput(
                request_id="conflict-case",
                question="Cash definition",
                as_of=DATE,
                use_model=True,
                consent=True,
            )
        )
    )
    assert answer.mode == "refusal" and "disagree" in answer.summary


def test_explicit_review_and_accounting_detail_do_not_create_performance(
    service: DeskService,
) -> None:
    approve_sample(service)
    first = service.desk()
    assert len(first.review.new_facts) == 8 and first.review.reviewed_at is None
    assert service.desk().review == first.review
    request = c.ReviewRequest(expected_sequence=8, expected_dataset_hash=service.dataset_hash)
    assert checkpoint(service, request).new_facts == []
    row = first.portfolio.ledger[-1]
    detail = activity_detail(service, row.event_id)
    assert detail.after_cash.value == "123285.00"
    assert Decimal(detail.after_cash.value) - Decimal(detail.before_cash.value or "0") == Decimal(
        detail.cash_effect.value or "0"
    )
    assert detail.fact.source == row.source
    assert service.desk().portfolio.performance.value is None
    with pytest.raises(DomainError, match="changed"):
        checkpoint(service, request.model_copy(update={"expected_sequence": 7}))


def test_composition_denominator_includes_cash_and_propagates_unknown(service: DeskService) -> None:
    approve_sample(service)
    comp = service.desk().composition
    assert comp.complete and comp.total.value == "284805.00"
    cash = next(p for p in comp.parts if p.id == "CASH")
    assert cash.share_pct == str(
        (Decimal("123285") / Decimal("284805") * 100).quantize(Decimal(".0001"))
    )
    assert next(p for p in comp.parts if p.id == "KOSH-GOLD").amount.status == "stale"
    assert allocation_percentages({"CASH": None, "known": Decimal(100)}) == (
        False,
        {"CASH": None, "known": None},
    )


def test_goal_preview_reversible_month_end_and_draft_separation(service: DeskService) -> None:
    approve_sample(service)
    args = c.GoalPreviewInput(target="500000", monthly="7500", months=24)
    baseline = preview(service, args)
    changed = preview(service, args.model_copy(update={"annual_return": "6"}))
    restored = preview(service, args)
    assert baseline == restored and changed.values != baseline.values
    assert service.desk().goals == []
    goal = service.create_goal(
        c.GoalInput(
            title="Reserve",
            target="500000",
            monthly="7500",
            target_date=baseline.target_date,
            expected_sequence=8,
            expected_dataset_hash=service.dataset_hash,
        )
    )
    assert goal.approved_at is None and goal.calculation.method_version == "kosh-goal-2"
    service.approve_goal(goal.id)
    preview(service, args.model_copy(update={"monthly": "12000"}))
    assert service.desk().goals[0].monthly == "7500"
    from kosh.goals import calculate_goal

    for date, expected in [("2027-01-31", "2027-02-28"), ("2028-01-31", "2028-02-29")]:
        assert target_after_months(date, 1) == expected
        assert (
            calculate_goal(
                target="100",
                target_date=expected,
                monthly="1",
                annual_return="0",
                inflation="0",
                as_of=date,
                current="1",
            )["months"]
            == "1"
        )


@pytest.mark.parametrize(
    "text",
    [
        "daily SMA 10/30 crossover with no costs",
        "SMA 10/30 crossover and buy bitcoin",
        "daily SMA 10/30 crossover from 2026-02-31 split 2026-04-01 to 2026-10-23",
        "RSI 14",
    ],
)
def test_strategy_never_silently_discards_unsupported_clauses(text: str) -> None:
    result = interpret_strategy(text)
    assert result.specification is None and result.unsupported


def test_strategy_confirmation_only_drafts_closed_schema(service: DeskService) -> None:
    interpreted = interpret_strategy("daily SMA 10/30 crossover")
    assert interpreted.specification and interpreted.requires_confirmation
    assert interpreted.specification.commission_bps == "10"
    assert service.desk().experiments == []


def test_typed_missing_values_and_heldout_periods(service: DeskService) -> None:
    tool = ResearchTools(service).read("portfolio", DATE)
    assert next(d for d in tool.data if d.ref == "portfolio:equity").figure.value is None
    approve_sample(service)
    run = service.run(
        service.freeze(
            c.ExperimentInput(
                fast=10, slow=30, start="2025-10-01", split="2026-04-01", end="2026-10-23"
            )
        ).id
    )
    assert run.result
    data = ResearchTools(service).read("experiment", DATE).data
    assert data[-1].period_start == "2026-04-01" and data[-1].figure.as_of == "2026-10-23"
    with pytest.raises(DomainError, match="backdated"):
        ResearchTools(service).read("portfolio", "2026-10-24")


def test_numeric_and_citation_validation_rejects_wrong_sign_unit_date_period(
    service: DeskService,
) -> None:
    approve_sample(service)
    tool = ResearchTools(service).read("portfolio", DATE)
    datum = tool.data[0]
    ref = NumericReference(
        ref=datum.ref,
        value=datum.figure.value or "",
        unit=datum.figure.unit,
        as_of=datum.figure.as_of,
        period_start=datum.period_start,
        period_end=datum.period_end,
    )
    value = ModelExplanation(
        summary="Read the recorded amount.",
        claims=[],
        numerical_references=[ref],
        uncertainty="Synthetic records only.",
    )
    validate_explanation(value, [tool], [])
    for change in [
        {"value": "-284805"},
        {"unit": "USD"},
        {"as_of": "2025-01-01"},
        {"period_start": "2026-01-01"},
        {"ref": "invented"},
    ]:
        with pytest.raises(DomainError):
            validate_explanation(
                value.model_copy(update={"numerical_references": [ref.model_copy(update=change)]}),
                [tool],
                [],
            )
    with pytest.raises(DomainError, match="unchecked"):
        validate_explanation(value.model_copy(update={"summary": "You own 500 INR."}), [tool], [])
    library = Library(service.store)
    library.ingest(document())
    citation = library.search(SearchInput(query="cash", as_of=DATE)).citations[0]
    unrelated = ModelClaim(text="The account is insured.", passage_ids=[citation.passage_id])
    with pytest.raises(DomainError, match="exact span"):
        validate_explanation(value.model_copy(update={"claims": [unrelated]}), [tool], [citation])


class FakeProvider:
    available = True

    def __init__(self, fail: bool = False, delay: bool = False) -> None:
        self.calls = 0
        self.fail = fail
        self.delay = delay

    async def complete(self, context: dict[str, object]) -> ProviderResult:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(60)
        if self.fail:
            raise DomainError("Injected provider failure; no retry.")
        return ProviderResult(
            ModelExplanation(
                summary="Unchecked 42% profit", claims=[], numerical_references=[], uncertainty=""
            ),
            "fake-only",
            80,
            10,
            "0.000105",
        )


def test_consent_failures_numeric_rejection_and_cancellation(service: DeskService) -> None:
    approve_sample(service)
    fake = FakeProvider()
    research = ResearchService(service, Library(service.store), fake)

    def ask(identity: str, **kwargs: object) -> AskInput:
        return AskInput.model_validate(
            {
                "request_id": identity,
                "question": "What do I own?",
                "as_of": DATE,
                "use_model": True,
                **kwargs,
            }
        )

    assert asyncio.run(research.ask(ask("no-consent"))).mode == "unavailable"
    assert fake.calls == 0
    rejected = asyncio.run(research.ask(ask("bad-output", consent=True)))
    assert rejected.mode == "unavailable" and rejected.estimated_cost_usd == "0.000105"
    fake.fail = True
    assert "Injected" in asyncio.run(research.ask(ask("provider-error", consent=True))).reason
    fake.fail = False
    fake.delay = True

    async def cancel() -> None:
        task = asyncio.create_task(research.ask(ask("cancel-me", consent=True)))
        await asyncio.sleep(0.02)
        assert research.cancel("cancel-me")["status"] == "cancellation requested"
        assert (await task).mode == "cancelled"

    asyncio.run(cancel())
    assert len(service.desk().journal) == 0 and not research.running


def test_no_model_saved_answer_deletion_export_and_journal_survive_restart(tmp_path: Path) -> None:
    app = create_app(tmp_path / "book")
    with TestClient(app) as client:
        h = {"X-Kosh-Local": "1"}
        source = client.post("/api/library", json=document().model_dump(), headers=h).json()
        answer = client.post(
            "/api/answers",
            json={
                "request_id": "persisted-answer",
                "question": "Explain cash definition",
                "as_of": DATE,
            },
            headers=h,
        ).json()
        assert answer["mode"] == "deterministic" and answer["explanation"] is None
        saved = client.post(
            "/api/answers/journal",
            json={
                "answer_id": answer["id"],
                "title": "Review cash evidence",
                "body": "I will check these entered definitions before recording a plan.",
                "review_date": DATE,
            },
            headers=h,
        )
        assert saved.status_code == 200
        assert (
            client.get("/api/library/export").json()["documents"][0]["content"] == source["content"]
        )
        assert (
            client.post(f"/api/library/documents/{source['id']}/remove", headers=h).status_code
            == 200
        )
        assert not client.get("/api/library/export").json()["documents"]
        assert client.get(f"/api/library/documents/{source['id']}").status_code == 422
        assert client.get("/api/tools/orders", params={"as_of": DATE}).status_code == 422
    with TestClient(create_app(tmp_path / "book")) as client:
        entry = client.get("/api/desk").json()["journal"][0]
        assert entry["answer_snapshot"]["citations"] == answer["citations"]
        assert client.get("/api/answers").json()[0] == answer
    with app.state.service.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM passage_search").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM research_answers")


def test_optional_provider_disabled_without_explicit_server_enable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KOSH_MODEL_ENABLED", raising=False)
    assert not OpenAIExplanation().available


def test_all_sample_editions_ingest_and_keep_exact_conflict_labels(service: DeskService) -> None:
    library = Library(service.store)
    assert len(load_sample_library(library)) == 8
    assert len(load_sample_library(library)) == 8
    assert library.search(SearchInput(query="expense ratio KOSH-EQUITY", as_of=DATE)).conflicts


def test_only_explicit_disabled_provider_modules_import_an_outbound_client() -> None:
    import ast

    root = Path(__file__).resolve().parents[1] / "kosh"
    clients = {"httpx", "requests", "aiohttp", "socket", "openai", "anthropic"}
    for source in root.glob("*.py"):
        imports = []
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.Import):
                imports += [
                    a.name if a.name.startswith("urllib.") else a.name.split(".")[0]
                    for a in node.names
                ]
            elif isinstance(node, ast.ImportFrom):
                imports += [
                    (node.module or "")
                    if (node.module or "").startswith("urllib.")
                    else (node.module or "").split(".")[0]
                ]
        assert not (set(imports) & clients) or source.name in {
            "provider.py",
            "assistant_runtime.py",
            "ollama_gateway.py",
        }
        assert not any(v.startswith("urllib.") and v != "urllib.parse" for v in imports)
        assert not set(imports) & {"alpaca", "ccxt", "kiteconnect", "ib_insync"}
    tree = ast.parse((root / "research_tools.py").read_text())
    called = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert not called & {
        "approve",
        "approve_goal",
        "create_goal",
        "create_decision",
        "freeze",
        "run",
        "execute",
        "transaction",
    }


def test_unicode_spans_and_utf8_hash_remain_exact(service: DeskService) -> None:
    library = Library(service.store)
    source = library.ingest(
        document(
            content="# A source 🌱\n\nCash 🌏 is included.\n\nBasis remains unknown when absent."
        )
    )
    citation = library.search(SearchInput(query="basis", as_of=DATE)).citations[0]
    assert source.content[citation.start : citation.end] == citation.text
    assert citation.content_hash == hashlib.sha256(source.content.encode("utf8")).hexdigest()


def test_optional_http_adapter_uses_fixed_host_strict_output_and_no_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx
    from kosh import provider

    monkeypatch.setenv("KOSH_MODEL_ENABLED", "1")
    monkeypatch.setenv("KOSH_MODEL_API_KEY", "fake-unit-test-only")
    requests = []

    async def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = json.loads(request.content)
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert body["text"]["format"]["strict"] and body["store"] is False
        assert body["max_output_tokens"] == 600 and "tools" not in body
        return httpx.Response(503, json={"error": "do not reflect private response"})

    original = httpx.AsyncClient

    def fake_client(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return original(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(provider.httpx, "AsyncClient", fake_client)
    with pytest.raises(DomainError, match="refused"):
        asyncio.run(provider.OpenAIExplanation().complete({"question": "local test"}))
    assert len(requests) == 1
    with pytest.raises(DomainError, match="bounded"):
        asyncio.run(provider.OpenAIExplanation().complete({"question": "x" * 10000}))
    assert len(requests) == 1


def test_review_comparison_replays_cash_and_only_new_events(service: DeskService) -> None:
    approve_sample(service)
    tools = ResearchTools(service)
    initial = tools.read("changes", DATE)
    assert (
        next(d for d in initial.data if d.ref == "changes:cash_before").figure.status == "missing"
    )
    checkpoint(
        service, c.ReviewRequest(expected_sequence=8, expected_dataset_hash=service.dataset_hash)
    )
    batch = stage(service, "correction-v1.csv", "snapshot-correction-v1.csv")
    service.approve(batch.id, c.ApprovalRequest(rows=[2]))
    data = {d.ref: d.figure for d in tools.read("changes", DATE).data}
    assert data["changes:cash_before"].value == "123285.00"
    assert data["changes:cash_after"].value == "123290.00"
    assert data["changes:external_net"].value == "0.00"
    assert data["changes:new_facts"].value == "1"
    assert len(service.desk().review.new_facts) == 1


def test_undated_availability_question_refuses_irrelevant_dated_hit(service: DeskService) -> None:
    library = Library(service.store)
    library.ingest(
        document(content="A reported observation can disagree with a reconstructed amount.")
    )
    # The original false hit remains in evaluation-initial.json; metadata scope now excludes it.
    assert not library.search(SearchInput(query="undated observation", as_of=DATE)).citations
    answer = asyncio.run(
        ResearchService(service, library).ask(
            AskInput(request_id="unknown-date-policy", question="undated observation", as_of=DATE)
        )
    )
    assert answer.mode == "refusal" and "cannot establish" in answer.reason


@pytest.mark.parametrize("case", ["list", "nested-shape", "negative-usage", "valid"])
def test_http_provider_contract_shapes_fail_safely(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from kosh import provider

    monkeypatch.setenv("KOSH_MODEL_ENABLED", "1")
    monkeypatch.setenv("KOSH_MODEL_API_KEY", "fake-contract-test-only")
    explanation = ModelExplanation(
        summary="Inspect the supplied evidence.",
        claims=[],
        numerical_references=[],
        uncertainty="No claim is established here.",
    )
    raw: object = {
        "status": "completed",
        "output": [{"content": [{"type": "output_text", "text": explanation.model_dump_json()}]}],
        "usage": {"input_tokens": 100, "output_tokens": 50},
    }
    if case == "list":
        raw = []
    elif case == "nested-shape":
        raw = {"status": "completed", "output": [7]}
    elif case == "negative-usage":
        raw["usage"]["input_tokens"] = -100
    original = httpx.AsyncClient

    def fake_client(**kwargs):
        return original(
            **kwargs, transport=httpx.MockTransport(lambda request: httpx.Response(200, json=raw))
        )

    monkeypatch.setattr(provider.httpx, "AsyncClient", fake_client)
    if case == "valid":
        result = asyncio.run(provider.OpenAIExplanation().complete({"question": "unit fixture"}))
        assert result.explanation == explanation and result.input_tokens == 100
    else:
        with pytest.raises(DomainError):
            asyncio.run(provider.OpenAIExplanation().complete({"question": "unit fixture"}))


def test_duplicate_import_reports_current_age_and_supersession(
    service: DeskService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import date

    import kosh.library as module

    library = Library(service.store)
    first = library.ingest(document())
    monkeypatch.setattr(module, "today", lambda: date(2028, 10, 25))
    assert library.ingest(document()).status == "stale"
    monkeypatch.setattr(module, "today", lambda: date.fromisoformat(DATE))
    library.ingest(document(edition="2", supersedes_id=first.id))
    assert library.ingest(document()).status == "superseded"
