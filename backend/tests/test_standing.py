"""Hosted AI turned on once in Settings. Real endpoint, ledger and transport, fake network."""

import json
import os
import sqlite3
import time

import httpx
import pytest
from conversation import Chat
from fastapi.testclient import TestClient
from kosh import connections, permission, standing
from kosh.common import DomainError
from kosh.iq_quota import lasting_use
from kosh.main import create_app
from kosh.model_gateway import GroqFreePlanner
from kosh.provider_config import GROQ_POLICY
from kosh.standing import StandingQuota
from test_agent_hosted import Provider, says
from test_companion_assistant import HEADERS as LOCAL
from test_companion_assistant import sampled
from test_iq_quota import HEADERS, USAGE

URL = "/api/companion/connections"
YES = {"free_plan": True, "zero_retention": True, "fictional_only": True}
SECRET = "synthetic-standing-key"
ASK = {"use_model": True, "consent": True}
OPEN = "Why do people say patience is half the battle?"
CLOCK = time.time


@pytest.fixture
def profile(tmp_path, monkeypatch):
    for name in (*GROQ_POLICY, "GROQ_API_KEY", "KOSH_OFFLINE", "KOSH_SYNTHETIC_WALKTHROUGH_RUN"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    folder = tmp_path / "groq"
    folder.mkdir(mode=0o700)
    put_key(folder, SECRET)
    connections.save(connections.Saved(ai_profile=str(folder)))
    return folder


def put_key(folder, key):
    lines = [f"{name}={value}" for name, value in GROQ_POLICY.items()]
    permission.write_private(folder / "free.env", "\n".join([*lines, f"GROQ_API_KEY={key}"]) + "\n")


@pytest.fixture
def network(monkeypatch):
    provider = Provider()
    monkeypatch.setattr(time, "time", lambda: CLOCK() + provider.ahead)
    monkeypatch.setattr(GroqFreePlanner, "pause", 0)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider.respond)
    return provider


def launch(book):
    """What ``python -m kosh`` builds. A second call is a restart."""
    return TestClient(create_app(book, iq=standing.at_start()), headers=LOCAL)


@pytest.fixture
def client(tmp_path, profile, network):
    with launch(tmp_path / "book") as client:
        sampled(client)
        yield client


def ai(client):
    return client.get(URL).json()["ai"]


def ask(client, question=OPEN):
    return Chat(client, "overview").ask(question, **ASK)


def turn_on(client):
    answer = client.post(f"{URL}/allow-ai", json=YES)
    assert answer.status_code == 200, answer.text
    return answer.json()["ai"]


def test_nothing_is_sent_until_it_is_turned_on(client, network, profile):
    assert (ai(client)["state"], ai(client)["permission"]) == ("needs_approval", "needed")
    assert ask(client)["mode"] != "model"
    for missing in YES:
        assert client.post(f"{URL}/allow-ai", json=YES | {missing: False}).status_code == 422
    assert client.post(f"{URL}/allow-ai", json={}).status_code == 422
    assert not (profile / "permission.json").exists()
    assert network.sent == [] and "GROQ_API_KEY" not in os.environ


def test_one_click_lasts_over_restarts_other_books_and_a_reset(client, network, profile, tmp_path):
    found = turn_on(client)
    assert (found["state"], found["permission"]) == ("on", "given")
    assert network.sent == [], "turning it on sends nothing"
    network.replies = [says("Waiting calmly helps, because prices move both ways.")]
    assert ask(client)["mode"] == "model"

    os.environ.pop("GROQ_API_KEY")  # a new process starts without the key
    with launch(tmp_path / "after-a-reset") as again:
        sampled(again)
        status = again.get("/api/companion/model-status").json()
        assert status["available"] and status["synthetic_session_consent"]
        assert status["session_expires_at"] is None
        assert len(network.sent) == 1, "starting sends nothing"
        network.next_minute()
        network.replies = [says("Prices go up and down, so waiting calmly helps.")]
        assert ask(again)["mode"] == "model"
    assert len(network.sent) == 2
    # Weeks later it is still on, and yesterday's use no longer counts.
    network.ahead += 40 * 86400
    assert ai(client)["state"] == "on"


def test_withdrawing_and_local_only_stop_it_in_every_window(client, network, tmp_path):
    turn_on(client)
    with launch(tmp_path / "other") as other:
        sampled(other)
        other.post(URL, json={"mode": "local"})
        assert ai(client)["state"] == "local_only" and ask(client)["mode"] != "model"
        other.post(URL, json={"mode": "auto"})
        assert ai(client)["state"] == "on", "Local only is a pause, not a withdrawal"
        gone = other.post(f"{URL}/withdraw", json={"which": "ai"}).json()["ai"]
        assert (gone["state"], gone["permission"]) == ("needs_approval", "needed")
    assert ask(client)["mode"] != "model"
    assert network.sent == [] and "GROQ_API_KEY" not in os.environ


def test_the_key_and_private_paths_never_leave_the_server(client, network, profile):
    turn_on(client)
    network.replies = [says("Waiting calmly helps.")]
    ask(client)
    shown = client.get(URL).text + client.get("/api/companion/model-status").text
    kept = (profile / "permission.json").read_text() + connections.place().read_text()
    ledger = (profile / ".standing/usage.sqlite3").read_bytes()
    assert SECRET not in shown + kept + json.dumps(network.sent) and SECRET.encode() not in ledger
    assert str(profile) not in shown
    for file in (profile / "permission.json", profile / ".standing/usage.sqlite3"):
        assert file.stat().st_mode & 0o777 == 0o600


def test_a_changed_key_or_an_open_file_is_no_permission(client, network, profile):
    turn_on(client)
    put_key(profile, "another-key")
    assert ai(client)["state"] == "needs_approval" and ask(client)["mode"] != "model"
    turn_on(client)
    assert ai(client)["state"] == "on"
    (profile / "permission.json").chmod(0o644)
    assert ai(client)["state"] == "needs_approval"
    assert network.sent == []


def test_a_book_of_ones_own_is_never_sent(tmp_path, profile, network):
    with launch(tmp_path / "own") as client:
        found = turn_on(client)
        assert (found["state"], found["label"]) == ("blocked", "Sample book only")
        state = client.get("/api/companion").json()
        assert not state["sample"]
        answer = client.post(
            "/api/companion/ask",
            json={
                "book_id": state["setup"]["book_id"],
                "request_id": "own-book-1",
                "question": OPEN,
                "as_of": state["as_of"],
                "confirm_synthetic_cloud_context": True,
            }
            | ASK,
        )
        assert answer.status_code != 200 or answer.json()["mode"] != "model"
    assert network.sent == []


@pytest.mark.parametrize(
    ("status", "state", "waits"),
    [(500, "unreachable", True), (429, "limited", True), (401, "invalid_key", False)],
)
def test_an_error_is_shown_and_never_repeated(client, network, tmp_path, status, state, waits):
    turn_on(client)
    network.replies = [status]
    assert ask(client)["mode"] != "model"
    assert ai(client)["state"] == state and len(network.sent) == 1
    network.next_minute()
    ask(client)
    with launch(tmp_path / "restarted") as again:
        sampled(again)
        assert ai(again)["state"] == state
        ask(again)
    assert len(network.sent) == 1, "nothing is sent during the pause, also after a restart"
    network.ahead += 3600
    if waits:
        assert ai(client)["state"] == "on"
        network.replies = [says("Waiting calmly helps, because prices move both ways.")]
        assert ask(client)["mode"] == "model"
    else:
        assert (ai(client)["state"], ai(client)["permission"]) == (state, "needed")
        assert turn_on(client)["state"] == "on"


def test_limits_above_the_free_plan_stop_it(client, network, monkeypatch):
    turn_on(client)
    network.replies = [says("Waiting calmly helps.")]
    monkeypatch.setitem(HEADERS, "x-ratelimit-limit-requests", "14400")
    ask(client)
    found = ai(client)
    assert (found["label"], found["permission"]) == ("Plan changed", "needed")
    network.ahead += 86400
    ask(client)
    assert len(network.sent) == 1


def payload(size=300):
    body = {"model": StandingQuota.model, "input": "x" * 200, "max_output_tokens": size}
    return json.dumps(body).encode()


def send(quota, name, headers=HEADERS):
    row = quota.reserve("standing", name, payload())
    quota.settle(row, status=200, headers=headers, data=USAGE)


@pytest.fixture
def quota(profile, network):
    permission.give(profile, "groq", ["free_plan"])
    return StandingQuota(profile)


def test_the_minute_the_hour_and_the_day_all_hold(quota, network, profile):
    most = {"rpm": 10, "rpd": 45, "tpm": 8000, "tpd": 200000}
    permission.write_private(profile / "account.json", json.dumps({"limits": most}))
    send(quota, "one")
    send(quota, "two")
    with pytest.raises(DomainError, match="minute has no room"):
        quota.reserve("standing", "three", payload())
    network.ahead += 31
    with pytest.raises(standing.IQPacing):
        quota.reserve("standing", "three", payload())
    for number in range(28):
        network.ahead += 31
        send(quota, f"more-{number}")
    network.ahead += 61
    assert quota.look().reason == "limit" and quota.remaining("standing")[0] == 0
    with pytest.raises(DomainError, match="allowance is used up"):
        quota.reserve("standing", "over-the-hour", payload())
    network.ahead += 3600
    for number in range(15):
        network.ahead += 31
        send(quota, f"later-{number}")
    network.ahead += 3601
    found = quota.look()
    assert found.reason == "limit", "45 is the owner's own daily limit, below the plan's"
    assert 0 < found.until - time.time() < 86400


def test_use_by_other_applications_is_respected(quota, network):
    send(quota, "one", HEADERS | {"x-ratelimit-remaining-requests": "0"})
    found = quota.look()
    assert found.reason == "limit" and found.until > time.time() + 60
    with pytest.raises(DomainError):
        quota.reserve("standing", "two", payload())
    network.ahead += 86400
    assert quota.look().reason is None


def test_one_question_at_a_time_and_a_crash_frees_the_place(quota, network):
    turn = quota.hold_turn("standing", "a", payload(), synthesis_tokens=1000)
    with pytest.raises(DomainError, match="Another question"):
        quota.hold_turn("standing", "b", payload(), synthesis_tokens=1000)
    with pytest.raises(DomainError, match="Another question"):
        quota.reserve("standing", "c", payload())
    assert quota.wait_for(1000, 1000) > 0
    quota.reserve("standing", "a", payload(), turn=turn)  # and then Kosh was killed
    network.ahead += standing.TURN + 1
    assert quota.look().reason == "transport-outcome-unknown"
    network.ahead += standing.REST
    assert quota.look().reason is None


def test_an_approved_session_has_the_key_to_itself(quota, network, profile):
    folder = profile / ".iq-quota"
    folder.mkdir(mode=0o700)
    with sqlite3.connect(folder / "account.sqlite3") as db:
        db.execute("CREATE TABLE charges(identity TEXT, at REAL, reserved INT, model TEXT)")
        db.execute("CREATE TABLE binding(expires REAL)")
        db.execute("INSERT INTO binding VALUES(?)", (time.time() + 600,))
        db.execute("INSERT INTO charges VALUES('s', ?, 47000, 'm')", (time.time(),))
    before = (folder / "account.sqlite3").read_bytes()
    assert quota.look().reason == "session"
    with pytest.raises(DomainError, match="approved session"):
        quota.reserve("standing", "a", payload())
    network.ahead += 601
    assert quota.look().reason == "limit", "what the session used counts towards the hour"
    assert (folder / "account.sqlite3").read_bytes() == before


def test_a_formal_session_counts_everyday_use(quota, profile, network):
    import hosted_evaluation

    send(quota, "one")
    [row] = lasting_use(profile, time.time() - 60)
    assert row["reserved"] > 300
    spent = hosted_evaluation.own_use(profile)
    assert (spent["requests"], spent["tokens"]) == (1, row["reserved"])
    (profile / ".standing/usage.sqlite3").write_bytes(b"damaged" * 100)
    with pytest.raises(DomainError):
        lasting_use(profile, 0)
    assert quota.look().reason == "records"


def test_the_last_check_sees_a_withdrawal(quota, profile):
    row = quota.reserve("standing", "a", payload())
    quota.require_dispatch(row, "a", f"Bearer {SECRET}")
    with pytest.raises(DomainError):
        quota.require_dispatch(row, "a", "Bearer another")
    permission.withdraw(profile)
    with pytest.raises(DomainError, match="turned on"):
        quota.require_dispatch(row, "a", f"Bearer {SECRET}")


def test_offline_and_a_missing_profile_build_nothing(profile, monkeypatch):
    assert standing.at_start()
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    assert standing.at_start() is None
    monkeypatch.delenv("KOSH_OFFLINE")
    connections.save(connections.Saved())
    assert standing.at_start() is None
