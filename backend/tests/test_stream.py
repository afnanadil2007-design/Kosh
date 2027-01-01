"""Production Ask stream preserves the existing answer and read authority."""

import json

from test_dialogue import dialogue  # noqa: F401


def test_offline_ask_stream_has_a_single_saved_terminal_answer(dialogue):  # noqa: F811
    client, state, _ = dialogue
    book_id = state["setup"]["book_id"]
    payload = {
        "request_id": "k09r_stream_portfolio",
        "book_id": book_id,
        "as_of": state["as_of"],
        "question": "What is my recorded portfolio value?",
        "context": {"screen": "overview"},
        "use_model": False,
    }
    response = client.post(
        "/api/companion/ask",
        headers={"X-Kosh-Local": "1", "Accept": "application/x-ndjson"},
        json=payload,
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in response.iter_lines()]
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert all(event["request_id"] == payload["request_id"] for event in events)
    assert all(event["book_id"] == book_id for event in events)
    assert events[0]["type"] == "accepted" and events[-1]["type"] == "completed"
    assert all(event.get("stage") != "model" for event in events)
    assert any(event.get("stage") == "reading" for event in events)
    result = events[-1]["result"]
    assert result["mode"] == "deterministic" and result["id"] == payload["request_id"]
    replay = client.post("/api/companion/ask", headers={"X-Kosh-Local": "1"}, json=payload)
    assert replay.status_code == 200 and replay.json()["id"] == result["id"]


def test_stream_keeps_wrong_book_out_of_its_event_channel(dialogue):  # noqa: F811
    client, state, _ = dialogue
    response = client.post(
        "/api/companion/ask",
        headers={"X-Kosh-Local": "1", "Accept": "application/x-ndjson"},
        json={
            "request_id": "k09r_stream_wrongbook",
            "book_id": "another-book",
            "as_of": state["as_of"],
            "question": "What is my recorded portfolio value?",
        },
    )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")


def test_stop_that_reaches_the_server_first_suppresses_late_work(dialogue):  # noqa: F811
    client, state, _ = dialogue
    headers = {"X-Kosh-Local": "1", "Accept": "application/x-ndjson"}
    book_id = state["setup"]["book_id"]
    identity = "k09r_stream_early_stop"
    assert client.post(
        f"/api/companion/ask/{identity}/cancel", headers=headers, json={"book_id": book_id}
    ).is_success
    response = client.post(
        "/api/companion/ask",
        headers=headers,
        json={
            "request_id": identity,
            "book_id": book_id,
            "as_of": state["as_of"],
            "question": "What is my recorded portfolio value?",
        },
    )
    assert [json.loads(line)["type"] for line in response.iter_lines()] == [
        "accepted",
        "activity",
        "failed",
    ]
    assert client.get("/api/companion/answers").json() == []
