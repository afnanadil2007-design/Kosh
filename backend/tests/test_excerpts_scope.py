"""The source search route must not use account state or weak word matches."""

from fastapi.testclient import TestClient
from kosh.companion_service import CompanionService
from kosh.library import Library
from kosh.main import create_app
from kosh.storage import SQLiteStore
from test_companion_assistant import ask, sampled
from test_phase2 import document


def test_asked_for_specific_phrase_requires_both_subject_terms(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        state = sampled(client)
        Library(SQLiteStore(tmp_path)).ingest(document(content="The zircon register is fictional."))
        miss = ask(
            client, state, question="What does my document say about absent register?"
        ).json()
        assert not miss["citations"]
        found = ask(
            client,
            state,
            request_id="new_lookup",
            question="Search my documents for zircon register",
        ).json()
        assert "zircon register" in found["citations"][0]["text"]


def test_excerpt_lookup_does_not_load_portfolio(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path)) as client:
        state = sampled(client)
        Library(SQLiteStore(tmp_path)).ingest(document(content="The zircon register is fictional."))

        def forbidden(*args, **kwargs):
            raise AssertionError("private account read during document search")

        monkeypatch.setattr(CompanionService, "state", forbidden)
        result = ask(
            client,
            state,
            question="What does my document say about zircon?",
            context={"screen": "overview", "chart": "allocation"},
        )
        assert result.is_success and result.json()["citations"] and not result.json()["tools"]
