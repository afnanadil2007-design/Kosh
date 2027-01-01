"""Explicit library and research routes; model output has no write-tool access."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from kosh import contracts as c
from kosh.common import today
from kosh.extraction_tasks import ExtractionTasks
from kosh.research_contracts import (
    AnswerJournalInput,
    AskInput,
    Citation,
    DocumentInput,
    ExtractionInput,
    ExtractionTask,
    LibraryOverview,
    ReindexResult,
    ResearchAnswer,
    SearchInput,
    SearchResult,
    SourceDocument,
    ToolName,
    ToolResult,
)
from kosh.research_service import ResearchService


def research_routes(service: ResearchService) -> APIRouter:
    router = APIRouter(prefix="/api")
    extraction = ExtractionTasks(service.library.store)

    @router.post("/library/extractions", response_model=ExtractionTask)
    async def extract_document(request: ExtractionInput) -> ExtractionTask:
        return await extraction.submit(request)

    @router.get("/library/extractions/{request_id}", response_model=ExtractionTask)
    def extraction_status(request_id: str) -> ExtractionTask:
        return extraction.get(request_id)

    @router.post("/library/extractions/{request_id}/cancel", response_model=ExtractionTask)
    def cancel_extraction(request_id: str) -> ExtractionTask:
        return extraction.cancel(request_id)

    @router.get("/library", response_model=LibraryOverview)
    def overview() -> LibraryOverview:
        return service.overview()

    @router.post("/library", response_model=SourceDocument)
    def ingest(request: DocumentInput) -> SourceDocument:
        return service.library.ingest(request)

    @router.get("/library/documents/{document_id}", response_model=SourceDocument)
    def document(document_id: str) -> SourceDocument:
        return service.library.get(document_id)

    @router.get("/library/passages/{passage_id}", response_model=Citation)
    def passage(passage_id: str) -> Citation:
        return service.library.passage(passage_id)

    @router.get("/library/export")
    def export() -> JSONResponse:
        return JSONResponse(
            {
                "format": "kosh-library-export-1",
                "documents": [d.model_dump() for d in service.library.documents()],
                "policy": (
                    "Contains active and superseded source editions, exact text and "
                    "entered provenance. No credentials. Preserve privately."
                ),
            },
            headers={"Content-Disposition": 'attachment; filename="kosh-library.json"'},
        )

    @router.post("/library/documents/{document_id}/remove")
    def remove(document_id: str) -> dict[str, str]:
        return service.library.remove(document_id)

    @router.post("/library/sample", response_model=LibraryOverview)
    def sample() -> LibraryOverview:
        from kosh.sample_library import load_sample_library

        load_sample_library(service.library)
        return service.overview()

    @router.post("/library/search", response_model=SearchResult)
    def search(request: SearchInput) -> SearchResult:
        return service.library.search(request)

    @router.post("/library/reindex", response_model=ReindexResult)
    def reindex() -> ReindexResult:
        return ReindexResult(passage_count=service.library.reindex())

    @router.get("/tools/{name}", response_model=ToolResult)
    def tool(name: ToolName, as_of: str) -> ToolResult:
        return service.tools.read(name, as_of)

    @router.get("/answers", response_model=list[ResearchAnswer])
    def answers() -> list[ResearchAnswer]:
        return service.answers()

    @router.post("/answers", response_model=ResearchAnswer)
    async def ask(request: AskInput) -> ResearchAnswer:
        return await service.ask(request)

    @router.post("/answers/{request_id}/cancel")
    async def cancel(request_id: str) -> dict[str, str]:
        return service.cancel(request_id)

    @router.post("/answers/journal", response_model=c.Journal)
    def journal(request: AnswerJournalInput) -> c.Journal:
        return service.desk.create_decision(
            c.JournalInput(
                title=request.title,
                body=request.body,
                decision_date=today().isoformat(),
                review_date=request.review_date,
                answer_id=request.answer_id,
            )
        )

    return router
