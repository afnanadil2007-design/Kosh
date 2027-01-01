"""Only the job owner can publish or recover a completed reply."""

import httpx
import pytest
from fastapi.testclient import TestClient
from kosh.assistant_jobs import AssistantJobs
from kosh.library import Library
from kosh.main import create_app
from kosh.provider_config import GROQ_POLICY
from kosh.storage import SQLiteStore
from test_companion_assistant import approve, ask, post, sampled
from test_phase2 import document


@pytest.mark.parametrize("state", ["expired", "interrupted", "changed_binding"])
def test_answer_cannot_publish_after_losing_its_job(tmp_path, monkeypatch, mock_groq, state):
    store = SQLiteStore(tmp_path)
    for k, v in GROQ_POLICY.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-only")
    seen = []

    def interrupt(request):
        seen.append(request.method)
        with store.transaction() as db:
            if state == "expired":
                db.execute("UPDATE assistant_jobs SET updated_at='2000-01-01T00:00:00+00:00'")
            elif state == "interrupted":
                db.execute("UPDATE assistant_jobs SET state='interrupted'")
            else:
                db.execute("UPDATE assistant_jobs SET question_hash='unrelated'")
        return httpx.Response(503)

    mock_groq(interrupt)
    with TestClient(create_app(tmp_path)) as client:
        book = approve(client, sampled(client))
        response = ask(client, book, question="Explain my portfolio", use_model=True, consent=True)
        assert seen == ["POST"]
        assert response.status_code == 422
        assert not client.get("/api/companion/answers").json()


def test_local_answer_and_cancellation_cannot_take_another_job(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        state = sampled(client)
        jobs = AssistantJobs(SQLiteStore(tmp_path))
        identity = "occupied_local_id"
        jobs.begin(identity, "other-book", "Another question")
        local = ask(client, state, request_id=identity, question="What is an SIP?")
        cancel = post(client, f"/ask/{identity}/cancel", {"book_id": state["setup"]["book_id"]})
        assert not jobs.cancelled(identity)
        assert local.status_code == 422
        assert cancel.status_code == 422 or cancel.json() == {"cancelled": False}
        assert not client.get("/api/companion/answers").json()


def test_removed_source_can_be_read_in_history_but_never_recovered_as_current(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        state = sampled(client)
        library = Library(SQLiteStore(tmp_path))
        source = library.ingest(
            document(content="Zircon is the fictional marker.", rights="user-supplied")
        )
        query = "What does my document say about zircon?"
        answer = ask(client, state, question=query).json()
        assert answer["citations"]
        library.remove(source.id)
        url = "/api/companion/ask/" + answer["id"] + "/result"
        assert client.get(url, params={"book_id": state["setup"]["book_id"]}).status_code == 422
        assert ask(client, state, question=query).status_code == 422
        assert any(
            item["id"] == answer["id"] for item in client.get("/api/companion/answers").json()
        )


def test_legacy_reply_has_no_safe_request_binding(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        state = sampled(client)
        answer = ask(client, state).json()
        with SQLiteStore(tmp_path).transaction() as db:
            db.execute(
                "INSERT INTO companion_answers SELECT 'legacy_request',created_at,"
                "json_set(json_remove(payload,'$.request_digest'),'$.id','legacy_request') "
                "FROM companion_answers WHERE id=?",
                (answer["id"],),
            )
        assert (
            ask(
                client, state, request_id="legacy_request", context={"screen": "profile"}
            ).status_code
            == 422
        )
        assert len(client.get("/api/companion/answers").json()) == 2
