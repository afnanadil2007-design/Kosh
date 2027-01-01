import shutil

from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.storage import SQLiteStore
from test_companion_assistant import approve, ask, post, sampled


def test_draft_preferences_are_not_presented_as_confirmed_memory(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = sampled(client)
    result = ask(client, state, tool_names=["get_investor_memory"]).json()["tools"][0]
    assert result["details"]["confirmation_state"] == "unconfirmed-draft"
    assert result["details"]["profile_version"] is None
    assert result["details"]["confirmed_profile"] is None
    assert client.get("/api/companion/memory").json()["confirmed"] is None


def test_selective_erasure_clears_active_retrieval_and_old_backup_restore(tmp_path):
    book = tmp_path / "book"
    client = TestClient(create_app(book))
    state = approve(client, sampled(client))
    state = post(
        client,
        "/profile",
        {
            "expected_revision": state["setup"]["revision"],
            "profile": {
                **state["setup"]["profile"],
                "note": "erase this private note",
                "depth": "detailed",
                "interests": "costs",
            },
        },
    ).json()
    memory_question = "What investing preferences do you retain?"
    assert (
        ask(client, state, question=memory_question, tool_names=["get_investor_memory"]).status_code
        == 200
    )
    SQLiteStore(book).backup(tmp_path / "older-backup")
    payload = {
        "expected_revision": state["setup"]["revision"],
        "fields": ["note", "interests"],
        "conversations": False,
    }
    preview = post(client, "/memory/erase", payload).json()
    assert preview["applied"] is False and preview["conversations_removed"] == 1
    assert client.get("/api/companion/answers").json()
    assert post(client, "/memory/erase", {**payload, "confirm": True}).status_code == 200
    new = client.get("/api/companion").json()
    assert new["setup"]["profile"]["note"] == ""
    assert new["setup"]["profile"]["depth"] == "detailed"
    assert new["active_goal"] == state["active_goal"]
    assert new["portfolio"] == state["portfolio"]
    assert client.get("/api/companion/answers").json() == []
    assert "erase this private note" not in str(client.get("/api/companion/memory/export").json())
    following = ask(
        client,
        new,
        request_id="after_erasure_question",
        question=memory_question,
        tool_names=["get_investor_memory"],
    ).json()
    (memory,) = following["tools"]
    assert memory["name"] == "get_investor_memory"
    assert memory["details"]["confirmation_state"] == "partially-confirmed-after-erasure"
    assert "neutral defaults" in memory["summary"]
    shutil.copytree(tmp_path / "older-backup", tmp_path / "restored")
    restored = TestClient(create_app(tmp_path / "restored"))
    assert restored.get("/api/companion").json()["setup"]["profile"]["note"] == ""
    assert restored.get("/api/companion/answers").json() == []
    assert post(restored, "/memory/erase", {**payload, "confirm": True}).status_code == 422
    unrelated = TestClient(create_app(tmp_path / "other"))
    assert unrelated.get("/api/companion").json()["setup"]["revision"] == 0


def test_restore_cli_carries_latest_deletion_policy_to_another_workspace(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    client = TestClient(create_app(tmp_path / "original"))
    state = approve(client, sampled(client))
    SQLiteStore(tmp_path / "original").backup(tmp_path / "backup")
    assert (
        post(
            client,
            "/memory/erase",
            {
                "expected_revision": state["setup"]["revision"],
                "fields": ["interests"],
                "conversations": True,
                "confirm": True,
            },
        ).status_code
        == 200
    )
    policy = tmp_path / ".kosh-erasure" / state["setup"]["book_id"]
    script = Path(__file__).resolve().parents[2] / "scripts/restore.py"
    destination = tmp_path / "another-workspace" / "restored"
    subprocess.run(
        [
            sys.executable,
            str(script),
            "--backup",
            str(tmp_path / "backup"),
            "--destination",
            str(destination),
            "--policy",
            str(policy),
        ],
        check=True,
        capture_output=True,
    )
    restored = TestClient(create_app(destination))
    view = restored.get("/api/companion").json()
    assert view["active_goal"] == state["active_goal"]
    assert view["profiles"][0]["id"].startswith("erasure_")
    assert list((destination / ".erasure-policy").glob("*.json"))


def restoring(tmp_path, *arguments):
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts/restore.py"
    command = [sys.executable, str(script), "--backup", str(tmp_path / "backup")]
    command += ["--destination", str(tmp_path / "books/restored"), *map(str, arguments)]
    return subprocess.run(command, capture_output=True, text=True, cwd=tmp_path, timeout=30)


def test_restore_refuses_a_folder_that_isnt_this_books_deletion_record(tmp_path):
    """An empty path used to mean the current folder, which was then copied into itself."""
    client = TestClient(create_app(tmp_path / "original"))
    approve(client, sampled(client))
    SQLiteStore(tmp_path / "original").backup(tmp_path / "backup")
    another = tmp_path / ".kosh-erasure" / "another-book"
    another.mkdir(parents=True)
    for wrong in ("", tmp_path, another):
        done = restoring(tmp_path, "--policy", wrong)
        assert done.returncode and "deletion record" in done.stderr
        assert not (tmp_path / "books/restored").exists()


def test_a_book_that_never_deleted_anything_is_restored_when_the_person_says_so(tmp_path):
    client = TestClient(create_app(tmp_path / "original"))
    state = approve(client, sampled(client))
    SQLiteStore(tmp_path / "original").backup(tmp_path / "backup")
    silent = restoring(tmp_path)
    assert silent.returncode and not (tmp_path / "books/restored").exists()
    done = restoring(tmp_path, "--nothing-was-deleted")
    assert done.returncode == 0, done.stderr
    view = TestClient(create_app(tmp_path / "books/restored")).get("/api/companion").json()
    assert view["active_goal"] == state["active_goal"]


def test_saying_nothing_was_deleted_is_refused_when_the_backup_shows_otherwise(tmp_path):
    client = TestClient(create_app(tmp_path / "original"))
    state = approve(client, sampled(client))
    erase = {
        "expected_revision": state["setup"]["revision"],
        "fields": ["interests"],
        "conversations": True,
        "confirm": True,
    }
    assert post(client, "/memory/erase", erase).status_code == 200
    SQLiteStore(tmp_path / "original").backup(tmp_path / "backup")
    done = restoring(tmp_path, "--nothing-was-deleted")
    assert done.returncode and "has deletions" in done.stderr
