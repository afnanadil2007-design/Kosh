import ast
import json
from pathlib import Path

from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.storage import MIGRATIONS


def test_explicit_routes_local_boundary_and_no_execution(tmp_path: Path) -> None:
    app = create_app(tmp_path / "api")
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/desk", headers={"Host": "evil.example"}).status_code == 403
        assert (
            client.get("/api/desk", headers={"Origin": "https://evil.example"}).status_code == 403
        )
        assert client.post("/api/demo", json={}).status_code == 403
        assert (
            client.post(
                "/api/demo",
                json={},
                headers={"X-Kosh-Local": "1", "Origin": "http://127.0.0.1:8765"},
            ).status_code
            == 200
        )
        for method, path in [
            ("POST", "/api/orders"),
            ("DELETE", "/api/orders/1"),
            ("POST", "/api/brokers"),
            ("POST", "/api/live-trading"),
            ("POST", "/api/register"),
        ]:
            assert client.request(
                method, path, headers={"X-Kosh-Local": "1"}, json={}
            ).status_code in {404, 405}
        reply = client.post(
            "/api/imports",
            json={"private_financial_row": "DO NOT ECHO"},
            headers={"X-Kosh-Local": "1"},
        )
        assert reply.status_code == 422 and "DO NOT ECHO" not in reply.text
        assert client.get("/api/sources/not-a-hash").status_code == 422
    with app.state.service.store.connect() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert not {"orders", "broker_credentials", "live_trading_controls"} & tables
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(MIGRATIONS)


def test_domain_has_no_framework_network_or_execution_dependencies() -> None:
    root = Path(__file__).resolve().parents[1] / "kosh"
    for name in [
        "common.py",
        "ledger.py",
        "goals.py",
        "lab.py",
        "portfolio_lab.py",
        "downside.py",
        "strategy_dsl.py",
        "portfolio_metrics.py",
        "paper_risk.py",
    ]:
        tree = ast.parse((root / name).read_text())
        for node in ast.walk(tree):
            imports = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert not any(
                value.split(".")[0]
                in {
                    "fastapi",
                    "pydantic",
                    "sqlite3",
                    "httpx",
                    "requests",
                    "socket",
                    "anthropic",
                    "alpaca",
                }
                for value in imports
            )
    requirements = json.loads((root.parents[1] / "frontend/package.json").read_text())
    assert not any("alpaca" in key or "broker" in key for key in requirements["dependencies"])


def test_complete_api_evidence_and_import_persistence_after_restart(tmp_path: Path) -> None:
    directory = tmp_path / "api"
    with TestClient(create_app(directory)) as client:
        statement = client.get("/api/fixtures/statement-v1.csv").text
        snapshot = client.get("/api/fixtures/snapshot-v1.csv").text
        headers = {"X-Kosh-Local": "1"}
        batch = client.post(
            "/api/imports",
            json={"name": "API journey", "statement": statement, "snapshot": snapshot},
            headers=headers,
        )
        assert batch.status_code == 200
        body = batch.json()
        assert client.get("/api/desk").json()["portfolio"]["approved_entries"] == 0
        result = client.post(
            f"/api/imports/{body['id']}/approve",
            json={"rows": [r["row"] for r in body["rows"]]},
            headers=headers,
        )
        assert result.status_code == 200
    with TestClient(create_app(directory)) as restarted:
        portfolio = restarted.get("/api/desk").json()["portfolio"]
        assert portfolio["approved_entries"] == 8
        assert portfolio["equity"]["value"] == "284805.00"
