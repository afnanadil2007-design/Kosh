"""Open one fictional book with the hosted model on, for up to an hour.

    scripts/live_demo.py connect --profile PROFILE --book BOOK [--port N]
        asks each question in the terminal, then opens the book once you type "approve"

The same in two steps, with the answers in a file:

    scripts/live_demo.py prepare DIR --profile PROFILE   makes the book and its form, sends nothing
    scripts/live_demo.py open DIR --approve [--port N]   checks the account, then serves the book

``--book BOOK`` works on a private copy of a fictional book you already have, made with Kosh's own
backup and restore. The approval covers only that copy, so the original can't be changed or sent.
The copy's documents are never sent either.

``open`` is one approved hosted session. It uses the same form, checks and limits as an evaluation:
two requests a minute, no retry and no paid fallback. It allows 13 requests and 24,000 reserved
tokens unless the approval says otherwise, and never more than Kosh's own caps. PROFILE
holds the private key file free.env. Questions on the page then go to the model unless Kosh is
certain of the answer itself. Ctrl C closes the book. The session ends by itself after an hour.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import hosted_evaluation as hosted

SUITE = "demonstration"
PORT = 8925
REQUESTS, TOKENS = 13, 24000


def copied(book: Path, place: Path) -> None:
    """A copy made the way a backup is restored, so whatever was deleted stays deleted."""
    from kosh import document_erasure, memory_erasure
    from kosh.storage import SQLiteStore, decode

    store = SQLiteStore(book)
    with closing(store.connect()) as db:
        [setup] = db.execute("SELECT payload FROM companion_setup WHERE id=1").fetchone()
    receipts = memory_erasure.receipt_directory(store, decode(setup)["book_id"])
    papers = document_erasure.directory(store)
    with tempfile.TemporaryDirectory(dir=place.parent.parent) as folder:
        backup = Path(folder) / "backup"
        store.backup(backup)
        restore = [sys.executable, str(hosted.ROOT / "scripts/restore.py")]
        restore += ["--backup", str(backup), "--destination", str(place)]
        restore += ["--policy", str(receipts)] if receipts.is_dir() else ["--nothing-was-deleted"]
        restore += ["--document-policy", str(papers)] if papers.is_dir() else []
        done = subprocess.run(restore, capture_output=True, text=True, check=False)
    if done.returncode:
        raise SystemExit(f"The book couldn’t be copied. {done.stderr.strip()} Nothing was sent.")


def prepare(directory: Path, profile: Path, book: Path | None = None) -> Path:
    from conversation import BOOKS
    from fastapi.testclient import TestClient
    from kosh.main import create_app
    from test_companion_assistant import HEADERS

    os.environ["KOSH_OFFLINE"] = "1"
    if book:
        with TestClient(create_app(book.resolve()), headers=HEADERS) as client:
            if not client.get("/api/companion").json()["sample"]:
                raise SystemExit("Only a fictional sample book can be used. Nothing was sent.")
    directory.mkdir(mode=0o700)
    # The same layout as an evaluation, so each counts what the other has used.
    plan = {"suite": SUITE, "profile": str(profile.resolve()), "copied": bool(book)}
    plan["started"] = datetime.now(UTC).isoformat()
    hosted.write_once(directory / "plan.json", plan)
    here = directory / "session-1"
    (here / "books").mkdir(mode=0o700, parents=True)
    if book:
        copied(book.resolve(), here / "books/regular")
    else:
        with TestClient(create_app(here / "books/regular"), headers=HEADERS) as client:
            BOOKS["regular"](client)
    hosted.write_once(here / "account-check.json", hosted.FORM)
    return here


def answers(profile: Path) -> dict:
    """Ask what the owner has to read on the provider's own page. Nothing is assumed for them."""
    known = profile / "account.json"
    before = hosted.read(known) if known.exists() else {}
    form = json.loads(json.dumps(hosted.FORM))

    def ask(question: str, usual: object = "") -> str:
        given = typed(f"{question}{f' [{usual}]' if usual != '' else ''}: ")
        if not given and usual == "":
            raise SystemExit("Left blank, so nothing was sent.")
        return given or str(usual)

    def whole(question: str, usual: object = "") -> int:
        given = ask(question, usual)
        if not given.isdecimal():
            raise SystemExit("That has to be a whole number. Nothing was sent.")
        return int(given)

    print("Open console.groq.com in a browser and answer from what it shows today.\n")
    form["account_label"] = ask("Project name", before.get("account_binding", ""))
    for key, question in {
        "plan_is_free_with_billing_off": "Is the plan Free, with billing off?",
        "model_is_allowed_for_organisation_and_project": "Is openai/gpt-oss-120b allowed?",
        "zero_data_retention_is_on": "Is zero data retention on?",
        "nothing_else_uses_this_account_during_the_session": "Is every other app that uses this "
        "account idle for the next hour?",
    }.items():
        if ask(f"{question} (yes/no)").lower() not in {"y", "yes"}:
            raise SystemExit("Then a session can’t start. Nothing was sent.")
        form[key] = True
    if checked := str(before.get("verified_at_utc", ""))[:10]:
        print(f"\nThe account’s limits. Enter keeps the value confirmed on {checked}.")
    names = {
        "rpm": "Requests a minute",
        "rpd": "Requests a day",
        "tpm": "Tokens a minute",
        "tpd": "Tokens a day",
    }
    for key, name in names.items():
        form["limits"][key] = whole(name, before.get("limits", {}).get(key, ""))
    print("\nUse by other apps in the last 24 hours. Kosh counts its own.")
    form["used_by_anything_else_in_the_last_24_hours"] = {
        "requests": whole("Requests by other apps"),
        "tokens": whole("Tokens by other apps"),
    }
    form["where_each_value_came_from"] = ask("Where did you read these?", "Groq console, today")
    ledgers = [
        ledger
        for plan in profile.parent.parent.glob("*/plan.json")
        if Path(hosted.read(plan)["profile"]) == profile
        for ledger in plan.parent.glob("session-*/run.sqlite3")
    ]
    earlier = [row for ledger in ledgers for row in hosted.requests(ledger)]
    if not earlier:
        raise SystemExit(
            "Kosh has no record of an earlier request with this key. Use prepare, and fill in "
            "last_earlier_request from the first account check. Nothing was sent."
        )
    last = max(earlier, key=lambda row: row["at"])
    form["last_earlier_request"] = {
        "at": last["at"],
        # An unfinished request has no count. Its whole reservation stays charged.
        **{key: last[key] or 0 for key in ("reserved", "input", "output")},
    }
    return hosted.confirmed(form)


def typed(prompt: str) -> str:
    """One answer. Leaving with Ctrl C or Ctrl D is always before anything is sent."""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("\nStopped. Nothing was sent.") from None


def connect(profile: Path, book: Path, port: int, requests: int, tokens: int) -> None:
    from kosh.provider_config import offline

    if offline():
        raise SystemExit("KOSH_OFFLINE is on, so no session can start.")
    profile = profile.resolve()
    form = answers(profile)
    print(
        f"\nThis allows up to {requests} requests and {tokens:,} tokens for one hour, on the "
        "fictional book only.\nEach question sends your words and a few checked figures from that "
        "book. Your Journal, documents\nand real records are never sent. The first provider error "
        "ends the session."
    )
    if typed('Type "approve" to start, or Enter to stop: ').lower() != "approve":
        raise SystemExit("Not approved. Nothing was sent.")
    # Beside the other sessions, so each one counts what the rest have used.
    directory = profile.parent.parent / f"live-demo-{datetime.now(UTC):%Y%m%dT%H%M%S}"
    here = prepare(directory, profile, book)
    os.environ["KOSH_OFFLINE"] = "0"  # preparing is always offline; the owner has now approved
    (here / "account-check.json").write_text(json.dumps(form, indent=1) + "\n")
    open_book(directory, port, requests, tokens)


def command(here: Path, profile: Path, port: int) -> list[str]:
    return [
        *(sys.executable, "-m", "kosh", "--port", str(port)),
        *("--data", str((here / "books/regular").resolve()), "--groq-profile", str(profile)),
        *("--iq-development-run", str(here / "run.json"), "--iq-stage", hosted.STAGE),
    ]


def settings(here: Path) -> dict[str, str]:
    return os.environ | {
        "PYTHONPATH": str(hosted.ROOT / "backend"),
        "KOSH_OFFLINE": "0",
        "KOSH_SYNTHETIC_WALKTHROUGH_RUN": hosted.read(here / "run.json")["run_id"],
    }


def open_book(directory: Path, port: int, requests: int = REQUESTS, tokens: int = TOKENS) -> None:
    from kosh.iq_quota import IQQuota
    from kosh.primary_probe import run_probe

    here = directory / "session-1"
    if (here / "run.json").exists():
        raise SystemExit("This session was already used. Prepare another folder.")
    profile = hosted.profile_of(directory)
    caps = hosted.approved_caps(requests, tokens)
    manifest = hosted.authorise(directory, here, caps)
    limits = IQQuota(manifest)._proof()
    if limits["rpd"] < caps["calls"] or limits["tpd"] < caps["reserved_tokens"]:
        raise SystemExit("Nothing was sent. Too little is left today for a whole session.")
    check = asyncio.run(run_probe(manifest, profile, confirm=True))
    left = check.get("remaining_requests")
    if type(left) is not int or not hosted.enough_left(
        hosted.read(here / "account-check.json")["limits"], left
    ):
        raise SystemExit("Stopped after the account check: too little is left today.")
    print(f"The provider reports {left} requests left. Open http://127.0.0.1:{port}/#ai")
    print("The first question may have to wait a minute.", flush=True)
    os.chdir(hosted.ROOT)
    os.execve(sys.executable, command(here, profile, port), settings(here))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    first = commands.add_parser("prepare")
    first.add_argument("directory", type=Path)
    first.add_argument("--profile", type=Path, required=True)
    first.add_argument("--book", type=Path)
    both = commands.add_parser("connect")
    both.add_argument("--profile", type=Path, required=True)
    both.add_argument("--book", type=Path, required=True)
    second = commands.add_parser("open")
    second.add_argument("directory", type=Path)
    second.add_argument("--approve", required=True, action="store_true")
    for each in (both, second):
        each.add_argument("--port", type=int, default=PORT)
        each.add_argument("--requests", type=int, default=REQUESTS)
        each.add_argument("--tokens", type=int, default=TOKENS)
    given = parser.parse_args()
    if given.command == "connect":
        return connect(given.profile, given.book, given.port, given.requests, given.tokens)
    directory = given.directory.resolve()
    if given.command == "prepare":
        here = prepare(directory, given.profile, given.book)
        print(f"Nothing was sent. Fill in {here / 'account-check.json'}, then use open.")
    else:
        open_book(directory, given.port, given.requests, given.tokens)


if __name__ == "__main__":
    main()
