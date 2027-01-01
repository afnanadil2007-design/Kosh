"""Everyday hosted AI under the owner's lasting permission, inside the Free plan's limits.

A formal session (`iq_quota`) is one approved hour on named books. This is ordinary use: the owner
turned hosted AI on in Settings, and it stays on until they withdraw it. Each request is written
down before it is sent, in one private ledger beside the key that every local book shares.

It keeps to the pace of an approved session: two requests and 4,000 reserved tokens a minute, and
30 requests and 48,000 tokens an hour. A day ends at the lowest of the owner's recorded limit, the
limit the provider reports, and half the plan's tokens. It never repeats a request by itself. An
error starts a pause. A refused key, or anything that no longer looks like the Free plan, stops it
until the owner turns it on again.
"""

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kosh import connections, permission
from kosh.common import DomainError
from kosh.iq_quota import (
    HEADERS,
    IQ_INTERACTIVE_SECONDS,
    LASTING_LEDGER,
    SESSION_CAPS,
    IQPacing,
    IQQuota,
    estimate_tokens,
    receipt,
)
from kosh.permission import Permission
from kosh.provider_config import FREE_LIMITS, GROQ_MODEL, GROQ_POLICY, groq_values, offline

STAGE = "standing"
MINUTE_TOKENS = 4000
HOUR = (SESSION_CAPS["calls"], SESSION_CAPS["reserved_tokens"])
DAY_TOKENS = FREE_LIMITS["tpd"] // 2  # the rest is for other applications that use the key
QUESTION = (2, MINUTE_TOKENS)  # what one question may need
REST = 120  # seconds without a request after an error
LIMIT_REST = 900  # the same after a rate limit that doesn't say how long
TURN = 45  # a question that has held its place this long has ended
LASTING = {"http-401", "http-403", "plan-changed", "usage-unverified", "model-unverified"}
TABLES = (
    "CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, identity TEXT UNIQUE, at REAL, "
    "reserved INT, outcome TEXT, actual INT, headers TEXT, stop TEXT, model TEXT, "
    "input_tokens INT, output_tokens INT, latency_ms INT, shape TEXT)",
    "CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, identity TEXT UNIQUE, at REAL, "
    "planning INT, synthesis INT, sent INT DEFAULT 0, released INT DEFAULT 0)",
)
type Entries = list[tuple[float, int]]


@dataclass(frozen=True)
class Standing:
    """Where things stand: ``reason`` is why nothing can be sent, and ``until`` when it can."""

    reason: str | None = None
    until: float = 0
    permitted: bool = False


class StandingQuota:
    model = GROQ_MODEL
    deadline = math.inf

    def __init__(self, profile: Path) -> None:
        self.profile = profile
        self.ledger = profile / LASTING_LEDGER
        self._loaded: str | None = None

    # Permission ---------------------------------------------------------------------------

    def _permitted(self) -> Permission | None:
        """The permission, read again every time, so any window or book can withdraw it."""
        given = None
        if not offline() and not connections.keeps_local():
            given = permission.read(self.profile, "groq")
        if given is None:
            self._forget()
        elif self._loaded != given.key_digest:
            self._forget()
            try:
                snapshot = (self.profile / "free.env").read_bytes()
                values = groq_values(snapshot)
            except (OSError, ValueError):
                return None
            if hashlib.sha256(snapshot).hexdigest() != given.key_digest:
                return None
            os.environ.update(values)
            self._loaded = given.key_digest
        return given

    def _forget(self) -> None:
        if self._loaded:
            os.environ.pop("GROQ_API_KEY", None)
            os.environ["KOSH_FREE_MODEL_ENABLED"] = "0"
            self._loaded = None

    def _require(self) -> Permission:
        if (given := self._permitted()) is None:
            raise DomainError("Hosted AI isn’t turned on. Nothing was sent.")
        return given

    def authorize_book(self, stage: str, directory: Path, state: dict[str, Any]) -> None:
        if not state.get("sample"):
            raise DomainError("Hosted AI works only in the fictional sample book.")

    def shared_documents(self, stage: str, directory: Path) -> frozenset[str]:
        return frozenset()

    # Records ------------------------------------------------------------------------------

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        try:
            folder = self.ledger.parent
            folder.mkdir(mode=0o700, exist_ok=True)
            permission.private(folder, directory=True)
            if not self.ledger.exists():
                self.ledger.touch(mode=0o600)
            permission.private(self.ledger)
            with closing(sqlite3.connect(self.ledger, timeout=3)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE")
                for table in TABLES:
                    db.execute(table)
                yield db
        except (OSError, sqlite3.Error):
            raise DomainError(
                "Kosh can’t check its AI usage record, so nothing was sent."
            ) from None

    def _formal(self) -> tuple[Entries, float]:
        """What approved sessions sent with this key, and until when one has it to itself."""
        place = self.profile / ".iq-quota/account.sqlite3"
        if not place.exists():
            return [], 0
        try:
            with closing(sqlite3.connect(f"{place.as_uri()}?mode=ro", uri=True, timeout=3)) as db:
                sent = db.execute(
                    "SELECT at, reserved FROM charges WHERE at > ?", (time.time() - 86400,)
                ).fetchall()
                [until] = db.execute("SELECT max(expires) FROM binding").fetchone()
                return [(at, reserved) for at, reserved in sent], until or 0
        except sqlite3.Error:
            raise DomainError("Kosh can’t check what this key was used for.") from None

    @staticmethod
    def _rows(db: sqlite3.Connection) -> list[sqlite3.Row]:
        return db.execute(
            "SELECT * FROM requests WHERE at > ? ORDER BY id", (time.time() - 86400,)
        ).fetchall()

    @staticmethod
    def _paused(db: sqlite3.Connection, given: Permission) -> tuple[str | None, float]:
        """The latest request decides. Its error stands for a while, or until permission is new."""
        row = db.execute("SELECT * FROM requests ORDER BY id DESC LIMIT 1").fetchone()
        if row is None or (row["outcome"] == "complete" and not row["stop"]):
            return None, 0
        if row["outcome"] == "pending" and row["at"] > time.time() - TURN:
            return None, 0  # still on its way
        stop = row["stop"] or "transport-outcome-unknown"
        if stop in LASTING:
            renewed = given.given_at.timestamp() > row["at"]
            return (None, 0) if renewed else (stop, math.inf)
        wait: float = REST
        if stop == "http-429":
            told = json.loads(row["headers"] or "{}").get("retry-after", "")
            wait = max(REST, float(told)) if re.fullmatch(r"[0-9.]{1,9}", told) else LIMIT_REST
        until = row["at"] + min(wait, 86400)
        return (stop, until) if until > time.time() else (None, 0)

    # Limits -------------------------------------------------------------------------------

    def _day(self, rows: list[sqlite3.Row]) -> tuple[int, int]:
        """The lowest daily limit known: the plan's, the owner's last reading, the provider's."""
        calls, tokens = FREE_LIMITS["rpd"], DAY_TOKENS
        try:
            told = json.loads((self.profile / "account.json").read_text())["limits"]
            calls, tokens = min(calls, int(told["rpd"])), min(tokens, int(told["tpd"]))
        except (OSError, ValueError, KeyError, TypeError):
            pass  # no earlier reading; the provider's own headers still apply
        for row in rows[-1:]:
            if limit := self._header(row, HEADERS[0]):
                calls = min(calls, limit)
        return calls, tokens

    @staticmethod
    def _header(row: sqlite3.Row, name: str) -> int | None:
        value = json.loads(row["headers"] or "{}").get(name, "")
        return int(value) if isinstance(value, str) and value.isdecimal() else None

    def _free_at(self, rows: list[sqlite3.Row], formal: Entries, calls: int, tokens: int) -> float:
        """When this much fits the hour, the day, and what the provider last said was left."""
        now = time.time()
        sent = sorted([*formal, *((row["at"], row["reserved"]) for row in rows)])
        day = self._day(rows)
        free = max(
            fits_at(sent, now, span, most, calls, tokens)
            for span, most in ((3600, HOUR), (86400, day))
        )
        known = next(
            (row for row in reversed(rows) if self._header(row, HEADERS[1]) is not None), None
        )
        if known is not None:
            # Other applications may share the key. The provider gives requests and tokens back
            # evenly, so what it last reported grows with time.
            since = [row for row in rows if row["id"] > known["id"]]
            for left, most, span, need in (
                (HEADERS[1], day[0], 86400, calls + len(since)),
                (HEADERS[4], FREE_LIMITS["tpm"], 60, tokens + sum(r["reserved"] for r in since)),
            ):
                had = self._header(known, left)
                if had is not None and need > had:
                    free = max(free, known["at"] + (need - had) * span / most)
        return free

    def look(self) -> Standing:
        """Whether a whole question could be sent now. Reading this sends nothing."""
        try:
            given = self._permitted()
            if given is None:
                return Standing("not-permitted")
            formal, held = self._formal()
            if held > time.time():
                return Standing("session", held, permitted=True)
            with self._db() as db:
                stop, until = self._paused(db, given)
                rows = self._rows(db)
            if stop:
                return Standing(stop, until, permitted=True)
            free = self._free_at(rows, formal, *QUESTION)
            if free > time.time() + 60:
                return Standing("limit", free, permitted=True)
            return Standing(permitted=True)
        except DomainError:
            return Standing("records", permitted=True)

    def remaining(self, stage: str) -> tuple[int, int]:
        """What is left of this hour and day, whichever is less."""
        formal, _ = self._formal()
        with self._db() as db:
            rows = self._rows(db)
        sent = [*formal, *((row["at"], row["reserved"]) for row in rows)]
        left = []
        for span, most in ((3600, HOUR), (86400, self._day(rows))):
            used = [tokens for at, tokens in sent if time.time() - at < span]
            left.append((most[0] - len(used), most[1] - sum(used)))
        return max(0, min(calls for calls, _ in left)), max(0, min(tokens for _, tokens in left))

    def wait_for(self, planning: int, synthesis: int) -> float:
        """Seconds until a whole question of this size fits. Reserves nothing."""
        formal, _ = self._formal()
        with self._db() as db:
            rows = self._rows(db)
            busy = self._busy(db)
        now = time.time()
        entries = [*formal, *((row["at"], row["reserved"]) for row in rows)]
        first = IQQuota._rolling_at(entries, now, planning, FREE_LIMITS)
        second = IQQuota._rolling_at([*entries, (first, planning)], first, synthesis, FREE_LIMITS)
        free = self._free_at(rows, formal, 2, planning + synthesis)
        return max(second, free, busy["at"] + TURN if busy else 0) - now

    # Sending ------------------------------------------------------------------------------

    @staticmethod
    def _busy(db: sqlite3.Connection) -> sqlite3.Row | None:
        row: sqlite3.Row | None = db.execute(
            "SELECT * FROM turns WHERE released=0 AND at > ? ORDER BY id DESC LIMIT 1",
            (time.time() - TURN,),
        ).fetchone()
        return row

    def _admit(self, db: sqlite3.Connection, calls: int, tokens: int) -> tuple[Entries, float]:
        """Every reason not to send, then what was sent and when this much more fits."""
        given = self._require()
        formal, held = self._formal()
        if held > time.time():
            raise DomainError("An approved session is using this key. Nothing was sent.")
        if self._paused(db, given)[0]:
            raise DomainError("Hosted AI is paused after an error. Nothing was sent.")
        rows = self._rows(db)
        free = self._free_at(rows, formal, calls, tokens)
        if free > time.time() + IQ_INTERACTIVE_SECONDS:
            raise DomainError("The AI allowance is used up for now. Nothing was sent.")
        return [*formal, *((row["at"], row["reserved"]) for row in rows)], free

    def hold_turn(
        self,
        stage: str,
        identity: str,
        planning_payload: bytes,
        *,
        synthesis_tokens: int,
        interactive: bool = False,
    ) -> int:
        planning = estimate_tokens(planning_payload, model=self.model)
        if planning + synthesis_tokens > MINUTE_TOKENS:
            raise DomainError("That question is too long for the AI allowance. Try a shorter one.")
        with self._db() as db:
            if self._busy(db):
                raise DomainError("Another question is using the AI. Try again in a moment.")
            self._admit(db, 2, planning + synthesis_tokens)
            row = db.execute(
                "INSERT INTO turns(identity,at,planning,synthesis) VALUES (?,?,?,?) RETURNING id",
                (identity, time.time(), planning, synthesis_tokens),
            ).fetchone()
            return int(row[0])

    def release_turn(self, turn: int) -> None:
        with self._db() as db:
            db.execute("UPDATE turns SET released=1 WHERE id=?", (turn,))

    def reserve(
        self,
        stage: str,
        identity: str,
        payload: bytes,
        *,
        probe: bool = False,
        turn: int | None = None,
        interactive: bool = False,
    ) -> int:
        reserved = estimate_tokens(payload, model=self.model)
        if probe or reserved > MINUTE_TOKENS:
            raise DomainError("This request is outside what the owner allowed.")
        with self._db() as db:
            held = self._busy(db)
            if (held["id"] if held else None) != turn:
                raise DomainError("Another question is using the AI. Try again in a moment.")
            if held and (
                held["sent"] > 1 or reserved > held[("planning", "synthesis")[held["sent"]]]
            ):
                raise DomainError("The request is larger than its reservation.")
            entries, free = self._admit(db, 1, reserved)
            now = time.time()
            at = max(free, IQQuota._rolling_at(entries, now, reserved, FREE_LIMITS))
            if at > now + IQ_INTERACTIVE_SECONDS:
                raise DomainError("The Free plan’s minute has no room for this yet.")
            if at > now:
                raise IQPacing(at - now)
            row = db.execute(
                "INSERT INTO requests(identity,at,reserved,outcome,headers,model) "
                "VALUES (?,?,?,'pending','{}',?) RETURNING id",
                (identity, now, reserved, self.model),
            ).fetchone()
            if held:
                db.execute("UPDATE turns SET sent=sent+1 WHERE id=?", (turn,))
            return int(row[0])

    def require_dispatch(self, reservation: int, identity: str, authorization: str) -> None:
        """The last check before the network, after any wait."""
        given = self._require()
        if self._formal()[1] > time.time():
            raise DomainError("An approved session is using this key. Nothing was sent.")
        with self._db() as db:
            row = db.execute(
                "SELECT identity, outcome FROM requests WHERE id=?", (reservation,)
            ).fetchone()
        if (
            not row
            or tuple(row) != (identity, "pending")
            or self._loaded != given.key_digest
            or any(os.getenv(key) != value for key, value in GROQ_POLICY.items())
            or authorization != "Bearer " + os.environ["GROQ_API_KEY"]
        ):
            raise DomainError("The permission or the key changed. Nothing was sent.")

    def settle(
        self,
        reservation: int,
        *,
        status: int = 0,
        headers: Any = None,
        data: dict[str, Any] | None = None,
        latency_ms: int | None = None,
        diagnostic: dict[str, Any] | None = None,
    ) -> None:
        got = receipt(status, headers, data, model=self.model)
        with self._db() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (reservation,)).fetchone()
            if row is None or row["outcome"] != "pending":
                raise DomainError("The request is no longer pending.")
            stop = got.stop(row["reserved"], (diagnostic or {}).get("completion_cap"))
            for name, most in ((HEADERS[0], FREE_LIMITS["rpd"]), (HEADERS[3], FREE_LIMITS["tpm"])):
                limit = got.captured.get(name, "")
                if limit.isdecimal() and int(limit) > most:
                    stop = "plan-changed"  # more than the Free plan gives, so it may cost money
            db.execute(
                "UPDATE requests SET outcome=?,actual=?,headers=?,stop=?,input_tokens=?,"
                "output_tokens=?,latency_ms=?,shape=? WHERE id=?",
                (
                    "stopped" if stop else "complete",
                    got.actual,
                    json.dumps(got.captured),
                    stop,
                    got.incoming,
                    got.outgoing,
                    latency_ms,
                    json.dumps(diagnostic) if diagnostic else None,
                    reservation,
                ),
            )
        if stop:
            raise DomainError(f"Hosted AI stopped: {stop}.")


type Quota = IQQuota | StandingQuota


def fits_at(
    sent: Entries, now: float, span: float, most: tuple[int, int], calls: int, tokens: int
) -> float:
    """The first moment when this much more stays within ``most`` over any ``span`` seconds."""
    if calls > most[0] or tokens > most[1]:
        return math.inf
    recent = [entry for entry in sent if now - entry[0] < span]
    while len(recent) + calls > most[0] or sum(size for _, size in recent) + tokens > most[1]:
        now = max(now, recent.pop(0)[0] + span + 0.05)
    return now


def at_start() -> tuple[StandingQuota, str] | None:
    """The everyday quota for the key the owner stored, whether or not it is permitted yet."""
    profile = connections.load().ai_profile
    if not profile or offline() or os.getenv("KOSH_OLLAMA_ENABLED") == "1":
        return None
    return StandingQuota(Path(profile)), STAGE
