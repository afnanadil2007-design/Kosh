"""Real SDK stdio reads and local authorization; no model, network or paid provider."""

import asyncio
import hashlib
import json
import os
import sys
from contextlib import closing
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="Install the optional mcp extra for protocol verification")

from kosh.common import DomainError  # noqa: E402
from kosh.companion_service import CompanionService  # noqa: E402
from kosh.desk import DeskService  # noqa: E402
from kosh.mcp_server import (  # noqa: E402
    MAX_OUTPUT_BYTES,
    authorized_service,
    bounded,
    create_server,
)
from kosh.storage import SQLiteStore, decode, encode  # noqa: E402
from mcp import Client, StdioServerParameters  # noqa: E402


def host(tmp_path: Path) -> tuple[CompanionService, Path, str, str]:
    service = CompanionService(DeskService(SQLiteStore(tmp_path / "book")))
    book = service.state()["setup"]["book_id"]
    service.sample("regular", 0)
    token = "synthetic-local-host-token-for-mcp-tests"
    config = tmp_path / "mcp.json"
    config.write_text(
        json.dumps(
            {
                "data": str(service.store.directory),
                "book_id": book,
                "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
            }
        )
    )
    config.chmod(0o600)
    return service, config, token, book


def test_host_authentication_is_required_and_bound_to_one_book(tmp_path: Path) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    service, config, token, book = host(tmp_path)
    for invalid in (None, "incorrect-token-which-is-more-than-thirty-two-characters"):
        with pytest.raises(DomainError, match="authentication"):
            authorized_service(config, invalid)
    config.chmod(0o644)
    with pytest.raises(DomainError, match="owner-only"):
        authorized_service(config, token)
    config.chmod(0o600)
    authorized, identity = authorized_service(config, token)
    assert identity == book
    create_server(authorized, identity)
    with pytest.raises(ToolError, match="authorization"):
        create_server(service, "different-book")
    with pytest.raises(ToolError, match="limit"):
        bounded({"content": "x" * MAX_OUTPUT_BYTES})


def test_real_stdio_sdk_roundtrip_validation_and_no_financial_mutation(tmp_path: Path) -> None:
    service, config, token, book = host(tmp_path)
    repo = Path(__file__).resolve().parents[2]
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "kosh.mcp_server", "--config", str(config)],
        env={
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(repo / "backend"),
            "KOSH_MCP_TOKEN": token,
        },
        cwd=repo,
    )
    from fastapi.testclient import TestClient
    from kosh.assistant_runtime import seed_education
    from kosh.library import Library
    from kosh.main import create_app
    from kosh.paper_service import PaperService

    with TestClient(create_app(service.store.directory)) as http:
        headers = {"X-Kosh-Local": "1"}
        portfolio = service.state()
        scenario = http.post(
            "/api/companion/scenarios/context",
            json={
                "kind": "allocation",
                "plan": portfolio["plan"],
                "weights": {"KOSH-EQUITY": "60", "KOSH-GOLD": "20", "Cash": "20"},
                "name": "SDK synthetic allocation",
            },
            headers=headers,
        )
        assert scenario.status_code == 200, scenario.text
        frozen = http.post(
            "/api/companion/experiments",
            json={
                "request_id": "mcp-synthetic-run-v1",
                "dataset_id": "sample",
                "start": "2025-04-01",
                "end": "2026-03-31",
                "initial_cash": "100000",
                "initial_positions": {},
                "target_weights": {"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
                "fast": 5,
                "slow": 20,
                "commission_bps": "10",
                "slippage_bps": "5",
            },
            headers=headers,
        )
        assert frozen.status_code == 200 and frozen.json()["status"] == "completed", frozen.text
    seed_education(Library(service.store))
    account = PaperService(service.store).create_account(
        "SDK synthetic account", "1000", {"KOSH-EQUITY": "10"}, "2026-03-31"
    )
    before = service.state()

    async def run() -> None:
        async with Client(params, read_timeout_seconds=10) as client:
            tools = (await client.list_tools()).tools
            names = {t.name for t in tools}
            assert names == {
                "portfolio_summary",
                "holding",
                "goal",
                "saved_scenario",
                "experiment",
                "search_evidence",
                "paper_history",
            }
            assert all(t.annotations and t.annotations.read_only_hint for t in tools)
            assert all("book_id" not in t.input_schema.get("properties", {}) for t in tools)
            result = await client.call_tool("portfolio_summary")
            assert not result.is_error
            assert result.structured_content is not None
            assert result.structured_content["equity"]["value"] == "235000.00"
            found = await client.call_tool("holding", {"instrument": "KOSH-EQUITY"})
            assert not found.is_error
            no_goal = await client.call_tool("goal")
            assert not no_goal.is_error
            assert no_goal.structured_content["goal"] is None
            for name, arguments, field in [
                ("saved_scenario", {"identity": scenario.json()["id"]}, "scenario"),
                ("search_evidence", {"query": "cash", "as_of": "2026-11-20"}, "citations"),
                ("paper_history", {"account_id": account["id"]}, "orders"),
            ]:
                result = await client.call_tool(name, arguments)
                assert not result.is_error, name
                assert field in result.structured_content
            capped = await client.call_tool("experiment", {"identity": frozen.json()["id"]})
            assert capped.is_error and "exceeds the local read limit" in capped.content[0].text
            for name, arguments in [
                ("execute_sql", {"sql": "SELECT * FROM companion_setup"}),
                ("portfolio_summary", {"book_id": "other-book"}),
                ("portfolio_summary", {"path": "/etc/passwd"}),
                ("holding", {"instrument": "other-book-instrument"}),
                ("paper_history", {"account_id": "other-book-paper"}),
                ("experiment", {"identity": "other-book-run"}),
                ("saved_scenario", {"identity": "other-book-scenario"}),
                ("search_evidence", {"query": "cash", "as_of": "invalid"}),
                ("search_evidence", {"query": "cash", "as_of": "2026-11-01", "limit": 7}),
            ]:
                failed = await client.call_tool(name, arguments)
                assert failed.is_error, (name, failed)

    asyncio.run(run())
    after = service.state()
    for key in ("portfolio", "active_goal", "scenarios", "runs", "profiles", "setup"):
        assert after[key] == before[key]
    assert after["setup"]["book_id"] == book


def test_changed_book_revokes_an_existing_server(tmp_path: Path) -> None:
    service, _, _, book = host(tmp_path)
    server = create_server(service, book)

    async def run() -> None:
        async with Client(server) as client:
            assert not (await client.call_tool("portfolio_summary")).is_error
            with service.store.transaction() as db:
                payload = decode(db.execute("SELECT payload FROM companion_setup").fetchone()[0])
                payload["book_id"] = "replacement-book"
                db.execute("UPDATE companion_setup SET payload=?", (encode(payload),))
            result = await client.call_tool("portfolio_summary")
            assert result.is_error

    asyncio.run(run())
    with closing(service.store.connect()) as db:
        assert db.execute("SELECT count(*) FROM account_observations").fetchone()[0] > 0


def test_protocol_cancellation_keeps_connection_and_book_usable(tmp_path: Path) -> None:
    from mcp.server.context import CallNext, HandlerResult, ServerRequestContext

    service, _, _, book = host(tmp_path)
    server = create_server(service, book)
    before = service.state()["portfolio"]

    async def run() -> None:
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def hold_read(ctx: ServerRequestContext, call_next: CallNext) -> HandlerResult:
            if ctx.method == "tools/call" and (ctx.params or {}).get("name") == "holding":
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            return await call_next(ctx)

        server.middleware.append(hold_read)
        async with Client(server) as client:
            pending = asyncio.create_task(
                client.call_tool("holding", {"instrument": "KOSH-EQUITY"})
            )
            await asyncio.wait_for(started.wait(), 2)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            await asyncio.wait_for(cancelled.wait(), 2)
            assert not (await client.call_tool("portfolio_summary")).is_error

    asyncio.run(run())
    assert service.state()["portfolio"] == before
