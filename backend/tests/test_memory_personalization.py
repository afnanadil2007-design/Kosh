"""Selective erasure removes only the approved fields named by trailing receipts."""

from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.ollama_explanation import prepare_explanation
from kosh.storage import SQLiteStore, encode
from test_companion_assistant import approve, ask, post, sampled


def approved_book(directory):
    client = TestClient(create_app(directory))
    state = approve(client, sampled(client))
    state = post(
        client,
        "/profile",
        {
            "expected_revision": state["setup"]["revision"],
            "profile": {
                **state["setup"]["profile"],
                "depth": "detailed",
                "interests": "liquidity",
                "note": "Private note stays local",
            },
        },
    ).json()
    return client, state


def erase(client, fields):
    state = client.get("/api/companion").json()
    result = post(
        client,
        "/memory/erase",
        {
            "expected_revision": state["setup"]["revision"],
            "fields": fields,
            "confirm": True,
        },
    )
    assert result.status_code == 200, result.text


def memory_context(client, identity):
    state = client.get("/api/companion").json()
    response = ask(
        client,
        state,
        request_id=identity,
        question="Explain my observed portfolio.",
        tool_names=["get_holdings", "get_investor_memory"],
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    read = next(r for r in answer["tools"] if r["name"] == "get_investor_memory")
    plan = prepare_explanation(
        {
            "as_of": state["as_of"],
            "question": "Explain my observed portfolio.",
            "selection": answer["context"],
            "reads": answer["tools"],
            "sources": [],
        }
    )
    assert plan is not None
    return read, plan.context["confirmed_preferences"]


def test_erasing_interests_keeps_approved_depth_in_native_context(tmp_path):
    client, state = approved_book(tmp_path / "book")
    erase(client, ["interests"])
    read, preferences = memory_context(client, "after_interest_erasure")
    assert preferences["depth"] == "detailed"
    assert "interests" not in preferences
    assert "interests" not in read["details"]["confirmed_profile"]
    assert "depth" in read["details"]["confirmed_fields"]
    assert "interests" not in read["details"]["confirmed_fields"]
    assert read["details"]["confirmation_date"] == state["profiles"][0]["created_at"]


def test_repeated_erasure_masks_union_and_all_optional_fields(tmp_path):
    client, _ = approved_book(tmp_path / "book")
    erase(client, ["interests"])
    erase(client, ["depth"])
    read, preferences = memory_context(client, "after_two_erasures")
    assert preferences == {"purpose": "wealth"}
    assert {"depth", "interests"}.isdisjoint(read["details"]["confirmed_fields"])
    erase(client, ["note"])
    read, preferences = memory_context(client, "after_all_optional_erasure")
    assert preferences == {"purpose": "wealth"}
    assert {"depth", "interests", "note"}.isdisjoint(read["details"]["confirmed_profile"])
    assert read["details"]["confirmed_profile"]["contribution"] == "regular"


def test_reapproval_reconfirms_fields_but_pending_change_does_not(tmp_path):
    client, _ = approved_book(tmp_path / "book")
    erase(client, ["interests"])
    state = client.get("/api/companion").json()
    proposed = {**state["setup"]["profile"], "depth": "familiar", "interests": "costs"}
    proposal = post(
        client,
        "/memory/proposals",
        {"expected_revision": state["setup"]["revision"], "profile": proposed},
    )
    assert proposal.status_code == 200, proposal.text
    _, preferences = memory_context(client, "pending_after_erasure")
    assert preferences == {"depth": "detailed", "purpose": "wealth"}
    approved = post(
        client,
        "/memory/proposals/" + proposal.json()["id"] + "/approve",
        {"expected_revision": state["setup"]["revision"]},
    )
    assert approved.status_code == 200, approved.text
    _, preferences = memory_context(client, "reapproved_preferences")
    assert preferences == {"depth": "familiar", "purpose": "wealth", "interests": "costs"}
    erase(client, ["depth"])
    _, preferences = memory_context(client, "later_depth_erasure")
    assert preferences == {"purpose": "wealth", "interests": "costs"}


def test_partial_approval_survives_restart_and_old_backup_restore(tmp_path):
    import shutil

    book = tmp_path / "book"
    client, _ = approved_book(book)
    SQLiteStore(book).backup(tmp_path / "before-deletion")
    erase(client, ["interests"])
    restarted = TestClient(create_app(book))
    _, preferences = memory_context(restarted, "restarted_partial_approval")
    assert preferences == {"depth": "detailed", "purpose": "wealth"}
    shutil.copytree(tmp_path / "before-deletion", tmp_path / "restored")
    restored = TestClient(create_app(tmp_path / "restored"))
    read, preferences = memory_context(restored, "restored_partial_approval")
    assert preferences == {"depth": "detailed", "purpose": "wealth"}
    assert "interests" not in read["details"]["confirmed_profile"]


def test_missing_or_invalid_receipt_fails_closed_for_personalization(tmp_path):
    for corrupt in ("missing", "wrong-book", "bad-fields"):
        book = tmp_path / corrupt
        client, _ = approved_book(book)
        erase(client, ["interests"])
        store = SQLiteStore(book)
        with store.transaction() as db:
            row = db.execute("SELECT id,payload FROM memory_erasures").fetchone()
            if corrupt == "missing":
                db.execute("DELETE FROM memory_erasures")
            else:
                import json

                receipt = json.loads(row["payload"])
                if corrupt == "wrong-book":
                    receipt["book_id"] = "another-book"
                else:
                    receipt["fields"] = [{"invalid": "field"}]
                db.execute(
                    "UPDATE memory_erasures SET payload=? WHERE id=?",
                    (encode(receipt), row["id"]),
                )
        read, preferences = memory_context(client, "bad_receipt_" + corrupt)
        assert preferences == {}
        assert read["details"]["confirmed_profile"] == {}
        assert read["details"]["confirmed_fields"] == []
        assert read["details"]["confirmation_state"] == "unresolved-erasure-policy"


def test_native_partial_confirmation_requires_explicit_mask(tmp_path):
    from kosh.assistant_runtime import ToolRead, model_read

    client, _ = approved_book(tmp_path / "book")
    state = client.get("/api/companion").json()
    answer = ask(
        client,
        state,
        tool_names=["get_holdings", "get_investor_memory"],
        question="Explain my observed portfolio.",
    ).json()
    memory = next(r for r in answer["tools"] if r["name"] == "get_investor_memory")
    memory["details"]["confirmation_state"] = "partially-confirmed-after-erasure"
    memory["details"].pop("confirmed_fields", None)
    envelope = {
        "as_of": state["as_of"],
        "question": "Explain my portfolio.",
        "selection": {},
        "reads": answer["tools"],
        "sources": [],
    }
    plan = prepare_explanation(envelope)
    assert plan.context["confirmed_preferences"] == {}
    memory["details"]["confirmed_fields"] = ["depth"]
    plan = prepare_explanation(envelope)
    assert plan.context["confirmed_preferences"] == {"depth": "detailed"}
    memory["details"]["confirmed_profile"] = {"depth": "detailed"}
    assert "note" not in model_read(ToolRead.model_validate(memory))["details"]["confirmed_profile"]
