"""Response contracts are checked against the actual disposable-book product API."""

from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kosh.companion_responses import CompanionState, SourceRecord
from kosh.main import create_app
from kosh.sources import canonical_csv_template
from pydantic import TypeAdapter, ValidationError

LOCAL = {"X-Kosh-Local": "1"}
API = "/api/companion"
STATE = TypeAdapter(CompanionState)
SOURCE = TypeAdapter(SourceRecord)


def checked(client: TestClient) -> CompanionState:
    reply = client.get(API)
    assert reply.status_code == 200, reply.text[:300]
    return STATE.validate_python(reply.json())


def post(client: TestClient, route: str, payload: dict) -> dict:
    reply = client.post(API + route, json=payload, headers=LOCAL)
    assert reply.status_code == 200, reply.text[:300]
    return reply.json()


@pytest.mark.parametrize("persona", ["regular", "irregular"])
def test_checked_fresh_observed_approved_scenario_journal_and_run_states(tmp_path: Path, persona):
    with TestClient(create_app(tmp_path / persona)) as client:
        fresh = checked(client)
        assert fresh.setup.mode == "unselected" and fresh.active_goal is None
        observed = STATE.validate_python(
            post(
                client,
                "/sample",
                {
                    "expected_revision": fresh.setup.revision,
                    "persona": persona,
                    "example_plan": True,
                },
            )
        )
        assert observed.sample and observed.sources[0].observations
        assert observed.pattern and observed.pattern.value == persona
        assert observed.portfolio.holdings[0].observed_at
        for step in (3, 4, 5):
            current = checked(client)
            post(
                client,
                "/setup",
                {
                    "expected_revision": current.setup.revision,
                    "step": step,
                    "profile": current.setup.profile.model_dump(),
                    "draft": current.setup.draft.model_dump(),
                },
            )
        current = checked(client)
        approved = STATE.validate_python(
            post(
                client,
                "/goals/approve",
                {
                    "request_id": f"response-contract-{persona}",
                    "expected_revision": current.setup.revision,
                    "profile": current.setup.profile.model_dump(),
                    "plan": current.plan.model_dump(),
                    "acknowledge_stale": True,
                },
            )
        )
        assert approved.active_goal and approved.goal_status
        assert approved.goal_status.calculation and approved.goal_status.points
        scenario = STATE.validate_python(
            post(
                client,
                "/scenarios",
                {
                    "name": "Contract checked exploration",
                    "plan": {**approved.plan.model_dump(), "monthly": "16000"},
                    "weights": {"KOSH-EQUITY": "70", "KOSH-GOLD": "20", "Cash": "10"},
                },
            )
        )
        assert scenario.scenarios[0].result.allocation
        assert scenario.scenarios[0].status == "proposal_only"
        note = STATE.validate_python(
            post(
                client,
                "/journal",
                {
                    "title": "Keep the original plan",
                    "text": "Explore without transacting.",
                    "goal_id": approved.active_goal.id,
                    "include_snapshot": True,
                },
            )
        )
        assert note.journal[0].goal_snapshot
        assert note.journal[0].portfolio_snapshot.holdings
        run = post(
            client,
            "/experiments",
            {
                "request_id": f"response-run-{persona}",
                "goal_id": approved.active_goal.id,
                "target_weights": {"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
            },
        )
        final = checked(client)
        assert final.runs[0].id == run["id"]
        assert final.runs[0].report and final.runs[0].status == "completed"
        assert final.model_dump(mode="json")["provider"]["available"] is False


def test_source_response_checks_stage_and_nested_provenance_against_actual_api(tmp_path: Path):
    with TestClient(create_app(tmp_path / "source-response")) as client:
        text = canonical_csv_template(sample=True).replace("KOSH-EQUITY", "ISIN:INE009A01021")
        staged = SOURCE.validate_python(
            post(
                client,
                "/sources",
                {
                    "text": text,
                    "source_id": "Canonical source",
                    "account_id": "sample-account",
                    "captured_at": "2026-10-27T12:00:00Z",
                },
            )
        )
        assert staged.status == "staged" and staged.created_at is None
        assert staged.observations[0].provenance.source_hash == staged.source_hash
        assert staged.coverage[0].complete_history is False
        accepted = STATE.validate_python(
            post(
                client,
                f"/sources/{staged.id}/approve",
                {
                    "acknowledge_partial": True,
                },
            )
        )
        assert accepted.sources[0].created_at
        assert accepted.sources[0].observations[0].quantity == "100"


def test_response_schema_rejects_untyped_numbers_unknown_fields_and_invalid_lifecycle(
    tmp_path: Path,
):
    with TestClient(create_app(tmp_path / "invalid-response")) as client:
        payload = checked(client).model_dump(mode="json")
    bad_number = deepcopy(payload)
    bad_number["portfolio"]["cash"]["value"] = 12.5
    with pytest.raises(ValidationError):
        STATE.validate_python(bad_number)
    with pytest.raises(ValidationError):
        STATE.validate_python({**payload, "secret_token": "must not be a response field"})
    bad_run = deepcopy(payload)
    bad_run["runs"] = [
        {
            "id": "run",
            "status": "placed_trade",
            "created_at": "2026-10-27",
            "report": None,
            "error": None,
        }
    ]
    with pytest.raises(ValidationError, match="status"):
        STATE.validate_python(bad_run)
    schema = STATE.json_schema()
    assert schema["additionalProperties"] is False
    assert "ObservationProvenance" in schema["$defs"]
    assert "Goal" in schema["$defs"] and "Figure" in schema["$defs"]
