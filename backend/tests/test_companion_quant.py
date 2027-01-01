"""Production API + disposable SQLite integration for portfolio experiments/risk."""

from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.portfolio_lab import synthetic_dataset
from test_companion_product import API, approve, post, review, sample, state


def saved_run(client: TestClient, identity: str) -> dict:
    """The full frozen record. The state reply lists tests by a short report."""
    response = client.get(f"{API}/experiments/{identity}")
    assert response.status_code == 200, response.text
    return response.json()


def run_request(current: dict, **changes: object) -> dict:
    return {
        "request_id": str(uuid4()),
        "dataset_id": "sample",
        "goal_id": current["active_goal"]["id"] if current.get("active_goal") else None,
        "start": "2025-04-01",
        "end": "2026-03-31",
        "initial_cash": "100000",
        "initial_positions": {"KOSH-EQUITY": "10", "KOSH-GOLD": "5"},
        "target_weights": {"KOSH-EQUITY": ".7", "KOSH-GOLD": ".3"},
        "commission_bps": "10",
        "slippage_bps": "5",
        "fast": 5,
        "slow": 20,
        **changes,
    }


def dataset_payload(*, missing_bar: bool = False) -> dict:
    dataset = synthetic_dataset(["KOSH-EQUITY", "KOSH-GOLD"])
    bars = list(dataset.bars)
    if missing_bar:
        bars.pop(300)
    csv = "date,instrument,open,close\n" + "\n".join(
        f"{b.date},{b.instrument},{b.open},{b.close}" for b in bars
    )
    manifest = {k: v for k, v in asdict(dataset).items() if k != "bars"}
    return {"manifest": manifest, "csv": csv}


def test_portfolio_experiment_persists_complete_comparison_and_point_details(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "quant"
    app = create_app(directory)
    with TestClient(app) as client:
        sample(client)
        review(client)
        approved = approve(client)
        assert approved.status_code == 200, approved.text
        before = state(client)
        request = run_request(before)
        response = post(client, "/experiments", request)
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["status"] == "completed", run.get("error")
        assert run["id"] and run["error"] is None
        frozen = run["specification"]
        assert frozen["goal_id"] == before["active_goal"]["id"]
        assert frozen["initial_positions"] == request["initial_positions"]
        assert frozen["target_weights"] == request["target_weights"]
        assert frozen["portfolio_snapshot"] == before["portfolio"]
        assert frozen["dataset_snapshot"]["synthetic"] is True
        assert len(frozen["dataset_hash"]) == 64
        result = run["result"]
        assert set(result["families"]) == {"sma", "rebalance"}
        assert result["baseline"]["family"] == "buy_hold"
        assert result["dataset"]["synthetic"] is True
        assert result["specification"]["starting_resources"].startswith("hypothetical")
        all_runs = [*result["families"].values(), result["baseline"]]
        assert len({variant["initial"] for variant in all_runs}) == 1
        assert all(variant["curve"][0]["date"] == request["start"] for variant in all_runs)
        assert all(variant["curve"][-1]["date"] == request["end"] for variant in all_runs)
        assert any(variant["fills"] for variant in all_runs)
        for variant in all_runs:
            for point in variant["curve"]:
                assert "cash" in point and "positions" in point and "next_orders" in point
                assert all(order["signal_date"] < point["date"] for order in point["orders"])
                assert all(order["rule"] for order in point["orders"])
        after = state(client)
        assert after["portfolio"] == before["portfolio"]
        assert after["goals"] == before["goals"]
        assert after["setup"] == before["setup"]
        repeat = post(client, "/experiments", request)
        assert repeat.status_code == 200
        assert repeat.json() == run
        assert len(state(client)["runs"]) == 1
        with closing(app.state.service.store.connect()) as db:
            assert db.execute("SELECT COUNT(*) FROM companion_runs").fetchone()[0] == 1
            assert (
                db.execute(
                    "SELECT COUNT(*) FROM companion_snapshots WHERE kind='scenario'"
                ).fetchone()[0]
                == 0
            )
    with TestClient(create_app(directory)) as client:
        listed = state(client)["runs"][0]
        assert (listed["id"], listed["status"]) == (run["id"], "completed")
        assert saved_run(client, run["id"]) == run


def test_changed_experiment_request_id_is_not_silently_reinterpreted(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "request-conflict")) as client:
        current = sample(client)
        request = run_request(current)
        original = post(client, "/experiments", request)
        assert original.status_code == 200, original.text
        changed = post(client, "/experiments", {**request, "initial_cash": "200000"})
        assert changed.status_code in {409, 422}, (
            f"Changed configuration reused request id; status={changed.status_code}"
        )
        assert len(state(client)["runs"]) == 1
        assert saved_run(client, original.json()["id"])["result"] == original.json()["result"]


@pytest.mark.parametrize("bad", ["goal", "asset", "dataset"])
def test_unknown_goal_asset_and_dataset_reject_without_run(tmp_path: Path, bad: str) -> None:
    with TestClient(create_app(tmp_path / bad)) as client:
        current = sample(client)
        changes = {
            "goal": {"goal_id": "not-in-this-book"},
            "asset": {"target_weights": {"UNOBSERVED": "1"}},
            "dataset": {"dataset_id": "not-in-this-book"},
        }[bad]
        reply = post(client, "/experiments", run_request(current, **changes))
        assert reply.status_code == 422, reply.text
        assert state(client)["runs"] == []
        assert state(client)["portfolio"] == current["portfolio"]


def test_invalid_window_records_failed_immutable_spec_without_financial_write(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(tmp_path / "failed-run")) as client:
        current = sample(client)
        request = run_request(current, start="2025-01-02")
        reply = post(client, "/experiments", request)
        assert reply.status_code == 200, reply.text
        failed = reply.json()
        assert failed["status"] == "failed"
        assert failed["result"] is None and "warmup" in failed["error"].lower()
        assert failed["specification"]["start"] == request["start"]
        assert post(client, "/experiments", request).json() == failed
        assert state(client)["portfolio"] == current["portfolio"]


def test_imported_daily_dataset_registry_identity_reimport_and_usable_run(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "dataset")) as client:
        current = sample(client)
        payload = dataset_payload()
        imported = post(client, "/datasets", payload)
        assert imported.status_code == 200, imported.text
        identity = imported.json()["id"]
        assert len(identity) == 64
        assert post(client, "/datasets", payload).json()["id"] == identity
        catalog = client.get(f"{API}/datasets")
        assert catalog.status_code == 200, catalog.text
        entries = catalog.json()["imported"]
        assert len(entries) == 1
        assert entries[0]["id"] == identity
        assert entries[0]["bars"] is None
        # The Studio needs to know which holdings these prices cover.
        assert entries[0]["instruments"] == ["KOSH-EQUITY", "KOSH-GOLD"]
        run = post(client, "/experiments", run_request(current, dataset_id=identity))
        assert run.status_code == 200, run.text
        assert run.json()["status"] == "completed", run.json()["error"]


def test_missing_price_history_records_failure_without_fabricated_fill(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "gap")) as client:
        current = sample(client)
        imported = post(client, "/datasets", dataset_payload(missing_bar=True))
        assert imported.status_code == 200, imported.text
        reply = post(client, "/experiments", run_request(current, dataset_id=imported.json()["id"]))
        assert reply.status_code == 200, reply.text
        failed = reply.json()
        assert failed["status"] == "failed" and failed["result"] is None
        assert "missing daily bars" in failed["error"].lower()
        assert state(client)["portfolio"] == current["portfolio"]


@pytest.mark.parametrize("bad", ["schema", "license", "adjustment", "currency"])
def test_daily_import_schema_license_actions_and_currency_gate(tmp_path: Path, bad: str) -> None:
    with TestClient(create_app(tmp_path / f"import-{bad}")) as client:
        payload = dataset_payload()
        if bad == "schema":
            payload["csv"] = "date,symbol,price\n2026-01-01,X,100"
        if bad == "license":
            payload["manifest"]["license"] = ""
        if bad == "adjustment":
            payload["manifest"].update(synthetic=False, adjustment="dividend-adjusted")
        if bad == "currency":
            payload["manifest"]["currency"] = "USD"
        reply = post(client, "/datasets", payload)
        assert reply.status_code == 422, reply.text
        assert client.get(f"{API}/datasets").json()["imported"] == []


def test_risk_endpoint_is_separately_evaluated_diagnostic_with_live_gate(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "risk")) as client:
        current = sample(client)
        reply = client.get(f"{API}/risk")
        assert reply.status_code == 200, reply.text
        report = reply.json()
        assert report["synthetic"] is True
        assert report["final"]["status"] == "sealed"
        assert report["live_portfolio_estimate"]["status"] == "blocked"
        assert report["live_portfolio_estimate"]["value"] is None
        assert report["training"]["n"] >= 80
        assert set(report["development"]["models"]) == {
            "learned_linear_quantile",
            "expanding_quantile",
            "rolling_quantile",
        }
        assert report["development"]["n"] >= 30
        assert state(client)["portfolio"] == current["portfolio"]
        assert state(client)["runs"] == []
