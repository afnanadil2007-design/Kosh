"""Real delivery frames and exact read-only recovery on synthetic books."""

import json

from test_dialogue import dialogue  # noqa: F401


def test_checked_frames_recovery_and_replay(dialogue):  # noqa: F811
    client, state, _ = dialogue
    body = {
        "book_id": state["setup"]["book_id"],
        "expected_revision": state["setup"]["revision"],
        "request_id": "delivery_example_one",
        "question": "How am I doing with my investments?",
        "as_of": state["as_of"],
        "context": {"screen": "overview"},
    }
    path = "/api/companion/ask"
    headers = {"X-Kosh-Local": "1", "Accept": "application/x-ndjson"}
    stream = client.post(path, json=body, headers=headers)
    frames = [json.loads(line) for line in stream.iter_lines()]
    assert {f["revision"] for f in frames} == {body["expected_revision"]}
    assert {f["thread_id"] for f in frames} == {body["request_id"]}
    assert frames[-1]["type"] == "completed" and frames[0]["type"] == "accepted"
    assert not any("result" in f for f in frames[:-1])
    assert [f["type"] for f in frames[-3:]] == ["validated", "message_ready", "completed"]
    events = [f for f in frames if f["type"].startswith("tool_")]
    assert [f["type"] for f in events] == ["tool_started", "tool_completed"] * 3
    assert all(f["tool_id"] == g["tool_id"] for f, g in zip(events[::2], events[1::2], strict=True))
    assert len(set(f["tool_id"] for f in events)) == 3
    answer = frames[-1]["result"]
    assert frames[-2]["part_ids"] == [f"{answer['id']}.{i}" for i in range(len(answer["blocks"]))]
    url = path + "/" + body["request_id"] + "/result"
    assert client.get(url, params={"book_id": body["book_id"]}).json()["result"] == answer
    assert client.get(url, params={"book_id": "otherbook"}).status_code == 422
    wrong = client.post(
        path, json={**body, "context": {"screen": "lab"}}, headers={"X-Kosh-Local": "1"}
    )
    assert wrong.status_code == 422
    retry = client.post(path, json=body, headers=headers)
    retried = [json.loads(line) for line in retry.iter_lines()]
    assert retried[-1]["result"] == answer
    assert not any(f["type"] == "tool_started" for f in retried)
