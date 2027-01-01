"""Explicit local HTTP surface; optional explanation is isolated behind consent."""

import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response

from kosh import contracts as c
from kosh.common import DomainError
from kosh.companion_assistant import assistant_routes
from kosh.companion_routes import companion_routes
from kosh.companion_service import CompanionService
from kosh.desk import DeskService
from kosh.insight_routes import insight_routes
from kosh.investor_memory import memory_routes
from kosh.library import Library
from kosh.memory_erasure import erasure_routes
from kosh.paper_routes import paper_routes
from kosh.portfolio_actions import action_routes
from kosh.portfolio_research import portfolio_research_routes
from kosh.ports import ResearchRepository
from kosh.provider import LocalOnlyExplanation
from kosh.request_limits import RequestBodyLimit
from kosh.research_routes import research_routes
from kosh.research_service import ResearchService
from kosh.standing import Quota
from kosh.storage import SQLiteStore
from kosh.workspace import workspace_routes


def create_app(
    directory: Path | None = None,
    *,
    demo: bool = False,
    phone_demo: tuple[str, str] | None = None,
    iq: tuple[Quota, str] | None = None,
) -> FastAPI:
    if iq and (phone_demo or not directory):
        raise DomainError("IQ requires an explicit loopback synthetic directory.")
    os.umask(0o077)
    store = SQLiteStore(directory or Path(os.environ.get("KOSH_DATA_DIR", ".local/kosh")))
    desk_service = DeskService(store)
    service: ResearchRepository = desk_service
    app = FastAPI(
        title="Kosh private investing companion",
        version="3.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.add_middleware(RequestBodyLimit)
    app.state.service = service
    research_service = ResearchService(desk_service, Library(store), LocalOnlyExplanation())
    app.state.research = research_service

    @app.middleware("http")
    async def local_boundary(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        authority = request.headers.get("host", "")
        host = authority.split(":")[0]
        origin = request.headers.get("origin")
        remote = request.client.host if request.client else ""
        phone = phone_demo is not None and (authority, remote) == phone_demo
        loopback = host in {"localhost", "127.0.0.1", "testserver"} and remote in {
            "127.0.0.1",
            "::1",
            "testclient",
        }
        if not (loopback or phone):
            return JSONResponse(
                {"error": "Kosh accepts local loopback access only."}, status_code=403
            )
        if origin and (
            origin != f"http://{authority}"
            if phone
            else not re.fullmatch(r"http://(127\.0\.0\.1|localhost)(:\d+)?", origin)
        ):
            return JSONResponse({"error": "Cross-site access is refused."}, status_code=403)
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.headers.get("x-kosh-local") != "1"
        ):
            return JSONResponse({"error": "Local request header is required."}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "Cross-site access is refused."}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'"
            " data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none';"
            " base-uri 'self'; form-action 'self'"
        )
        return response

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Do not echo the request body: validation errors may contain private financial rows.
        return JSONResponse(
            {
                "error": "Check the required fields and their bounds.",
                "fields": [".".join(map(str, item["loc"])) for item in exc.errors()],
            },
            status_code=422,
        )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "mode": "local-only", "engine": "kosh-daily-1.0"}

    @app.get("/api/desk", response_model=c.Desk)
    def desk() -> c.Desk:
        return service.desk()

    @app.post("/api/imports", response_model=c.Batch)
    def stage(payload: c.ImportRequest) -> c.Batch:
        return service.stage(payload)

    @app.post("/api/imports/{batch_id}/approve", response_model=c.Batch)
    def approve(batch_id: str, payload: c.ApprovalRequest) -> c.Batch:
        return service.approve(batch_id, payload)

    @app.post("/api/imports/{batch_id}/acknowledge", response_model=c.Batch)
    def acknowledge(batch_id: str, payload: c.AcknowledgeRequest) -> c.Batch:
        return service.acknowledge(batch_id, payload)

    @app.get("/api/sources/{digest}", response_class=PlainTextResponse)
    def source(digest: str) -> str:
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise DomainError("Source hash is invalid.")
        path = store.sources / f"{digest}.csv"
        if not path.exists():
            raise DomainError("Private source was not found.")
        return path.read_text()

    @app.get("/api/fixtures/{name}", response_class=PlainTextResponse)
    def fixture(name: str) -> str:
        allowed = {
            "statement-v1.csv",
            "snapshot-v1.csv",
            "troublesome-v1.csv",
            "snapshot-conflict-v1.csv",
            "correction-v1.csv",
            "snapshot-correction-v1.csv",
            "unknown-cash-v1.csv",
            "snapshot-unknown-cash-v1.csv",
        }
        if name not in allowed:
            raise DomainError("Sample fixture was not found.")
        return (service.fixtures / name).read_text()

    @app.get("/api/sample-report", response_class=PlainTextResponse)
    def sample_report() -> str:
        return (service.fixtures / "sample-research.md").read_text()

    @app.post("/api/goals", response_model=c.Goal)
    def create_goal(payload: c.GoalInput) -> c.Goal:
        return service.create_goal(payload)

    @app.post("/api/goals/{goal_id}/approve", response_model=c.Goal)
    def approve_goal(goal_id: str) -> c.Goal:
        return service.approve_goal(goal_id)

    @app.post("/api/research", response_model=c.Research)
    def research(payload: c.ResearchInput) -> c.Research:
        return service.create_research(payload)

    @app.post("/api/journal", response_model=c.Journal)
    def decision(payload: c.JournalInput) -> c.Journal:
        return service.create_decision(payload)

    @app.post("/api/experiments/freeze", response_model=c.Experiment)
    def freeze(payload: c.FreezeRequest) -> c.Experiment:
        return service.freeze(payload.specification)

    @app.post("/api/experiments/run", response_model=c.Experiment)
    def run(payload: c.RunRequest) -> c.Experiment:
        return service.run(payload.run_id)

    @app.post("/api/demo", response_model=c.Desk)
    def load_demo() -> c.Desk:
        batch = service.stage(
            c.ImportRequest(
                name="September–October · Kosh sample",
                statement=(service.fixtures / "statement-v1.csv").read_text(),
                snapshot=(service.fixtures / "snapshot-v1.csv").read_text(),
            )
        )
        service.approve(batch.id, c.ApprovalRequest(rows=[r.row for r in batch.rows if r.fact]))
        return service.desk()

    app.include_router(companion_routes(desk_service))
    app.include_router(paper_routes(store))
    app.include_router(assistant_routes(CompanionService(desk_service), iq=iq))
    app.include_router(memory_routes(CompanionService(desk_service)))
    app.include_router(erasure_routes(CompanionService(desk_service)))
    app.include_router(action_routes(CompanionService(desk_service)))
    app.include_router(portfolio_research_routes(CompanionService(desk_service)))
    app.include_router(workspace_routes(desk_service))
    app.include_router(insight_routes(desk_service))
    app.include_router(research_routes(research_service))

    if demo:
        load_demo()
    dist = Path(
        os.environ.get("KOSH_FRONTEND_DIST")
        or Path(__file__).resolve().parents[2] / "frontend/dist"
    )
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return app
