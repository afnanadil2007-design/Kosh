"""The live demonstration, against a fake network. Nothing here reaches a provider."""

import json
from unittest.mock import Mock

import live_demo
import pytest
from conversation import BOOKS
from fastapi.testclient import TestClient
from kosh.iq_quota import IQQuota
from kosh.main import create_app
from test_companion_assistant import HEADERS
from test_hosted_evaluation import EARLIER, FULL, campaign  # noqa: F401


def test_nothing_is_sent_until_the_form_is_complete_and_then_one_check(
    campaign,  # noqa: F811
    tmp_path,
):
    directory, network, monkeypatch = campaign
    opened = []
    monkeypatch.setattr(live_demo.os, "chdir", lambda _: None)
    monkeypatch.setattr(live_demo.os, "execve", lambda *given: opened.append(given))
    here = live_demo.prepare(tmp_path / "demo", directory / "profile")
    monkeypatch.setenv("KOSH_OFFLINE", "")
    with pytest.raises(SystemExit, match="Not confirmed yet"):
        live_demo.open_book(tmp_path / "demo", 8925)
    assert network.left == 90 and not opened

    form = json.loads((here / "account-check.json").read_text())
    form = {key: True if value is False else value for key, value in form.items()}
    form |= {"account_label": "fictional", "limits": FULL, "last_earlier_request": EARLIER}
    form["used_by_anything_else_in_the_last_24_hours"] = {"requests": 0, "tokens": 0}
    form["where_each_value_came_from"] = "a test"
    (here / "account-check.json").write_text(json.dumps(form))
    live_demo.open_book(tmp_path / "demo", 8925)
    assert network.left == 89  # the account check, and no question
    [(_, command, settings)] = opened
    assert command[command.index("--data") + 1] == str(here / "books/regular")
    assert settings["KOSH_SYNTHETIC_WALKTHROUGH_RUN"].startswith("assistant-")
    approval = json.loads((here / "run.json").read_text())
    assert approval["session_caps"] == {"calls": 13, "reserved_tokens": 24000}
    with pytest.raises(SystemExit, match="already used"):
        live_demo.open_book(tmp_path / "demo", 8925)


def test_connect_asks_everything_and_sends_nothing_without_the_word(
    campaign,  # noqa: F811
    tmp_path,
    capsys,
):
    directory, network, monkeypatch = campaign
    profile, book, opened = directory / "profile", tmp_path / "in-use", []
    with TestClient(create_app(book), headers=HEADERS) as client:
        BOOKS["regular"](client)
    monkeypatch.setattr(live_demo.os, "chdir", lambda _: None)
    monkeypatch.setattr(live_demo.os, "execve", lambda *given: opened.append(given))
    monkeypatch.setattr(
        live_demo.hosted,
        "requests",
        lambda _: [EARLIER | {"left_today": None}],
    )
    (directory / "session-1").mkdir(exist_ok=True)
    (directory / "session-1/run.sqlite3").touch()

    def answering(*lines):
        given = iter(lines)
        monkeypatch.setattr("builtins.input", lambda _: next(given))

    limits = [str(FULL[key]) for key in ("rpm", "rpd", "tpm", "tpd")]
    told = ["fictional", "yes", "yes", "yes", "yes", *limits, "0", "0", "a test"]
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    with pytest.raises(SystemExit, match="KOSH_OFFLINE is on"):
        live_demo.connect(profile, book, 8922, 13, 24000)
    monkeypatch.setenv("KOSH_OFFLINE", "")
    for leaving in (EOFError, KeyboardInterrupt):
        monkeypatch.setattr("builtins.input", Mock(side_effect=leaving))
        with pytest.raises(SystemExit, match="Nothing was sent"):
            live_demo.connect(profile, book, 8922, 13, 24000)
    for lines, reason in (
        (["fictional", "yes", "no"], "a session can’t start"),
        (["fictional", "yes", "yes", "yes", ""], "Left blank"),
        ([*told, ""], "Not approved"),
        ([*told, "yes"], "Not approved"),
    ):
        answering(*lines)
        with pytest.raises(SystemExit, match=reason):
            live_demo.connect(profile, book, 8922, 13, 24000)
    assert network.left == 90 and not opened
    assert not list(directory.parent.glob("live-demo-*"))

    answering(*told, "approve")
    live_demo.connect(profile, book, 8922, 13, 24000)
    assert network.left == 89 and len(opened) == 1
    [session] = directory.parent.glob("live-demo-*")
    approval = json.loads((session / "session-1/run.json").read_text())
    assert approval["session_caps"] == {"calls": 13, "reserved_tokens": 24000}
    assert "gsk_" not in capsys.readouterr().out


def test_a_book_in_use_can_be_approved_only_if_it_is_fictional(
    campaign,  # noqa: F811
    tmp_path,
):
    directory, _, monkeypatch = campaign
    profile = directory / "profile"
    with pytest.raises(SystemExit, match="Only a fictional sample book"):
        live_demo.prepare(tmp_path / "refused", profile, tmp_path / "mine")
    assert not (tmp_path / "refused").exists()

    book = tmp_path / "in-use"
    with TestClient(create_app(book), headers=HEADERS) as client:
        BOOKS["documents"](client)
        assert client.get("/api/library").json()["documents"]
    here = live_demo.prepare(tmp_path / "allowed", profile, book)
    form = json.loads((here / "account-check.json").read_text())
    form = {key: True if value is False else value for key, value in form.items()}
    form |= {"account_label": "fictional", "limits": FULL, "last_earlier_request": EARLIER}
    form["used_by_anything_else_in_the_last_24_hours"] = {"requests": 0, "tokens": 0}
    form["where_each_value_came_from"] = "a test"
    (here / "account-check.json").write_text(json.dumps(form))
    monkeypatch.setenv("KOSH_OFFLINE", "")
    run = live_demo.hosted.authorise(tmp_path / "allowed", here)
    [[approved]] = json.loads(run.read_text())["fixtures"].values()
    place = here / "books/regular"
    assert approved["path"] == str(place.resolve()) and approved["documents"] == []
    assert str(place.resolve()) in live_demo.command(here, profile, 1)
    with TestClient(create_app(place), headers=HEADERS) as client:
        assert client.get("/api/library").json()["documents"]
    IQQuota(run)  # Kosh's own check: an approval covers only books kept inside its session
