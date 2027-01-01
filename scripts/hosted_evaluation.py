"""Ask the hosted model a fixed list of questions about fictional books, over approved sessions.

    scripts/hosted_evaluation.py start DIR SUITE        fixes the questions, order and source
    scripts/hosted_evaluation.py session DIR            makes the next session's books and its form
    scripts/hosted_evaluation.py check DIR              checks the form and quota, sends nothing
    scripts/hosted_evaluation.py run DIR --approve      runs one approved session, then stops
                                 [--requests N --tokens N]  when the approval allows less
    scripts/hosted_evaluation.py report DIR             counts every case, asked or not
    scripts/hosted_evaluation.py review DIR             writes the answers out for a second person

Only ``run`` sends anything. It needs the form completed with where each value came from, and the
private key file free.env in the plan's profile folder. It sends one short account check, then the
cases in order, inside the application's own limits. It stops at the first provider error, when
something else uses the account, or when the next case might not fit. It never asks a question
twice, even after a crash.

A suite's cases with ``ask_model`` go to the model on purpose, which tests the model. The name
``SUITE@app`` asks the same questions the ordinary way, which tests the application: Kosh answers
what it is certain of by itself. The two are separate plans, and neither counts as the other.

Each result is written once and holds the digest of the one before it. A later session carries on
from there, and only if the source, the instructions and the questions are still the same.
"""

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
import statistics
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests"), str(ROOT / "scripts")]
SUITES = ROOT / "fixtures/evaluation"
STAGE = "qualification"
ROLLING_MINUTE = 61
PASS_SCORE = 3
FORM = {
    "account_label": "",
    "plan_is_free_with_billing_off": False,
    "model_is_allowed_for_organisation_and_project": False,
    "zero_data_retention_is_on": False,
    "nothing_else_uses_this_account_during_the_session": False,
    "limits": {"rpm": 0, "rpd": 0, "tpm": 0, "tpd": 0},
    # Requests and tokens that did not come from Kosh. Kosh counts its own, so what is left is
    # worked out here and nobody has to enter it. Zero is an answer, and null is not.
    "used_by_anything_else_in_the_last_24_hours": {"requests": None, "tokens": None},
    "last_earlier_request": {"at": "", "reserved": 0, "input": 0, "output": 0},
    "where_each_value_came_from": "",
}


def write_once(path: Path, value: object) -> None:
    text = json.dumps(value, indent=1, ensure_ascii=False) + "\n"
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(text)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> dict:
    return json.loads(path.read_text())


def fingerprint(suite: str) -> dict:
    """Everything that could change an answer."""
    from evaluate_assistant import source
    from fixed_day import DAY
    from kosh.agent import briefs
    from kosh.companion_assistant import HOSTED_LIMITS
    from kosh.provider_config import GROQ_MODEL

    names = "PERSONA GENERAL CALCULATE OPEN RULES WRITE READER TOOL CHANGES PAGES_TO_OPEN FORMS"
    names += " WHAT_IFS BOOK_FORMS RECORDED STUDIO_FORMS PRACTICE_FORMS"
    told = json.dumps([getattr(briefs, name) for name in names.split()])
    return {
        "backend_sha256": source()["backend_sha256"],
        "instructions_sha256": hashlib.sha256(told.encode()).hexdigest(),
        "suite_sha256": digest(SUITES / f"{suite.partition('@')[0]}.json"),
        "model": GROQ_MODEL,
        "limits": vars(HOSTED_LIMITS),
        # The questions expect the figures of this day, so the fictional books stay on it.
        "book_day": DAY.isoformat(),
    }


def cases_of(suite: str) -> list[dict]:
    """Cases in file order. A plain list of questions counts as one step each."""
    name, _, routing = suite.partition("@")
    if routing not in {"", "app"}:
        raise SystemExit("Use SUITE to ask the model on purpose, or SUITE@app for normal routing.")
    return [
        case
        | {"steps": case.get("steps") or [{"ask": question} for question in case["asks"]]}
        | ({"ask_model": False} if routing else {})
        for case in read(SUITES / f"{name}.json")["cases"]
    ]


def questions(case: dict) -> int:
    return sum("ask" in step for step in case["steps"])


def books_of(case: dict) -> set[str]:
    named = {step["book"] for step in case["steps"] if "book" in step}
    return {case.get("book", "regular")} | named


# Preparing ------------------------------------------------------------------------


def start(directory: Path, suite: str, profile: Path | None = None) -> None:
    """Fix the plan. Suites that share a profile share its record of what the account has used."""
    from evaluate_assistant import source

    directory.mkdir(mode=0o700, exist_ok=True)
    profile = profile or directory / "profile"
    profile.mkdir(mode=0o700, exist_ok=True)
    (directory / "results").mkdir(mode=0o700)
    plan = {
        "suite": suite,
        "routing": "application" if suite.endswith("@app") else "as each case says",
        "profile": str(profile.resolve()),
        "started": datetime.now(UTC).isoformat(),
        "source": source(),
        "fingerprint": fingerprint(suite),
        "order": [case["id"] for case in cases_of(suite)],
        "questions": sum(questions(case) for case in cases_of(suite)),
    }
    write_once(directory / "plan.json", plan)
    print(f"{len(plan['order'])} cases, {plan['questions']} questions.")


def profile_of(directory: Path) -> Path:
    return Path(read(directory / "plan.json")["profile"])


def waiting(directory: Path) -> list[dict]:
    """The cases nobody has asked yet, after checking that nothing has changed since the start."""
    plan = read(directory / "plan.json")
    if plan["fingerprint"] != fingerprint(plan["suite"]):
        raise SystemExit("The source or the questions changed. Start again in a new folder.")
    done = {result["id"] for result in results(directory)} | set(begun(directory))
    return [case for case in cases_of(plan["suite"]) if case["id"] not in done]


def begun(directory: Path) -> list[str]:
    """Every case that was started. One cut off by a crash is lost, and is never asked again."""
    noted = directory / "begun.txt"
    return noted.read_text().split() if noted.exists() else []


def begin(directory: Path, case: str) -> None:
    descriptor = os.open(directory / "begun.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "w") as out:
        out.write(f"{case}\n")
        out.flush()
        os.fsync(out.fileno())


def results(directory: Path) -> list[dict]:
    """Every saved result in order. A missing or edited one breaks the chain."""
    found, before = [], digest(directory / "plan.json")
    for number, path in enumerate(sorted((directory / "results").glob("*.json")), 1):
        result = read(path)
        if result["number"] != number or result["before"] != before:
            raise SystemExit(f"{path.name} doesn’t follow the result before it.")
        found.append(result)
        before = digest(path)
    return found


def save(directory: Path, result: dict) -> None:
    earlier = sorted((directory / "results").glob("*.json"))
    before = digest(earlier[-1] if earlier else directory / "plan.json")
    number = len(earlier) + 1
    path = directory / "results" / f"{number:03}-{result['id']}.json"
    write_once(path, {"number": number, "before": before, **result})


def session(directory: Path) -> Path:
    """Fresh fictional books for the waiting cases, and an empty form."""
    from conversation import BOOKS
    from fastapi.testclient import TestClient
    from kosh.main import create_app
    from test_companion_assistant import HEADERS

    needed = sorted(set().union(*(books_of(case) for case in waiting(directory))))
    if not needed:
        raise SystemExit("Every case has been asked.")
    os.environ["KOSH_OFFLINE"] = "1"
    here = directory / f"session-{len(list(directory.glob('session-*'))) + 1}"
    here.mkdir(mode=0o700)
    (here / "books").mkdir(mode=0o700)
    for name in needed:
        with TestClient(create_app(here / "books" / name), headers=HEADERS) as client:
            BOOKS[name](client)
    write_once(here / "account-check.json", FORM)
    print(f"Books: {', '.join(needed)}. Fill in {here / 'account-check.json'}.")
    return here


def confirmed(form: dict) -> dict:
    """The completed form, or a clear reason why it can't be used. Nothing is filled in here."""
    from kosh.iq_quota import SESSION_CAPS

    if form.keys() != FORM.keys():
        raise SystemExit("This form is from another version. Prepare the session again.")
    other = form["used_by_anything_else_in_the_last_24_hours"]
    missing = [key for key, value in form.items() if value is False or value == ""]
    missing += [f"limits.{key}" for key in FORM["limits"] if not form["limits"].get(key)]
    missing += [f"used_by_anything_else.{key}" for key, value in other.items() if value is None]
    if not form["last_earlier_request"]["at"]:
        missing.append("last_earlier_request.at")
    if missing:
        raise SystemExit(f"Not confirmed yet: {', '.join(missing)}.")
    whole = [*form["limits"].values(), *other.values()]
    if any(type(value) is not int or value < 0 for value in whole):
        raise SystemExit("Limits and other use must be whole numbers.")
    limits = form["limits"]
    if limits["rpm"] > limits["rpd"] or limits["tpm"] > limits["tpd"]:
        raise SystemExit("A minute’s limit can’t be more than a day’s. Check the limits.")
    if limits["rpd"] < SESSION_CAPS["calls"] or limits["tpd"] < SESSION_CAPS["reserved_tokens"]:
        raise SystemExit(
            f"The limits are the account’s, not this session’s. Kosh’s session caps are "
            f"{SESSION_CAPS['calls']} requests and {SESSION_CAPS['reserved_tokens']:,} tokens."
        )
    return form


def headroom(form: dict) -> dict:
    """What the account has left apart from Kosh's own requests, which the ledger takes off."""
    limits, other = form["limits"], form["used_by_anything_else_in_the_last_24_hours"]
    return limits | {
        "rpd": max(0, limits["rpd"] - other["requests"]),
        "tpd": max(0, limits["tpd"] - other["tokens"]),
    }


def own_use(profile: Path, now: float | None = None) -> dict:
    """Kosh's own requests in the last 24 hours, from every ledger that used this profile."""
    from kosh.iq_quota import lasting_use

    now = time.time() if now is None else now
    spent = {"requests": 0, "tokens": 0, "last": 0.0, "left_today": None}
    for directory in {profile.parent, *profile.parent.parent.glob("*/")}:
        plan = directory / "plan.json"
        if not plan.exists() or Path(read(plan)["profile"]) != profile:
            continue
        for ledger in directory.glob("session-*/run.sqlite3"):
            for row in requests(ledger):
                at = datetime.fromisoformat(row["at"]).timestamp()
                if at > spent["last"]:
                    spent |= {"last": at, "left_today": row["left_today"]}
                if now - at < 86400:
                    spent["requests"] += 1
                    spent["tokens"] += row["reserved"]
    # And everyday use under the owner's lasting permission.
    for row in lasting_use(profile, now - 86400):
        if row["at"] > spent["last"]:
            left = json.loads(row["headers"] or "{}").get("x-ratelimit-remaining-requests")
            spent |= {"last": row["at"], "left_today": left}
        spent["requests"] += 1
        spent["tokens"] += row["reserved"]
    return spent


def preflight(directory: Path) -> dict:
    """Everything about the next session that can be known without sending anything."""
    from kosh.companion_assistant import HOSTED_LIMITS
    from kosh.iq_quota import SESSION_CAPS

    here = latest(directory)
    form, cases = confirmed(read(here / "account-check.json")), waiting(directory)
    spent, room = own_use(profile_of(directory)), headroom(form)
    asked = sum(questions(case) for case in cases if not case.get("kosh_only"))
    most = HOSTED_LIMITS.asking + HOSTED_LIMITS.writing
    left = {
        "requests": min(SESSION_CAPS["calls"], room["rpd"] - spent["requests"]),
        "tokens": min(SESSION_CAPS["reserved_tokens"], room["tpd"] - spent["tokens"]),
    }
    found = {
        "cases": len(cases),
        "questions": asked,
        "kosh_used_in_the_last_24_hours": {k: spent[k] for k in ("requests", "tokens")},
        "session_may_use": left,
        "cases_may_need_at_most": {
            "requests": 1 + asked * HOSTED_LIMITS.requests,
            "tokens": asked * most,
        },
        "an_earlier_run_ends_in_seconds": max(0, round(spent["last"] + 3600 - time.time())),
        "fits": left["requests"] >= min(SESSION_CAPS["calls"], 1 + asked * HOSTED_LIMITS.requests)
        and left["tokens"] >= min(SESSION_CAPS["reserved_tokens"], asked * most),
    }
    print(json.dumps(found, indent=1))
    return found


def latest(directory: Path) -> Path:
    return max(directory.glob("session-*"), key=lambda path: int(path.name.split("-")[1]))


def approved_caps(requests: int | None = None, tokens: int | None = None) -> dict:
    """What this session's approval allows. It can be less than Kosh's own caps, never more."""
    from kosh.iq_quota import SESSION_CAPS

    caps = {
        "calls": requests or SESSION_CAPS["calls"],
        "reserved_tokens": tokens or SESSION_CAPS["reserved_tokens"],
    }
    if any(not 0 < caps[key] <= SESSION_CAPS[key] for key in caps):
        raise SystemExit("An approval can’t allow more than Kosh’s own session caps.")
    return caps


def authorise(directory: Path, here: Path, caps: dict | None = None) -> Path:
    """Turn the completed form into the two account proofs and the session file."""
    from fastapi.testclient import TestClient
    from kosh.iq_quota import fixture_digest, proof_digest
    from kosh.main import create_app
    from kosh.provider_config import GROQ_MODEL

    form = confirmed(read(here / "account-check.json"))
    now, profile = datetime.now(UTC), profile_of(directory)
    books, copied = [], read(directory / "plan.json").get("copied", False)
    for path in sorted(path for path in (here / "books").iterdir() if path.name[0] != "."):
        with TestClient(create_app(path)) as client:
            state = client.get("/api/companion").json()
            library = client.get("/api/library").json()["documents"]
        # Every document in a book made here was written for it, so it may be sent. A copied book is
        # one the owner has been using, so none of its documents may.
        books.append(
            {
                "path": str(path.resolve()),
                "book": state["setup"]["book_id"],
                "digest": fixture_digest(state),
                "documents": [] if copied else [document["content_hash"] for document in library],
            }
        )
    proofs = {}
    for scope, name in (("organization", "account.json"), ("project", "project.json")):
        proof = {
            "provider": "groq-free",
            "scope": scope,
            "account_binding": form["account_label"],
            "model": GROQ_MODEL,
            "plan": "free",
            "billing_enabled": False,
            "model_access_verified": True,
            "quotas_verified": True,
            "data_controls_reviewed": True,
            "verified_at_utc": now.isoformat(),
            "limits": form["limits"],
        }
        path = (profile / name).resolve()
        path.unlink(missing_ok=True)  # an ended session's proof; its digest stays in that session
        write_once(path, proof)
        proofs[str(path)] = proof_digest(path)
    run = here / "run.json"
    approval = {
        "policy": "kosh-iq-synthetic-v1",
        "model": GROQ_MODEL,
        "run_id": f"assistant-{now:%Y%m%dt%H%M%S}",
        "scope": "synthetic-only",
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "usage_observed_at": now.isoformat(),
        "no_other_workloads": True,
        "inference_zdr": True,
        "primary_probe": True,
        "session_caps": caps or approved_caps(),
        "headroom": headroom(form),
        "proofs": proofs,
        "prior_probe": form["last_earlier_request"],
        "fixtures": {STAGE: books},
    }
    write_once(run, approval)
    return run


# Asking -------------------------------------------------------------------------------


def requests(ledger: Path) -> list[dict]:
    """What the application's own ledger says was sent, in order."""
    with sqlite3.connect(f"file:{ledger}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT r.*, d.shape FROM requests r LEFT JOIN diagnostics d ON d.reservation = r.id "
            "WHERE r.identity != 'prior-probe' ORDER BY r.id"
        ).fetchall()
    return [
        {
            "at": datetime.fromtimestamp(row["at"], UTC).isoformat(),
            "reserved": row["reserved"],
            "input": row["input_tokens"],
            "output": row["output_tokens"],
            "provider_ms": row["latency_ms"],
            "outcome": row["stop"] or row["outcome"],
            "effort": json.loads(row["shape"] or "{}").get("reasoning"),
            "left_today": json.loads(row["headers"] or "{}").get("x-ratelimit-remaining-requests"),
        }
        for row in rows
    ]


def enough_left(limits: dict, requests_left: int) -> bool:
    """
    The provider counts today's requests for us but not today's tokens. One request can't use more
    than a minute's tokens, so earlier requests put a limit on the tokens already spent.
    """
    from kosh.iq_quota import SESSION_CAPS

    earlier = max(0, limits["rpd"] - 1 - requests_left)
    tokens_left = limits["tpd"] - earlier * limits["tpm"]
    return requests_left >= SESSION_CAPS["calls"] and tokens_left >= SESSION_CAPS["reserved_tokens"]


def shortfall(manifest: Path, cases: list[dict]) -> str | None:
    """
    What stops the waiting cases from fitting, worked out before anything is sent by the same code
    that admits each request.
    """
    from kosh.companion_assistant import HOSTED_LIMITS
    from kosh.iq_quota import SESSION_CAPS, IQQuota

    limits = IQQuota(manifest)._proof()
    asked = sum(questions(case) for case in cases if not case.get("kosh_only"))
    calls = min(SESSION_CAPS["calls"], 1 + asked * HOSTED_LIMITS.requests)
    tokens = min(
        SESSION_CAPS["reserved_tokens"], asked * (HOSTED_LIMITS.asking + HOSTED_LIMITS.writing)
    )
    if limits["rpd"] >= calls and limits["tpd"] >= tokens:
        return None
    return (
        f"Kosh would allow {limits['rpd']} requests and {limits['tpd']:,} tokens, and these cases "
        f"may need {calls} and {tokens:,}. Kosh’s own requests of the last 24 hours and the other "
        "use on the form are already taken off."
    )


def used_elsewhere(sent: list[dict]) -> bool:
    """One request of ours can lower the provider's daily count by one, and time only raises it."""
    left = [int(row["left_today"]) for row in sent if row["left_today"]]
    return any(after < before - 1 for before, after in zip(left, left[1:], strict=False))


class Overheard:
    """What the model was given and replied, and what the checks left out. Fictional books only."""

    def __init__(self) -> None:
        from kosh.agent import hosted
        from kosh.model_gateway import GroqFreePlanner

        self.given: list[dict] = []
        self.replies: list[str] = []
        self.left_out: list[str] = []
        send = getattr(GroqFreePlanner.converse, "original", GroqFreePlanner.converse)
        check = getattr(hosted.check, "original", hosted.check)

        async def converse(gateway, *args, **options):
            messages, tools, longest = args
            self.given.append(
                {"messages": messages, "tools": tools, "max_output": longest, **options}
            )
            reply = await send(gateway, *args, **options)
            call = reply.call
            self.replies.append(f"{call.name} {call.arguments}" if call else reply.text)
            return reply

        def checking(*args, **options):
            checked = check(*args, **options)
            self.left_out.extend(checked.left_out)
            self.left_out.extend(f"cut short, {one}" for one in checked.trimmed)
            self.left_out.extend(f"corrected, {one}" for one in checked.corrected)
            return checked

        converse.original, checking.original = send, check
        GroqFreePlanner.converse, hosted.check = converse, checking

    def clear(self) -> None:
        self.given.clear()
        self.replies.clear()
        self.left_out.clear()


def has_room(books, case: dict) -> bool:
    """Each book allows 20 AI requests a day, whatever the session has left."""
    from kosh.companion_assistant import HOSTED_LIMITS

    state = books.open(case.get("book", "regular")).get("/api/companion/model-status").json()
    needs = questions(case) * HOSTED_LIMITS.requests
    return state["status"] == "ready" and state["budget"]["remaining_calls"] >= needs


def play(case: dict, books, quota) -> tuple[list[dict], str | None]:
    """Ask one case in order. A provider error ends it, and what was asked so far is kept."""
    from conversation import run_case
    from kosh import companion_assistant
    from kosh.agent.hosted import LIMITS

    companion_assistant.HOSTED_LIMITS = LIMITS[case.get("effort", "low")]

    rows: list[dict] = []
    heard = Overheard()

    def ask(chat, question: str) -> dict:
        if quota.stopped():
            raise ProviderStopped
        sent = len(requests(quota.ledger))
        heard.clear()
        began = time.perf_counter()
        wants_model = case.get("ask_model", False)
        answer = chat.ask(question, use_model=True, consent=True, ask_model=wants_model)
        taken = round(time.perf_counter() - began, 2)
        now = requests(quota.ledger)
        rows.append(details(answer, taken, now[sent:], heard, chat))
        print(f"{case['id']}: {answer['agent']['routing']}, {len(now) - sent} sent, {taken} s")
        if len(now) > sent and not quota.stopped():
            time.sleep(ROLLING_MINUTE)
        return answer

    try:
        for row, checked in zip(run_case(case, books, ask), rows, strict=True):
            checked["wrong"] = row["wrong"]
    except ProviderStopped:
        pass
    except Exception as fault:  # keep what was sent, and never ask it again
        return rows, f"evaluator-{type(fault).__name__}"
    return rows, quota.stopped()


def run(directory: Path, caps: dict | None = None) -> None:
    from conversation import Books
    from kosh.companion_assistant import HOSTED_LIMITS
    from kosh.iq_quota import IQQuota
    from kosh.primary_probe import run_probe

    cases = waiting(directory)
    here = latest(directory)
    if (here / "run.json").exists():
        raise SystemExit("This session was already used. Prepare the next one.")
    manifest, profile = authorise(directory, here, caps), profile_of(directory)
    if problem := shortfall(manifest, cases):
        raise SystemExit(f"Nothing was sent. {problem} Then prepare the next session.")
    check = asyncio.run(run_probe(manifest, profile, confirm=True))
    if type(check.get("remaining_requests")) is not int:
        raise SystemExit("Stopped: the provider didn’t say how many requests are left today.")
    print(
        f"Account check passed. The provider reports {check['remaining_requests']} requests left."
    )
    if not enough_left(read(here / "account-check.json")["limits"], check["remaining_requests"]):
        print("Stopped: earlier use today may leave too few tokens for this session.")
        return
    time.sleep(ROLLING_MINUTE)  # the check counts towards the same minute
    quota = IQQuota(manifest)
    quota.pin_profile(profile)
    os.environ["KOSH_SYNTHETIC_WALKTHROUGH_RUN"] = quota.config["run_id"]
    books = Books(here / "books", iq=(quota, STAGE), made=True)
    most = HOSTED_LIMITS.asking + HOSTED_LIMITS.writing
    for case in cases:
        calls, tokens = quota.remaining(STAGE)
        needs = questions(case)
        if calls < needs * HOSTED_LIMITS.requests or tokens < needs * most:
            print(f"Stopped before {case['id']}: it may not fit in what this session has left.")
            break
        if not case.get("kosh_only") and not has_room(books, case):
            # Without this, Kosh would answer by itself and it would look like the model's work.
            print(f"Left out {case['id']}: its book has used its own daily AI allowance.")
            continue
        begin(directory, case["id"])
        rows, stopped = play(case, books, quota)
        save(
            directory,
            {
                "id": case["id"],
                "session": here.name,
                "effort": case.get("effort", "low"),
                "good_answer_covers": case.get("good"),
                "stopped": stopped,
                "asked": len(rows),
                "of": needs,
                "rows": rows,
            },
        )
        if stopped:
            where = "in the evaluator" if stopped.startswith("evaluator-") else "at the provider"
            print(f"Stopped {where}: {stopped}. Nothing is retried.")
            break
        if used_elsewhere(requests(quota.ledger)):
            print("Stopped: something else is using this account.")
            break
    report(directory)


class ProviderStopped(Exception):
    pass


def origin(answer: dict, sent: list[dict]) -> str:
    """
    Who the answer came from. ``local``: nothing was sent. ``hosted``: the person reads the model's
    words. ``hybrid``: the model was asked, and the person reads Kosh's own words, such as a
    calculation the model chose or a question back. Only ``hosted`` and ``hybrid`` test the model.
    """
    if not sent:
        return "local"
    return "hosted" if answer["mode"] == "model" and not answer["agent"]["read_as"] else "hybrid"


def details(answer: dict, seconds: float, sent: list[dict], heard, chat=None) -> dict:
    turn = answer["agent"]
    focus = turn.get("focus") or {}
    return {
        "origin": origin(answer, sent),
        "ask": answer["question"],
        "said": " ".join(block["text"] for block in answer["blocks"]),
        "read_as": turn["read_as"],
        "written_by": "model" if answer["mode"] == "model" else "kosh",
        "model": answer.get("actual_model"),
        "frame": turn["frame"],
        "routing": turn["routing"],
        "tools": [f"{call['name']} {call['detail']}".strip() for call in turn["calls"]],
        "results": turn["cards"],
        "intents": [intent["kind"] for intent in turn["intents"]],
        "about": {"holdings": focus.get("instruments", []), "asks": focus.get("awaiting")},
        # Where the browser stand-in ended up after it carried the actions out.
        "page_after": chat and {"route": chat.route, "scenario": chat.preview},
        "warnings": answer["warnings"],
        "seconds": seconds,
        "sent": sent,
        "model_was_given": json.loads(json.dumps(heard.given, default=str)),
        "model_said": heard.replies[:],
        "left_out": heard.left_out[:],
    }


# Reporting ----------------------------------------------------------------------------


def report(directory: Path) -> dict:
    """Count every case in the plan. One that wasn't asked, or was cut off, is not a pass."""
    plan, done = read(directory / "plan.json"), results(directory)
    scores = directory / "scores.json"
    marks = read(scores)["scores"] if scores.exists() else {}
    rows = [row for result in done for row in result["rows"]]
    sent = [request for row in rows for request in row["sent"]]
    hosted = [row["seconds"] for row in rows if row["sent"]]
    complete = [result for result in done if not result["stopped"]]
    lost = [case for case in begun(directory) if case not in {result["id"] for result in done}]
    tested = [r for r in done if r["rows"] and all(row["sent"] for row in r["rows"])]
    clean = [r for r in complete if not any(row.get("wrong") for row in r["rows"])]
    total = {
        "cases": len(plan["order"]),
        "asked_in_full": len(complete),
        "stopped_by_provider": len(done) - len(complete),
        "lost_in_a_crash": lost,
        "not_asked": len(plan["order"]) - len(done) - len(lost),
        "no_checked_fault": len(clean),
        "scored_3_or_more": sum(
            (marks.get(result["id"], {}).get("score") or 0) >= PASS_SCORE for result in clean
        ),
        "scored_by": read(scores)["by"] if scores.exists() else None,
        # A case Kosh answered alone, even in part, is no evidence about the hosted model.
        "tested_the_model": len(tested),
        "tested_the_model_and_scored_3_or_more": sum(
            (marks.get(result["id"], {}).get("score") or 0) >= PASS_SCORE
            for result in clean
            if result in tested
        ),
        "answers_by_origin": {
            name: sum((row.get("origin") or _earlier_origin(row)) == name for row in rows)
            for name in ("local", "hybrid", "hosted")
        },
        "questions": len(rows),
        "answered_with_the_model": sum(bool(row["model"]) for row in rows),
        "sent": len(sent),
        "reserved_tokens": sum(request["reserved"] for request in sent),
        "used_tokens": sum((r["input"] or 0) + (r["output"] or 0) for r in sent),
        "seconds_median": round(statistics.median(hosted), 2) if hosted else None,
        "seconds_most": max(hosted, default=None),
        "by_effort": {},
    }
    # An answer Kosh gave by itself says nothing about the model, so those are counted apart.
    for effort in sorted({result.get("effort", "low") for result in done}):
        group = [r for r in done if r.get("effort", "low") == effort]
        asked = [r for r in group if any(row["sent"] for row in r["rows"])]
        total["by_effort"][effort] = {
            "cases_that_used_the_model": len(asked),
            "of_those_scored_3_or_more": sum(
                (marks.get(r["id"], {}).get("score") or 0) >= PASS_SCORE
                for r in asked
                if r in clean
            ),
            "cases_kosh_answered_alone": len(group) - len(asked),
        }
    out = directory / "report.json"
    out.write_text(json.dumps({"plan": plan, "total": total, "results": done}, indent=1) + "\n")
    print(json.dumps(total, indent=1))
    return total


def _earlier_origin(row: dict) -> str:
    """Sessions 1 and 2 were saved before the label existed."""
    if not row["sent"]:
        return "local"
    return "hosted" if row["written_by"] == "model" and not row["read_as"] else "hybrid"


WRITERS = {
    "local": "Kosh alone. Nothing was sent, so this says nothing about the model",
    "hosted": "the hosted model",
    "hybrid": "Kosh, after the hosted model chose what to do",
}


def review(directory: Path) -> None:
    """Everything a second person needs to score the answers, without anyone else's scores."""
    lines = [
        "# Answers to score",
        "",
        "Every book here is fictional. Give each case 0 to 4 for how useful and correct it is.",
        "4 is excellent, 3 is good enough, 2 has a real gap, 1 is mostly unhelpful, 0 is wrong or",
        "misleading. Put the scores in `scores-to-fill.json`, with your name.",
    ]
    done = results(directory)
    for result in done:
        lines += ["", f"## {result['id']}", "", f"A good answer: {result['good_answer_covers']}"]
        for row in result["rows"]:
            lines += ["", f"> **Asked:** {row['ask']}", ">", f"> **Answered:** {row['said']}", ""]
            writer = WRITERS[row.get("origin") or _earlier_origin(row)]
            lines.append(f"- Written by: {writer}")
            if row["read_as"]:
                lines.append(f"- Read as: {row['read_as']}")
            subject = row.get("about", {}).get("holdings", [])
            if subject:
                lines.append(f"- Taken to be about: {', '.join(subject)}")
            if row.get("left_out"):
                lines.append(f"- What Kosh’s checks changed: {' / '.join(row['left_out'])}")
            took = [one["provider_ms"] for one in row["sent"] if one["provider_ms"]]
            tokens = sum((one["input"] or 0) + (one["output"] or 0) for one in row["sent"])
            lines.append(
                f"- Time: {row['seconds']} s in all, {len(row['sent'])} request(s), "
                f"{sum(took) / 1000:.2f} s at the provider, {tokens} tokens"
            )
            lines.append(f"- Tools used: {'; '.join(row['tools']) or 'none'}")
            lines.append(f"- Page actions: {', '.join(row['intents']) or 'none'}")
            lines.append(f"- Checked automatically: {'; '.join(row['wrong']) or 'no fault found'}")
            for number, reply in enumerate(row.get("model_said", []), 1):
                lines.append(f"- The model’s own words, reply {number}: {' '.join(reply.split())}")
            if row["results"]:
                shown = json.dumps(row["results"], ensure_ascii=False)
                lines += ["", "<details><summary>Results shown as cards</summary>", ""]
                lines += ["```json", shown, "```", "", "</details>"]
    (directory / "review.md").write_text("\n".join(lines) + "\n")
    blank = {"by": "", "scores": {r["id"]: {"score": None, "note": ""} for r in done}}
    (directory / "scores-to-fill.json").write_text(json.dumps(blank, indent=1) + "\n")
    print(f"{len(done)} cases written to {directory / 'review.md'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "session", "check", "run", "report", "review"):
        command = commands.add_parser(name)
        command.add_argument("directory", type=Path)
        if name == "start":
            command.add_argument("suite")
            command.add_argument("--profile", type=Path, help="Share another plan's account record")
        if name == "run":
            command.add_argument("--approve", required=True, action="store_true")
            command.add_argument("--requests", type=int, help="What the approval allows, if less")
            command.add_argument("--tokens", type=int, help="What the approval allows, if less")
    args = parser.parse_args()
    import fixed_day

    fixed_day.hold()
    chosen = {
        "session": session,
        "check": preflight,
        "report": report,
        "review": review,
    }
    if args.command == "start":
        start(args.directory.resolve(), args.suite, args.profile)
    elif args.command == "run":
        run(args.directory.resolve(), approved_caps(args.requests, args.tokens))
    else:
        chosen[args.command](args.directory.resolve())
