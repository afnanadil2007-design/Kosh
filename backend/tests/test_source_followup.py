"""Source continuation reruns authorized SQLite retrieval; no model or external calls."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from kosh.common import DomainError, today
from kosh.library import Library
from kosh.main import create_app
from kosh.research_contracts import SearchInput
from kosh.storage import SQLiteStore
from test_companion_assistant import ask, sampled
from test_phase2 import document


@pytest.mark.parametrize("state", ["active", "deleted", "changed-selection"])
def test_generic_page_followup_retrieves_parent_topic_only_while_eligible(tmp_path, state):
    library = Library(SQLiteStore(tmp_path))
    with TestClient(create_app(tmp_path)) as client:
        book = sampled(client)
        doc = library.ingest(
            document(
                title="Cedar reserve policy",
                content="Cedar reserve policy requires a dated cash observation "
                "before assigning reserves.",
            )
        )
        first = ask(client, book, question="Cedar reserve policy", tool_names=[]).json()
        assert not library.search(
            SearchInput(query="Show the exact supporting document page.", as_of=book["as_of"])
        ).citations
        assert any(span["passage_id"].startswith(doc.id + ":") for span in first["citations"])
        if state == "deleted":
            library.remove(doc.id)
        extra = {"context": {"instrument": "KOSH-EQUITY"}} if state == "changed-selection" else {}
        response = ask(
            client,
            book,
            request_id="source_followup_2",
            question="Show the exact supporting document page.",
            parent_answer_id=first["id"],
            conversation_id=first["conversation_id"],
            tool_names=[],
            **extra,
        )
        assert response.status_code == 200
        ids = [span["passage_id"] for span in response.json()["citations"]]
        assert any(identity.startswith(doc.id + ":") for identity in ids) is (state == "active")


def test_historical_source_only_question_does_not_load_todays_memory(tmp_path, monkeypatch):
    from kosh.ollama_gateway import OllamaPlanner

    cutoff = (today() - timedelta(days=1)).isoformat()
    library = Library(SQLiteStore(tmp_path), clock=lambda: cutoff + "T00:00:00+00:00")
    monkeypatch.setenv("KOSH_OLLAMA_ENABLED", "1")
    monkeypatch.setenv("KOSH_OLLAMA_MODEL", "qwen3:4b")
    monkeypatch.setenv("KOSH_OLLAMA_DIGEST", "a" * 64)
    captured = []

    async def step(self, messages, definitions, remaining):
        captured.append(json.loads(next(m["content"] for m in messages if m["role"] == "user")))
        raise DomainError("Stopped historical inference after context validation")

    monkeypatch.setattr(OllamaPlanner, "step", step)
    with TestClient(create_app(tmp_path)) as client:
        book = sampled(client)
        library.ingest(
            document(
                title="Cedar reserve policy",
                content="Cedar reserve policy requires a dated cash observation "
                "before assigning reserves.",
                accessed=cutoff,
            )
        )
        response = ask(
            client,
            book,
            request_id="historical_source_read",
            question="Cedar reserve policy",
            as_of=cutoff,
            tool_names=[],
            use_model=True,
            consent=True,
        )
        assert response.status_code == 200
        assert captured
        assert captured[0]["reads"] == []
        assert captured[0]["sources"]
        assert captured[0]["selection"]["profile_version"] is None
        assert captured[0]["selection"]["goal_version"] is None
