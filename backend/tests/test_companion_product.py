"""Actual API journeys against disposable SQLite books, never browser fixtures."""

import csv
import io
import shutil
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kosh.companion_responses import CompanionPortfolio
from kosh.main import create_app
from kosh.sources import CSV_FIELDS

LOCAL = {"X-Kosh-Local": "1"}
API = "/api/companion"
ISIN = "ISIN:INE009A01021"


def post(client: TestClient, path: str, payload: dict):
    return client.post(f"{API}{path}", json=payload, headers=LOCAL)


def state(client: TestClient) -> dict:
    reply = client.get(API)
    assert reply.status_code == 200, reply.text
    return reply.json()


def sample(client: TestClient, persona: str = "regular") -> dict:
    current = state(client)
    reply = post(
        client,
        "/sample",
        {
            "persona": persona,
            "example_plan": True,
            "expected_revision": current["setup"]["revision"],
        },
    )
    assert reply.status_code == 200, reply.text
    return reply.json()


def setup_step(
    client: TestClient, step: int, *, draft: dict | None = None, profile: dict | None = None
):
    current = state(client)["setup"]
    return post(
        client,
        "/setup",
        {
            "expected_revision": current["revision"],
            "step": step,
            "draft": draft or current["draft"],
            "profile": profile or current["profile"],
        },
    )


def review(client: TestClient, *, draft: dict | None = None) -> dict:
    for step in (3, 4, 5):
        reply = setup_step(client, step, draft=draft)
        assert reply.status_code == 200, reply.text
    return state(client)


def approve(
    client: TestClient,
    *,
    plan: dict | None = None,
    request_id="approve-test-0001",
    acknowledge_stale=True,
):
    current = state(client)
    return post(
        client,
        "/goals/approve",
        {
            "expected_revision": current["setup"]["revision"],
            "plan": plan or current["setup"]["draft"],
            "profile": current["setup"]["profile"],
            "request_id": request_id,
            "acknowledge_stale": acknowledge_stale,
        },
    )


def source_csv(rows: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "version": "kosh-observation-v1",
                "account_id": "account-a",
                "effective_at": "2026-10-26",
                "currency": "INR",
                **row,
            }
        )
    return buffer.getvalue()


def stage(client: TestClient, rows: list[dict], *, source="statement-a", account="account-a"):
    return post(
        client,
        "/sources",
        {
            "text": source_csv(rows),
            "provider": "documented-test-source",
            "source_id": source,
            "account_id": account,
            "captured_at": "2026-10-27T12:00:00Z",
        },
    )


def accept(client: TestClient, batch: dict, *, acknowledge=True):
    return post(
        client,
        f"/sources/{batch['id']}/approve",
        {
            "acknowledge_partial": acknowledge,
        },
    )


def test_fresh_welcome_private_setup_observations_before_questions_and_refresh(tmp_path: Path):
    directory = tmp_path / "fresh"
    with TestClient(create_app(directory)) as client:
        fresh = state(client)
        assert fresh["setup"]["step"] == 0 and not fresh["setup"]["complete"]
        assert fresh["portfolio"]["holdings"] == []
        assert not fresh["provider"]["available"]
        assert not fresh["sample"]
        assert setup_step(client, 1).status_code == 200
        observed = sample(client)
        assert observed["sample"] and observed["setup"]["step"] == 2
        assert len(observed["portfolio"]["holdings"]) == 2
        assert observed["portfolio"]["cash"]["value"] == "25000.00"
        assert observed["portfolio"]["equity"]["value"] == "235000.00"
        assert observed["pattern"]["value"] == "regular"
        assert observed["setup"]["profile"]["pattern"] == "unsure"
        assert not observed["profiles"] and not observed["goals"]
        assert observed["portfolio"]["performance"]["value"] is None
        draft = {**observed["setup"]["draft"], "title": "Study abroad", "target": "1800000"}
        assert setup_step(client, 3, draft=draft).status_code == 200
        assert setup_step(client, 2).status_code == 200
        before = state(client)
    with TestClient(create_app(directory)) as client:
        after = state(client)
        assert after["setup"] == before["setup"]
        assert after["setup"]["draft"]["title"] == "Study abroad"
        assert after["setup"]["step"] == 2
        assert not after["active_goal"]


def test_setup_can_explicitly_continue_without_records_and_add_them_later(tmp_path: Path):
    directory = tmp_path / "empty-start"
    with TestClient(create_app(directory)) as client:
        assert setup_step(client, 1).status_code == 200
        assert setup_step(client, 2).status_code == 422
        revision = state(client)["setup"]["revision"]
        payload = {"expected_revision": revision}
        skipped = post(client, "/setup/skip-source", payload)
        assert skipped.status_code == 200
        started = skipped.json()
        assert post(client, "/setup/skip-source", payload).json()["setup"] == started["setup"]
        assert started["setup"]["mode"] == "empty" and started["setup"]["step"] == 2
        assert started["portfolio"]["cash"]["value"] is None
        assert setup_step(client, 1).status_code == 200
        assert setup_step(client, 2).status_code == 200
        for step in (3, 4, 5):
            assert setup_step(client, step).status_code == 200
        setup = state(client)["setup"]
        assert (
            post(
                client,
                "/finish",
                {"expected_revision": setup["revision"], "profile": setup["profile"]},
            ).status_code
            == 200
        )
    with TestClient(create_app(directory)) as client:
        started = state(client)
        assert started["setup"]["complete"] and not started["active_goal"]
        assert started["portfolio"]["approved_entries"] == 0
        staged = stage(client, [{"kind": "cash", "amount": "1234"}]).json()
        discarded = post(client, f"/sources/{staged['id']}/discard", {})
        assert discarded.status_code == 200
        assert not state(client)["sources"]
        assert accept(client, staged).status_code == 422
        staged = stage(client, [{"kind": "cash", "amount": "1234"}]).json()
        assert accept(client, staged).status_code == 200
        imported = state(client)
        assert imported["setup"]["complete"] and imported["setup"]["mode"] == "import"
        assert imported["portfolio"]["cash"]["value"] == "1234.00"
        assert post(client, f"/sources/{staged['id']}/discard", {}).status_code == 422


def test_quick_sample_opens_an_isolated_portfolio_without_accepting_a_goal(tmp_path: Path):
    with TestClient(create_app(tmp_path / "quick-sample")) as client:
        initial = state(client)
        payload = {
            "persona": "combined",
            "expected_revision": initial["setup"]["revision"],
            "open_overview": True,
        }
        assert post(client, "/sample", {**payload, "example_plan": True}).status_code == 422
        assert post(client, "/sample", {**payload, "persona": "regular"}).status_code == 422
        staged = stage(client, [{"kind": "cash", "amount": "1234"}]).json()
        assert post(client, "/sample", payload).status_code == 422
        assert post(client, "/sample", {**payload, "open_overview": False}).status_code == 422
        assert post(client, f"/sources/{staged['id']}/discard", {}).is_success
        import base64

        extraction = client.post(
            "/api/library/extractions",
            json={
                "request_id": "review-pending-local-source",
                "filename": "reference.txt",
                "data_base64": base64.b64encode(b"Private example for inspection.").decode(),
            },
            headers=LOCAL,
        )
        assert extraction.is_success
        assert post(client, "/sample", payload).status_code == 422
        assert post(client, "/sample", {**payload, "open_overview": False}).status_code == 422
        assert client.post(
            "/api/library/extractions/review-pending-local-source/cancel", json={}, headers=LOCAL
        ).is_success
        opened = post(client, "/sample", payload)
        assert opened.status_code == 200
        book = opened.json()
        assert book["sample"] and book["setup"]["complete"]
        assert book["portfolio"]["equity"]["value"] == "235000.00"
        assert not book["goals"] and not book["active_goal"] and len(book["profiles"]) == 1
        assert post(client, "/sample", payload).json()["profiles"] == book["profiles"]


def test_setup_revision_and_goal_confirmation_are_explicit_and_atomic(tmp_path: Path):
    app = create_app(tmp_path / "approve")
    with TestClient(app) as client:
        observed = sample(client)
        assert approve(client).status_code == 422
        assert not state(client)["goals"] and not state(client)["profiles"]
        stale = post(
            client,
            "/setup",
            {
                "expected_revision": observed["setup"]["revision"] - 1,
                "step": 3,
                "profile": observed["setup"]["profile"],
                "draft": observed["setup"]["draft"],
            },
        )
        assert stale.status_code == 422
        current = review(client)
        over = {**current["setup"]["draft"], "assignments": {"KOSH-EQUITY": "301"}}
        assert approve(client, plan=over).status_code == 422
        assert not state(client)["goals"] and not state(client)["profiles"]
        approval_request = {
            "expected_revision": current["setup"]["revision"],
            "plan": current["setup"]["draft"],
            "profile": current["setup"]["profile"],
            "request_id": "approve-test-0001",
            "acknowledge_stale": True,
        }
        result = post(client, "/goals/approve", approval_request)
        assert result.status_code == 200, result.text
        saved = result.json()
        assert saved["setup"]["complete"] and saved["active_goal"]["approved_at"]
        assert saved["active_goal"]["assignments"] == {"KOSH-EQUITY": "300"}
        assert saved["active_goal"]["assigned_cash"] == "0"
        assert len(saved["profiles"]) == len(saved["goals"]) == 1
        assert saved["active_goal"]["approval_snapshot_id"]
        assert post(client, "/goals/approve", approval_request).status_code == 200
        assert len(state(client)["goals"]) == len(state(client)["profiles"]) == 1
        assert setup_step(client, 4).status_code == 422
    with closing(app.state.service.store.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM companion_approvals").fetchone()[0] == 1


def test_fixed_deadline_survives_delayed_approval_and_clock_advance(tmp_path: Path, monkeypatch):
    import kosh.companion_service as companion

    monkeypatch.setattr(companion, "today", lambda: date(2026, 10, 27))
    monkeypatch.setattr(companion, "now", lambda: "2026-10-27T12:00:00Z")
    directory = tmp_path / "deadline"
    with TestClient(create_app(directory)) as client:
        observed = sample(client)
        deadline = observed["setup"]["draft"]["target_date"]
        assert deadline == "2034-10-27"
        review(client)
        monkeypatch.setattr(companion, "today", lambda: date(2026, 11, 27))
        result = approve(client)
        assert result.status_code == 200, result.text
        saved = result.json()
        approval = saved["active_goal"]
        assert approval["target_date"] == deadline
        assert approval["calculation"]["months"] == "95"
        monkeypatch.setattr(companion, "today", lambda: date(2027, 10, 27))
        current = state(client)
        assert current["active_goal"]["target_date"] == deadline
        assert current["active_goal"]["calculation"]["months"] == "95"
        assert current["goal_status"]["calculation"]["months"] == "84"
    with TestClient(create_app(directory)) as restarted:
        refreshed = state(restarted)
        assert refreshed["active_goal"] == approval
        assert refreshed["goal_status"]["target_date"] == deadline


def test_scenarios_are_reversible_revisions_append_and_no_double_reservation(tmp_path: Path):
    app = create_app(tmp_path / "revisions")
    with TestClient(app) as client:
        sample(client)
        review(client)
        first = approve(client).json()
        old = first["active_goal"]
        plan = {**first["plan"], "monthly": "20000", "target_date": "2035-10-27"}
        scenario = post(client, "/goals/preview", {"plan": plan})
        assert scenario.status_code == 200, scenario.text
        assert scenario.json()["target_date"] == "2035-10-27"
        assert state(client)["active_goal"] == old
        saved = post(client, "/scenarios", {"name": "More each month", "plan": plan})
        assert saved.status_code == 200
        assert saved.json()["active_goal"] == old
        assert saved.json()["scenarios"][0]["status"] == "proposal_only"
        revised = approve(client, plan=plan, request_id="approve-test-0002")
        assert revised.status_code == 200, revised.text
        latest = revised.json()
        assert len(latest["goals"]) == len(latest["profiles"]) == 2
        assert latest["active_goal"]["version"] == 2
        assert latest["active_goal"]["root_id"] == old["root_id"]
        assert next(g for g in latest["goals"] if g["id"] == old["id"]) == old
        new_goal = {**latest["plan"], "root_id": None, "title": "Second goal"}
        blocked = approve(client, plan=new_goal, request_id="approve-second-goal")
        assert blocked.status_code == 422
        assert "assigned" in blocked.json()["error"]
        assert len(state(client)["goals"]) == 2
    with closing(app.state.service.store.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0] == 0


def test_source_acceptance_is_explicit_repeat_is_idempotent_conflicts_atomic(tmp_path: Path):
    app = create_app(tmp_path / "imports")
    rows = [
        {
            "kind": "holding",
            "original_id": "h1",
            "instrument": ISIN,
            "quantity": "10",
            "price": "100",
        },
        {"kind": "cash", "original_id": "c1", "amount": "500"},
    ]
    with TestClient(app) as client:
        staged = stage(client, rows)
        assert staged.status_code == 200, staged.text
        batch = staged.json()
        assert state(client)["portfolio"]["holdings"] == []
        assert accept(client, batch, acknowledge=False).status_code == 422
        accepted = accept(client, batch)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["portfolio"]["equity"]["value"] == "1500.00"
        holding = accepted.json()["portfolio"]["holdings"][0]
        assert "synthetic" not in holding["mark"]["method"].lower()
        assert not any(s.startswith("sample-eod-") for s in holding["mark"]["sources"])
        assert batch["source_hash"] in holding["mark"]["sources"]
        assert accepted.json()["portfolio"]["realized"]["value"] is None
        repeated = stage(client, rows).json()
        assert repeated["id"] == batch["id"]
        assert accept(client, repeated).status_code == 200
        changed = stage(client, [{**rows[0], "quantity": "11"}, rows[1]], source="api-overlap")
        assert changed.status_code == 200
        assert len(changed.json()["conflicts"]) == 1
        before = state(client)["portfolio"]
        rejected = accept(client, changed.json())
        assert rejected.status_code == 422
        assert state(client)["portfolio"] == before
    with closing(app.state.service.store.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM account_observations").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0] == 0
        raw = db.execute(
            "SELECT raw_text FROM observation_batches WHERE id=?", (batch["id"],)
        ).fetchone()[0]
        assert raw == source_csv(rows)


def test_weak_identity_cross_source_overlap_requires_review_not_500_or_double_count(tmp_path: Path):
    with TestClient(create_app(tmp_path / "weak"), raise_server_exceptions=False) as client:
        rows = [{"kind": "holding", "instrument": ISIN, "quantity": "10", "price": "100"}]
        first = stage(client, rows).json()
        assert accept(client, first).status_code == 200
        before = state(client)["portfolio"]
        overlapping = stage(client, rows, source="another-statement")
        assert overlapping.status_code == 200
        rejected = accept(client, overlapping.json())
        assert rejected.status_code == 422, rejected.text
        assert state(client)["portfolio"] == before


def test_missing_prices_missing_cash_and_noninr_never_become_complete_total(tmp_path: Path):
    with TestClient(create_app(tmp_path / "partial")) as client:
        batch = stage(
            client, [{"kind": "holding", "original_id": "h", "instrument": ISIN, "quantity": "10"}]
        ).json()
        accepted = accept(client, batch)
        assert accepted.status_code == 200, accepted.text
        portfolio = accepted.json()["portfolio"]
        assert portfolio["cash"]["value"] is None
        assert portfolio["equity"]["value"] is None
        assert portfolio["holdings"][0]["basis"]["value"] is None
        assert portfolio["holdings"][0]["mark"]["value"] is None
        assert portfolio["performance"]["value"] is None
        currency = stage(
            client,
            [{"kind": "cash", "original_id": "usd-cash", "amount": "50", "currency": "USD"}],
            source="foreign-cash",
        ).json()
        after = accept(client, currency).json()["portfolio"]
        assert after["equity"]["value"] is None
        assert any("FX" in item for item in after["unknowns"])
        assert (
            post(
                client,
                "/goals/preview",
                {
                    "plan": {
                        **state(client)["plan"],
                        "target": "2500000",
                        "target_date": "2034-10-27",
                        "assignments": {ISIN: "10"},
                        "cash": "0",
                    }
                },
            ).json()["current"]
            is None
        )


def test_distinct_accounts_aggregate_holdings_but_keep_provenance_and_cash_scope(tmp_path: Path):
    with TestClient(create_app(tmp_path / "accounts")) as client:
        rows = [
            {
                "kind": "holding",
                "original_id": "h1",
                "instrument": ISIN,
                "quantity": "10",
                "price": "100",
            },
            {"kind": "cash", "original_id": "c1", "amount": "500"},
        ]
        assert accept(client, stage(client, rows).json()).status_code == 200
        rows_b = [{**r, "account_id": "account-b"} for r in rows]
        result = accept(
            client, stage(client, rows_b, source="second-account", account="account-b").json()
        )
        assert result.status_code == 200, result.text
        portfolio = result.json()["portfolio"]
        assert portfolio["holdings"][0]["quantity"] == "20"
        assert portfolio["cash"]["value"] == "1000.00"
        assert portfolio["equity"]["value"] == "3000.00"
        assert len(result.json()["sources"]) == 2


def test_existing_ledger_attachment_preserves_legacy_entries_and_goals(tmp_path: Path):
    app = create_app(tmp_path / "legacy")
    with TestClient(app) as client:
        original = client.post("/api/demo", json={}, headers=LOCAL).json()
        goal = client.post(
            "/api/goals",
            headers=LOCAL,
            json={
                "title": "Legacy education",
                "target": "1000000",
                "target_date": "2035-10-27",
                "monthly": "5000",
            },
        ).json()
        assert client.post(f"/api/goals/{goal['id']}/approve", headers=LOCAL).status_code == 200
        before = client.get("/api/desk").json()
        current = state(client)
        assert current["has_legacy"] and current["setup"]["mode"] == "unselected"
        attached = post(client, "/attach", {})
        assert attached.status_code == 200, attached.text
        assert attached.json()["setup"]["complete"]
        assert attached.json()["active_goal"]["id"] == goal["id"]
        assert client.get("/api/desk").json() == before
        rejected_sample = post(
            client,
            "/sample",
            {
                "persona": "regular",
                "example_plan": True,
                "expected_revision": attached.json()["setup"]["revision"],
            },
        )
        assert rejected_sample.status_code == 422
        assert client.get("/api/desk").json()["portfolio"] == original["portfolio"]


def test_irregular_persona_keeps_pattern_tentative_and_reports_stale_quote(tmp_path: Path):
    with TestClient(create_app(tmp_path / "irregular")) as client:
        current = sample(client, "irregular")
        assert current["pattern"]["value"] == "irregular"
        assert current["setup"]["profile"]["pattern"] == "unsure"
        assert current["setup"]["draft"]["monthly"] == "0"
        assert not current["schedules"]
        gold = next(h for h in current["portfolio"]["holdings"] if h["instrument"] == "KOSH-GOLD")
        assert gold["mark"]["status"] == "stale"
        assert gold["mark"]["as_of"] < current["as_of"]
        assert gold["basis"]["value"] == "200000.00"
        assert current["portfolio"]["performance"]["value"] is None


def test_backfill_does_not_rewrite_newer_observations_or_approved_goal(tmp_path: Path):
    with TestClient(create_app(tmp_path / "backfill")) as client:
        rows = [
            {
                "kind": "holding",
                "original_id": "current-h",
                "instrument": ISIN,
                "quantity": "10",
                "price": "100",
            },
            {"kind": "cash", "original_id": "current-c", "amount": "500"},
        ]
        accepted = accept(client, stage(client, rows).json())
        assert accepted.status_code == 200
        draft = {
            **state(client)["plan"],
            "target": "2500000",
            "target_date": "2034-10-27",
            "assignments": {ISIN: "10"},
            "cash": "0",
        }
        review(client, draft=draft)
        saved = approve(client).json()["active_goal"]
        historical = [
            {
                "kind": "holding",
                "original_id": "old-h",
                "instrument": ISIN,
                "quantity": "7",
                "price": "80",
                "effective_at": "2026-09-01",
            },
            {"kind": "cash", "original_id": "old-c", "amount": "10", "effective_at": "2026-09-01"},
        ]
        result = accept(client, stage(client, historical, source="historical-backfill").json())
        assert result.status_code == 200, result.text
        current = result.json()
        assert current["portfolio"]["holdings"][0]["quantity"] == "10"
        assert current["portfolio"]["holdings"][0]["mark"]["value"] == "100.00"
        assert current["portfolio"]["cash"]["value"] == "500.00"
        assert current["active_goal"] == saved
        assert len(current["goals"]) == 1
        assert len(current["sources"]) == 2


def test_a_record_with_a_time_counts_from_the_day_in_india(tmp_path: Path):
    # Late on the 25th in UTC is already the 26th in India.
    rows = [
        {"kind": "holding", "instrument": ISIN, "quantity": "2", "price": "1500"},
        {"kind": "cash", "amount": "5000"},
    ]
    with TestClient(create_app(tmp_path / "timed")) as client:
        assert setup_step(client, 1).status_code == 200
        late = [{**row, "effective_at": "2026-10-25T19:30:00+00:00"} for row in rows]
        assert accept(client, stage(client, late).json()).status_code == 200
        book = state(client)["portfolio"]
        assert book["cash"]["as_of"] == "2026-10-26"
        assert book["holdings"][0]["market_value"]["as_of"] == "2026-10-26"


def test_conflicting_same_date_snapshot_or_quote_cannot_silently_win_by_import_order(
    tmp_path: Path,
):
    with TestClient(create_app(tmp_path / "snapshot-conflict")) as client:
        rows = [
            {
                "kind": "holding",
                "original_id": "hold-source-a",
                "instrument": ISIN,
                "quantity": "10",
                "price": "100",
            },
            {"kind": "cash", "original_id": "cash-source-a", "amount": "500"},
        ]
        assert accept(client, stage(client, rows).json()).status_code == 200
        original = state(client)["portfolio"]
        conflict = [
            {
                "kind": "holding",
                "original_id": "hold-source-b",
                "instrument": ISIN,
                "quantity": "20",
                "price": "100",
            }
        ]
        staged = stage(client, conflict, source="overlapping-snapshot").json()
        rejected = accept(client, staged)
        assert rejected.status_code == 422, rejected.text
        assert state(client)["portfolio"] == original
        quote = [
            {"kind": "quote", "original_id": "quote-disagrees", "instrument": ISIN, "price": "200"}
        ]
        staged_quote = stage(client, quote, source="overlapping-quote").json()
        rejected_quote = accept(client, staged_quote)
        assert rejected_quote.status_code == 422, rejected_quote.text[:300]
        assert state(client)["portfolio"] == original


def test_idempotency_key_reuse_with_different_goal_is_reviewable_conflict(tmp_path: Path):
    with TestClient(create_app(tmp_path / "request-conflict")) as client:
        sample(client)
        review(client)
        approved = approve(client).json()
        wrong = {**approved["plan"], "monthly": "9999"}
        reply = approve(client, plan=wrong)
        assert reply.status_code == 422, reply.text[:300]
        after = state(client)
        assert after["active_goal"] == approved["active_goal"]
        assert len(after["goals"]) == len(after["profiles"]) == 1


def test_daily_experiment_api_freezes_portfolio_goal_and_does_not_post_transactions(tmp_path: Path):
    app = create_app(tmp_path / "simulation")
    with TestClient(app) as client:
        sample(client)
        review(client)
        current = approve(client).json()
        original = current["portfolio"]
        request = {
            "request_id": "sim-api-test-001",
            "goal_id": current["active_goal"]["id"],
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
        }
        response = post(client, "/experiments", request)
        assert response.status_code == 200, response.text[:300]
        run = response.json()
        assert run["status"] == "completed", run["error"]
        assert set(run["result"]["families"]) == {"sma", "rebalance"}
        assert run["result"]["baseline"]["family"] == "buy_hold"
        frozen = CompanionPortfolio.model_validate(run["specification"]["portfolio_snapshot"])
        assert frozen.model_dump(mode="json") == original
        assert run["specification"]["goal_id"] == current["active_goal"]["id"]
        assert run["specification"]["dataset_snapshot"]["synthetic"]
        assert run["specification"]["dataset_hash"]
        assert "hypothetical" in run["result"]["baseline"]["metrics_scope"]
        assert state(client)["portfolio"] == original
        retry = post(client, "/experiments", request)
        assert retry.status_code == 200 and retry.json()["id"] == run["id"]
        assert len(state(client)["runs"]) == 1
        foreign_goal = post(client, "/experiments", {**request, "goal_id": "another-book-goal"})
        assert foreign_goal.status_code == 422
    with closing(app.state.service.store.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0] == 0


def test_profile_update_requires_deliberate_confirmation_and_keeps_history(tmp_path: Path):
    with TestClient(create_app(tmp_path / "profile")) as client:
        current = sample(client)
        profile = {**current["setup"]["profile"], "depth": "detailed", "pattern": "dismissed"}
        before_goal = post(
            client,
            "/profile",
            {
                "expected_revision": current["setup"]["revision"],
                "profile": profile,
            },
        )
        assert before_goal.status_code == 422
        review(client)
        first = approve(client).json()
        changed = post(
            client,
            "/profile",
            {
                "expected_revision": first["setup"]["revision"],
                "profile": profile,
            },
        )
        assert changed.status_code == 200, changed.text[:300]
        after = changed.json()
        assert len(after["profiles"]) == 2
        assert after["profiles"][0]["profile"]["depth"] == "detailed"
        assert after["profiles"][0]["profile"]["pattern"] == "dismissed"
        assert after["active_goal"] == first["active_goal"]
        assert after["setup"]["profile"] == profile
        stale = post(
            client,
            "/profile",
            {
                "expected_revision": first["setup"]["revision"],
                "profile": first["setup"]["profile"],
            },
        )
        assert stale.status_code == 422
        assert len(state(client)["profiles"]) == 2


@pytest.mark.parametrize(
    "conflict",
    [
        {
            "kind": "holding",
            "original_id": "h-conflict",
            "instrument": ISIN,
            "quantity": "20",
            "price": "100",
        },
        {"kind": "quote", "original_id": "q-conflict", "instrument": ISIN, "price": "200"},
        {"kind": "cash", "original_id": "c-conflict", "amount": "700"},
    ],
)
def test_conflicts_inside_initial_batch_are_not_resolved_by_row_order(tmp_path: Path, conflict):
    with TestClient(create_app(tmp_path / "batch-conflict")) as client:
        rows = [
            {
                "kind": "holding",
                "original_id": "h",
                "instrument": ISIN,
                "quantity": "10",
                "price": "100",
            },
            {"kind": "cash", "original_id": "c", "amount": "500"},
            conflict,
        ]
        staged = stage(client, rows)
        assert staged.status_code == 200, staged.text[:300]
        rejected = accept(client, staged.json())
        assert rejected.status_code == 422, rejected.text[:300]
        current = state(client)
        assert current["portfolio"]["holdings"] == []
        assert current["setup"]["mode"] == "unselected"
        assert not current["goals"] and not current["profiles"]


def test_noninr_record_inside_initial_batch_prevents_complete_inr_total(tmp_path: Path):
    with TestClient(create_app(tmp_path / "fx-in-batch")) as client:
        rows = [
            {
                "kind": "holding",
                "original_id": "h",
                "instrument": ISIN,
                "quantity": "10",
                "price": "100",
            },
            {"kind": "cash", "original_id": "c", "amount": "500"},
            {
                "kind": "holding",
                "original_id": "foreign-h",
                "instrument": ISIN,
                "quantity": "20",
                "price": "10",
                "currency": "USD",
            },
        ]
        result = accept(client, stage(client, rows).json())
        assert result.status_code == 200, result.text[:300]
        current = result.json()["portfolio"]
        assert current["equity"]["value"] is None
        assert current["holdings"][0]["quantity"] == "10"
        assert any("FX" in warning for warning in current["unknowns"])
        assert current["performance"]["value"] is None


def test_portfolio_only_allocation_does_not_assume_a_goal_or_sip(tmp_path: Path):
    with TestClient(create_app(tmp_path / "allocation-only")) as client:
        current = sample(client)
        before = state(client)
        result = post(
            client,
            "/goals/preview",
            {
                "plan": current["plan"],
                "kind": "allocation",
                "weights": {"KOSH-EQUITY": "50", "KOSH-GOLD": "40", "Cash": "10"},
            },
        )
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["calculation"] is None and body["points"] == []
        assert body["target_date"] is None and body["gap"] is None
        assert sum(float(r["proposed"]) for r in body["allocation"]) == 235000
        assert state(client)["goals"] == before["goals"] == []


def test_a_goal_preview_names_old_and_missing_prices_in_words(tmp_path: Path):
    dates = {"target": "2500000", "target_date": "2034-10-27"}
    with TestClient(create_app(tmp_path / "old-prices")) as client:
        plan = {**sample(client)["plan"], **dates, "cash": "1000"}
        plan["assignments"] = {"KOSH-EQUITY": "300", "KOSH-GOLD": "30"}
        assert post(client, "/goals/preview", {"plan": plan}).json()["warnings"] == [
            "Your cash balance is from 27 October 2026.",
            "The last price for Sample broad equity fund and Sample gold fund is from "
            "27 October 2026.",
        ]
    with TestClient(create_app(tmp_path / "no-price")) as client:
        rows = [{"kind": "holding", "instrument": "ISIN:INE009A01021", "quantity": "4"}]
        current = accept(client, stage(client, rows).json()).json()
        plan = {**current["plan"], **dates, "assignments": {"ISIN:INE009A01021": "4"}}
        body = post(client, "/goals/preview", {"plan": plan}).json()
        assert body["current"] is None
        assert body["warnings"] == [
            "Infosys has no recorded price, so Kosh can’t work out what this goal starts from."
        ]


def test_legacy_ledger_and_observation_sources_cannot_silently_mix(tmp_path: Path):
    with TestClient(create_app(tmp_path / "observation-book")) as client:
        before = sample(client)
        response = client.post("/api/demo", json={}, headers=LOCAL)
        assert response.status_code == 422
        assert state(client)["portfolio"] == before["portfolio"]
        assert client.get("/api/desk").json()["portfolio"]["approved_entries"] == 0
    with TestClient(create_app(tmp_path / "ledger-book", demo=True)) as client:
        response = stage(
            client,
            [
                {
                    "kind": "holding",
                    "original_id": "hold",
                    "instrument": ISIN,
                    "quantity": "10",
                    "price": "100",
                }
            ],
        )
        assert response.status_code == 422
        assert state(client)["sources"] == []
        assert client.get("/api/desk").json()["portfolio"]["approved_entries"] == 8


def test_setup_recovers_when_a_saved_step_response_is_lost(tmp_path: Path):
    with TestClient(create_app(tmp_path / "retry")) as client:
        current = sample(client)["setup"]
        payload = {
            "expected_revision": current["revision"],
            "step": 3,
            "profile": current["profile"],
            "draft": current["draft"],
        }
        saved = post(client, "/setup", payload)
        assert saved.status_code == 200
        replay = post(client, "/setup", payload)
        assert replay.status_code == 200, replay.text
        assert replay.json() == saved.json()
        payload["profile"]["purpose"] = "education"
        assert post(client, "/setup", payload).status_code == 422


def test_phone_demo_only_allows_the_named_phone_and_origin(tmp_path: Path):
    host = "192.168.1.20:8870"
    app = create_app(tmp_path / "phone", phone_demo=(host, "192.168.1.21"))
    url = f"http://{host}"
    with TestClient(app, base_url=url, client=("192.168.1.21", 50000)) as phone:
        assert phone.get(f"{API}").status_code == 200
        assert (
            phone.get(f"{API}", headers={"origin": "http://192.168.1.22:8870"}).status_code == 403
        )
        assert phone.get(f"{API}", headers={"host": "bad.example"}).status_code == 403
        setup = state(phone)["setup"]
        result = phone.post(
            f"{API}/sample",
            json={
                "persona": "regular",
                "expected_revision": setup["revision"],
                "example_plan": False,
            },
            headers={**LOCAL, "origin": url},
        )
        assert result.status_code == 200
        observed = result.json()["setup"]
        assert observed["draft"]["target"] == observed["draft"]["target_date"] == ""
        assert observed["draft"]["monthly"] == "0" and observed["draft"]["assignments"] == {}
        profile = {
            **observed["profile"],
            "purpose": "other",
            "custom_purpose": "  Future   plans  ",
        }
        for step in (3, 4, 5):
            assert setup_step(phone, step, profile=profile).status_code == 200
        current = state(phone)["setup"]
        assert current["profile"]["custom_purpose"] == "Future plans"
        finish = {"expected_revision": current["revision"], "profile": current["profile"]}
        for _ in range(2):
            finished = post(phone, "/finish", finish)
            assert finished.status_code == 200
            assert finished.json()["active_goal"] is None
            assert len(finished.json()["profiles"]) == 1
    with TestClient(app, base_url=url, client=("192.168.1.22", 50000)) as other:
        assert other.get(API).status_code == 403
    with TestClient(
        create_app(tmp_path / "private"), base_url=url, client=("192.168.1.21", 50000)
    ) as private:
        assert private.get(API).status_code == 403


def test_journal_mutations_keep_legacy_entries_and_book_scope(tmp_path, monkeypatch):
    from kosh import storage

    previous_schema = storage.MIGRATIONS[:-1]
    with monkeypatch.context() as patch:
        patch.setattr(storage, "MIGRATIONS", previous_schema)
        with TestClient(create_app(tmp_path / "journal")) as old:
            saved = post(old, "/journal", {"text": "Synthetic decision"})
            assert saved.status_code == 200
            legacy = saved.json()["journal"][0]
        with closing(storage.SQLiteStore(tmp_path / "journal").connect()) as original:
            with closing(sqlite3.connect(tmp_path / "journal-backup.sqlite3")) as backup:
                original.backup(backup)
                assert backup.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    with TestClient(create_app(tmp_path / "journal")) as client:
        assert state(client)["journal"][0] == legacy
        assert legacy["portfolio_snapshot"] is None
        payload = {"text": "A new observation", "tags": ["review"], "expected_revision": 0}
        route = f"/journal/{legacy['id']}"
        for _ in range(2):
            updated = post(client, f"{route}/edit", payload)
            assert updated.json()["journal"][0]["revision"] == 1
        assert post(client, f"{route}/delete", {"expected_revision": 0}).status_code == 422
        assert post(client, f"{route}/delete", {"expected_revision": 1}).json()["journal"] == []
        assert post(client, f"{route}/edit", payload).status_code == 422
    restored = tmp_path / "restored-journal"
    restored.mkdir()
    shutil.copyfile(tmp_path / "journal-backup.sqlite3", restored / "kosh.sqlite3")
    with TestClient(create_app(restored)) as restored_client:
        assert state(restored_client)["journal"] == []
    with TestClient(create_app(tmp_path / "other")) as other:
        assert state(other)["journal"] == []
        assert post(other, f"{route}/edit", payload).status_code == 422


def test_projection_uses_exact_requested_date_without_an_extra_contribution(tmp_path, monkeypatch):
    import kosh.companion_service as companion

    monkeypatch.setattr(companion, "today", lambda: date(2026, 11, 20))
    with TestClient(create_app(tmp_path / "deadline-exact")) as client:
        plan = sample(client)["plan"]
        plan.update(target_date="2034-10-27", annual_return="15")
        result = post(client, "/goals/preview", {"plan": plan}).json()
        assert result["points"][-2]["date"] == "2034-10-20"
        endpoint = result["points"][-1]
        assert endpoint["date"] == "2034-10-27"
        assert endpoint["scenario"] == result["calculation"]["scenario_value"]
        assert endpoint["contributions"] == result["points"][-2]["contributions"]


def test_allocation_preview_conserves_cents_and_includes_omitted_holdings():
    from kosh.companion_finance import allocation_comparison

    portfolio = {
        "equity": {"value": "0.05"},
        "cash": {"value": "0.01"},
        "holdings": [
            {"instrument": asset, "market_value": {"value": "0.02"}} for asset in ("A", "B")
        ],
    }
    rows = allocation_comparison({"A": "50", "B": "50"}, portfolio)
    assert [(r["instrument"], r["proposed"], r["delta"]) for r in rows] == [
        ("A", "0.03", "0.01"),
        ("B", "0.02", "0.00"),
        ("Cash", "0.00", "-0.01"),
    ]
