"""Admission for one approved, bounded Groq session. Everyday use has `kosh.standing` instead."""

import hashlib
import json
import os
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from kosh.common import DomainError
from kosh.provider_config import (
    GROQ_CHALLENGER,
    GROQ_MODEL,
    GROQ_POLICY,
    load_groq_profile,
    offline,
    verify_groq_account,
)

CAPS = {"arena": (12, 24_000), "development": (12, 18_000), "qualification": (30, 48_000)}
# More effort means more reasoning tokens. They count towards max_output_tokens, so the reservation
# below covers them whichever is used.
EFFORTS = ({"effort": "low"}, {"effort": "medium"})
SESSION_CAPS = {"calls": 30, "reserved_tokens": 48_000}
IQ_INTERACTIVE_SECONDS = 30
HEADERS = (
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-reset-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-tokens",
    "retry-after",
)


def proof_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _timestamp(value: object) -> float:
    try:
        if isinstance(value, str) and (parsed := datetime.fromisoformat(value)).tzinfo:
            return parsed.timestamp()
    except (ValueError, OverflowError):
        pass
    raise DomainError("IQ authorization requires a timezone-aware timestamp.")


def fixture_digest(state: dict[str, Any]) -> str:
    data = {key: state[key] for key in ("portfolio", "active_goal", "plan", "profiles")}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def estimate_tokens(payload: bytes, *, model: str = GROQ_MODEL) -> int:
    try:
        body = json.loads(payload)
        primary = model == GROQ_MODEL
        fields = (
            {"input", "max_output_tokens", "text", "reasoning", "temperature"}
            if primary
            else {"messages", "max_completion_tokens", "response_format", "reasoning_effort"}
        )
        output = body.get("max_output_tokens" if primary else "max_completion_tokens")
        tools = body.get("tools", [])
        if (
            model not in (GROQ_MODEL, GROQ_CHALLENGER)
            or body.get("model") != model
            or body.keys() - fields - {"model", "tools", "tool_choice"}
            or type(output) is not int
            or output <= 0
            or (tools and ("text" in body or "response_format" in body))
            or ("tool_choice" in body and (not tools or body["tool_choice"] != "auto"))
            or ("reasoning" in body and body["reasoning"] not in EFFORTS)
            or not 0 <= body.get("temperature", 0) <= 1
            or ("reasoning_effort" in body and body["reasoning_effort"] != "none")
            or not isinstance(tools, list)
            or any(tool.get("type") != "function" for tool in tools)
        ):
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise DomainError("IQ refuses a nonstandard or unbounded completion request.") from None
    # The maximum output includes reasoning. Byte count bounds serialized input plus framing.
    return len(payload) + 256 + output


def token_count(value: object) -> int | None:
    # Untrusted usage must fit SQLite even when the provider exceeds its reservation.
    return value if type(value) is int and 0 <= value <= 2**62 - 1 else None


@dataclass(frozen=True)
class Receipt:
    """What one reply proves: its model, its token use and what the provider says is left."""

    status: int
    model: str
    captured: dict[str, Any]
    reported: object
    incoming: int | None
    outgoing: int | None
    cached: int | None
    reasoning: int | None
    response_id: str | None
    response_status: object

    @property
    def actual(self) -> int | None:
        if self.incoming is None or self.outgoing is None:
            return None
        return self.incoming + self.outgoing

    def stop(self, reserved: int, completion_cap: object) -> str | None:
        """Why nothing more may be sent after this reply, or None when everything checks out."""
        if self.status != 200:
            return f"http-{self.status}" if self.status else "transport-outcome-unknown"
        if self.reported != self.model:
            return "model-unverified"
        if (
            self.actual is None
            or not 0 < self.actual <= reserved
            or (
                type(completion_cap) is int
                and self.outgoing is not None
                and self.outgoing > completion_cap
            )
        ):
            return "usage-unverified"
        try:
            if any(int(self.captured[key]) < 0 for key in (HEADERS[1], HEADERS[4])):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            return "headroom-unverified"
        return None


def receipt(status: int, headers: Any, data: dict[str, Any] | None, *, model: str) -> Receipt:
    captured: dict[str, Any] = {}
    for key in HEADERS:
        value = headers.get(key) if headers else None
        if (
            isinstance(value, str)
            and len(value) <= 32
            and re.fullmatch(r"(?:[0-9]+(?:\.[0-9]+)?(?:ms|[smhd]))+|[0-9]+(?:\.[0-9]+)?", value)
        ):
            captured[key] = value
    if status == 429:
        captured["limit_scope"] = "unknown"
    captured.update(remaining_rpm=None, remaining_tpd=None, per_scope_remaining=None)
    body = data or {}
    raw_usage = body.get("usage")
    usage = raw_usage if isinstance(raw_usage, dict) else {}
    response_status = body.get("status")
    if model == GROQ_CHALLENGER:
        choices = body.get("choices")
        if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict):
            response_status = choices[0].get("finish_reason")
    input_details = usage.get("input_tokens_details", usage.get("prompt_tokens_details"))
    output_details = usage.get("output_tokens_details", usage.get("completion_tokens_details"))
    response_id = body.get("id")
    return Receipt(
        status=status,
        model=model,
        captured=captured,
        reported=body.get("model"),
        incoming=token_count(usage.get("input_tokens", usage.get("prompt_tokens"))),
        outgoing=token_count(usage.get("output_tokens", usage.get("completion_tokens"))),
        cached=token_count(
            input_details.get("cached_tokens") if isinstance(input_details, dict) else None
        ),
        reasoning=token_count(
            output_details.get("reasoning_tokens") if isinstance(output_details, dict) else None
        ),
        response_id=response_id
        if isinstance(response_id, str) and re.fullmatch(r"[\w-]{1,160}", response_id)
        else None,
        response_status=response_status,
    )


LASTING_LEDGER = ".standing/usage.sqlite3"


def lasting_use(profile: Path, since: float) -> list[sqlite3.Row]:
    """Requests sent with this key under the owner's lasting permission, outside any session."""
    place = profile / LASTING_LEDGER
    if not place.exists():
        return []
    try:
        with closing(sqlite3.connect(f"{place.as_uri()}?mode=ro", uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(
                "SELECT at, reserved, model, headers FROM requests WHERE at > ? ORDER BY id",
                (since,),
            ).fetchall()
    except sqlite3.Error:
        raise DomainError("Kosh can't read what it already sent with this key.") from None


class IQPacing(DomainError):
    def __init__(self, seconds: float) -> None:
        super().__init__("IQ rolling allowance needs pacing.")
        self.seconds = seconds


class IQModelWindow(DomainError):
    def __init__(self) -> None:
        super().__init__(
            "The selected model's verified model-specific project window cannot fit this turn."
        )


class IQQuota:
    def __init__(self, manifest: Path, *, model: str = GROQ_MODEL) -> None:
        if (
            manifest.name != "run.json"
            or manifest.is_symlink()
            or not manifest.is_file()
            or manifest.stat().st_nlink != 1
            or manifest.stat().st_uid != os.getuid()
            or manifest.stat().st_mode & 0o077
        ):
            raise DomainError("The IQ session requires a private authorization file.")
        snapshot = manifest.read_bytes()
        self.config: dict[str, Any] = json.loads(snapshot)
        self.model = model
        if any(
            not Path(book["path"]).resolve().is_relative_to(manifest.parent.resolve())
            for stage in self.config["fixtures"]
            for book in self.books(stage)
        ):
            raise DomainError("The IQ authorization must stay with its disposable fixtures.")
        self.deadline = _timestamp(self.config.get("expires_at"))
        self.ledger = manifest.with_suffix(".sqlite3").absolute()
        self.digest = hashlib.sha256(snapshot).hexdigest()
        self._prior: list[sqlite3.Row] = []
        self._proof()
        self.profile = Path(next(iter(self.config["proofs"]))).parent.resolve()
        self.account = self.profile / ".iq-quota" / "account.sqlite3"
        self._credential: tuple[str, str] | None = None
        self.binding = hashlib.sha256(f"{self.ledger.resolve()}:{self.digest}".encode()).hexdigest()
        previous = self.config.get("prior_probe")
        if not isinstance(previous, dict):
            raise DomainError("The prior IQ probe needs verified accounting.")
        at = _timestamp(previous.get("at"))
        if (
            at > time.time()
            or any(
                type(previous.get(key)) is not int or previous[key] <= 0
                for key in ("input", "output", "reserved")
            )
            or not 0 < previous["input"] + previous["output"] <= previous["reserved"] <= 48_000
        ):
            raise DomainError("The prior IQ probe needs verified accounting.")
        with self._db(start=True) as db:
            if db.execute("SELECT 1 FROM ledger.sqlite_schema").fetchone():
                return
            db.execute("CREATE TABLE ledger.run (digest TEXT NOT NULL)")
            db.execute(
                "CREATE TABLE ledger.requests ("
                "id INTEGER PRIMARY KEY, identity TEXT UNIQUE, stage TEXT, at REAL, "
                "reserved INT, outcome TEXT, actual INT, headers TEXT, stop TEXT, "
                "model TEXT, input_tokens INT, output_tokens INT, latency_ms INT)"
            )
            db.execute(
                "CREATE TABLE ledger.completions ("
                "reservation INT PRIMARY KEY, response_id TEXT, response_status TEXT, "
                "cached_input_tokens INT, reasoning_tokens INT)"
            )
            db.execute(
                "CREATE TABLE ledger.turns ("
                "id INTEGER PRIMARY KEY, identity TEXT UNIQUE, stage TEXT, "
                "planning INT, synthesis INT, planning_request INT, synthesis_request INT, "
                "released INTEGER NOT NULL DEFAULT 0)"
            )
            db.execute(
                "CREATE TABLE ledger.diagnostics ("
                "reservation INTEGER PRIMARY KEY, shape TEXT NOT NULL)"
            )
            db.execute("INSERT INTO run VALUES (?)", (self.digest,))
            db.execute(
                "INSERT INTO requests VALUES (1, 'prior-probe', 'arena', ?, ?, "
                "'complete', ?, '{}', NULL, ?, ?, ?, NULL)",
                (
                    at,
                    previous["reserved"],
                    previous["input"] + previous["output"],
                    GROQ_MODEL,
                    previous["input"],
                    previous["output"],
                ),
            )

    @staticmethod
    def _private_uri(path: Path) -> str:
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077
            or path.stat().st_nlink != 1
        ):
            raise DomainError("The IQ ledger must stay private.")
        return path.as_uri() + "?mode=rw"

    @staticmethod
    def _fingerprint(db: sqlite3.Connection) -> str:
        digest = hashlib.sha256()
        for table in ("run", "requests", "turns", "completions", "diagnostics"):
            rows = db.execute(f"SELECT * FROM ledger.{table} ORDER BY rowid")
            digest.update(json.dumps([tuple(row) for row in rows]).encode())
        return digest.hexdigest()

    @staticmethod
    def _account_digest(db: sqlite3.Connection, values: tuple[Any, ...]) -> str:
        charges = [tuple(row) for row in db.execute("SELECT * FROM charges ORDER BY rowid")]
        return hashlib.sha256(json.dumps((values, charges)).encode()).hexdigest()

    @contextmanager
    def _db(self, *, start: bool = False) -> Iterator[sqlite3.Connection]:
        # One profile writer and one rollback-journal transaction across both files.
        try:
            if self.ledger.is_symlink():
                raise DomainError("The IQ ledger must stay private.")
            # A missing profile database inside an existing directory is never a fresh grant.
            directory = self.account.parent
            first = start and not directory.exists() and not self.ledger.exists()
            if first:
                directory.mkdir(mode=0o700)
                self.account.touch(mode=0o600, exist_ok=False)
            if (
                directory.is_symlink()
                or directory.stat().st_uid != os.getuid()
                or directory.stat().st_mode & 0o077
            ):
                raise DomainError("The IQ account directory must stay private.")
            with (
                closing(
                    sqlite3.connect(self._private_uri(self.account), uri=True, timeout=3)
                ) as db,
                db,
            ):
                db.row_factory = sqlite3.Row
                if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                    raise DomainError("The IQ account requires a rollback journal.")
                db.execute("BEGIN IMMEDIATE")
                if first:
                    db.execute(
                        "CREATE TABLE binding (id INTEGER PRIMARY KEY, identity TEXT, run_id TEXT, "
                        "expires REAL, blocked INTEGER, fingerprint TEXT, checksum TEXT)"
                    )
                    db.execute(
                        "CREATE TABLE charges (identity TEXT, at REAL, reserved INT, model TEXT)"
                    )
                records = db.execute("SELECT * FROM binding").fetchall()
                if len(records) != (0 if first else 1):
                    raise DomainError("The IQ account binding is missing or ambiguous.")
                active = records[0] if records else None
                if (
                    active is not None
                    and self._account_digest(db, active[1:-1]) != active["checksum"]
                ):
                    raise DomainError("The IQ account record is inconsistent.")
                if active is None or active["identity"] != self.binding:
                    if not start or self.ledger.exists():
                        raise DomainError("The IQ account is bound to a different ledger.")
                    if active:
                        if (
                            active["blocked"] != 0
                            or active["expires"] > time.time()
                            or active["run_id"] == self.config["run_id"]
                        ):
                            raise DomainError(
                                "The IQ account already has an active or stopped run."
                            )
                        self._proof(since=active["expires"])
                    self.ledger.touch(mode=0o600, exist_ok=False)
                db.execute("ATTACH DATABASE ? AS ledger", (self._private_uri(self.ledger),))
                if db.execute("PRAGMA ledger.journal_mode").fetchone()[0] != "delete":
                    raise DomainError("The IQ ledger requires a rollback journal.")
                if (
                    active is not None
                    and active["identity"] == self.binding
                    and active["fingerprint"] != self._fingerprint(db)
                ):
                    raise DomainError("The IQ ledger no longer matches its account record.")
                if start:
                    self._prior = db.execute(
                        "SELECT * FROM charges WHERE identity != ? AND at > ?",
                        (self.binding, time.time() - 86400),
                    ).fetchall() + lasting_use(self.profile, time.time() - 86400)
                yield db
                if db.total_changes:
                    blocked = db.execute(
                        "SELECT 1 FROM requests WHERE outcome != 'complete' OR stop IS NOT NULL"
                    ).fetchone() or self._active_turn(db)
                    db.execute(
                        "DELETE FROM charges WHERE identity=? OR at <= ?",
                        (self.binding, time.time() - 86400),
                    )
                    db.execute(
                        "INSERT INTO charges SELECT ?,at,reserved,model FROM requests",
                        (self.binding,),
                    )
                    values = (
                        self.binding,
                        self.config["run_id"],
                        self.deadline,
                        int(bool(blocked)),
                        self._fingerprint(db),
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO binding VALUES (1,?,?,?,?,?,?)",
                        (*values, self._account_digest(db, values)),
                    )
        except (OSError, sqlite3.Error, IndexError, TypeError) as exc:
            raise DomainError("The IQ account or ledger cannot be verified.") from exc

    def _proof(self, *, since: float = 0) -> dict[str, int]:
        if offline():
            raise DomainError("Offline mode disables model requests.")
        c = self.config
        if (
            c.get("policy") not in {"kosh-iq-synthetic-v1", "kosh-mq-synthetic-v1"}
            or c.get("model") != GROQ_MODEL
            or self.model not in {GROQ_MODEL, GROQ_CHALLENGER}
            or (self.model != GROQ_MODEL and c.get("policy") != "kosh-mq-synthetic-v1")
            or c.get("no_other_workloads") is not True
            or c.get("inference_zdr") is not True
            or c.get("scope") != "synthetic-only"
            or not re.fullmatch(r"[a-z0-9-]{8,80}", c.get("run_id", ""))
            or self.deadline <= time.time()
        ):
            raise DomainError("The bounded development authorization is missing or expired.")
        observed = _timestamp(c.get("usage_observed_at"))
        if not since <= observed <= time.time() or self.deadline > observed + 5 * 3600:
            raise DomainError("The IQ workload observation is outside its authorized window.")
        if not isinstance(c.get("proofs"), dict) or len(c["proofs"]) != 2:
            raise DomainError("Both approved Groq proofs are required for IQ.")
        result = {"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000}
        try:
            backup = c.get("evaluation_backup")
            manifest = self.ledger.with_suffix(".json")
            if (
                manifest.is_symlink()
                or not manifest.is_file()
                or manifest.stat().st_nlink != 1
                or manifest.stat().st_uid != os.getuid()
                or manifest.stat().st_mode & 0o077
                or proof_digest(manifest) != self.digest
                or (
                    backup is not None
                    and (backup != GROQ_CHALLENGER or c["policy"] != "kosh-mq-synthetic-v1")
                )
            ):
                raise ValueError
            groups = [(GROQ_MODEL, c["proofs"])]
            if c["policy"] == "kosh-mq-synthetic-v1":
                groups.append((GROQ_CHALLENGER, c["challenger_proofs"]))
            selected_rpm = None
            for model, proofs in groups:
                if len(proofs) != 2 or len({Path(name).resolve() for name in proofs}) != 2:
                    raise ValueError
                project_rpm = set()
                for name, digest in proofs.items():
                    path = Path(name)
                    if (
                        path.is_symlink()
                        or not path.is_file()
                        or path.stat().st_nlink != 1
                        or path.stat().st_uid != os.getuid()
                        or path.stat().st_mode & 0o077
                    ):
                        raise ValueError
                    proof = verify_groq_account(path, model=model, digest=digest)
                    proof_time = datetime.fromisoformat(proof["verified_at_utc"]).timestamp()
                    if proof_time < since or self.deadline > proof_time + 86400:
                        raise ValueError
                    result = {
                        key: min(value, proof["limits"][key]) for key, value in result.items()
                    }
                    if backup or "verified_model_project_rpm" in proof:
                        rpm = proof.get("verified_model_project_rpm")
                        if type(rpm) is not int or not 0 < rpm <= proof["limits"]["rpm"]:
                            raise ValueError
                        project_rpm.add(rpm)
                if project_rpm:
                    (rpm,) = project_rpm
                    if model == self.model:
                        selected_rpm = rpm
            if selected_rpm is not None:
                result["model_rpm"] = selected_rpm
        except (AttributeError, OSError, TypeError, ValueError, KeyError):
            raise DomainError(
                "The IQ Groq proofs changed, failed verification or expired."
            ) from None
        if "headroom" in c:
            room = c["headroom"]
            keys = {"rpm", "rpd", "tpm", "tpd"}
            if (
                not isinstance(room, dict)
                or room.keys() != keys
                or any(type(room[k]) is not int or not 0 < room[k] <= result[k] for k in keys)
            ):
                raise DomainError("The verified account margins are invalid.")
            result.update(room)
        caps = c.get("session_caps", {})
        if (
            not isinstance(caps, dict)
            or caps.keys() - SESSION_CAPS.keys()
            or any(type(value) is not int or value <= 0 for value in caps.values())
        ):
            raise DomainError("The IQ session caps are invalid.")
        prior = [row for row in self._prior if time.time() - row["at"] < 86400]
        result["rpd"] = min(
            SESSION_CAPS["calls"], caps.get("calls", 30), result["rpd"] - len(prior)
        )
        result["tpd"] = min(
            SESSION_CAPS["reserved_tokens"],
            caps.get("reserved_tokens", 48_000),
            result["tpd"] - sum(row["reserved"] for row in prior),
        )
        return result

    def evaluation_backup(self) -> "IQQuota | None":
        if self.model == GROQ_MODEL and self.config.get("evaluation_backup") == GROQ_CHALLENGER:
            backup = IQQuota(self.ledger.with_suffix(".json"), model=GROQ_CHALLENGER)
            backup._credential = self._credential
            return backup
        return None

    def shared_documents(self, stage: str, directory: Path) -> frozenset[str]:
        """Digests of the made-up or public documents in this book that may be sent."""
        place = str(directory.resolve())
        return frozenset(
            digest
            for book in self.books(stage)
            if book["path"] == place
            for digest in book.get("documents", [])
        )

    def books(self, stage: str) -> list[dict[str, Any]]:
        """The fictional books this approval names, each by its place, identity and contents."""
        named = self.config["fixtures"].get(stage, [])
        return [named] if isinstance(named, dict) else named

    def authorize_book(self, stage: str, directory: Path, state: dict[str, Any]) -> None:
        opened = {
            "path": str(directory.resolve()),
            "book": state["setup"]["book_id"],
            "digest": fixture_digest(state),
        }
        named = [{key: book.get(key) for key in opened} for book in self.books(stage)]
        if not state.get("sample") or opened not in named:
            raise DomainError("IQ hosted reasoning is limited to the authorized synthetic fixture.")

    def authorize_profile(self, directory: Path) -> None:
        # The first proof is the credential profile used by the operator. The
        # second proof is verified separately but cannot select credentials.
        if directory.resolve() != self.profile or (directory / "free.env").is_symlink():
            raise DomainError("IQ requires the approved Groq credential profile.")

    def pin_profile(self, directory: Path) -> None:
        """Pin the server credential in memory only, across every subsequent dispatch."""
        self.authorize_profile(directory)
        self.check_scopes(self.config, directory)
        self._proof()
        digest = load_groq_profile(directory)
        self._credential = (
            digest,
            hashlib.sha256(("Bearer " + os.environ["GROQ_API_KEY"]).encode()).hexdigest(),
        )

    @staticmethod
    def check_scopes(config: dict[str, Any], profile: Path) -> None:
        """Require fresh margins and two named approvals for the same account."""
        try:
            if (
                profile.is_symlink()
                or not config.get("headroom")
                or config["session_caps"].keys() != SESSION_CAPS.keys()
                or next(iter(config["proofs"])) != str(profile.resolve() / "account.json")
            ):
                raise ValueError
            binding = ""
            groups = [config["proofs"]]
            if config["policy"] == "kosh-mq-synthetic-v1":
                groups.append(config["challenger_proofs"])
            for group in groups:
                for scope, (name, digest) in zip(
                    ("organization", "project"), group.items(), strict=True
                ):
                    path = Path(name)
                    IQQuota._private_uri(path)
                    snapshot = path.read_bytes()
                    if hashlib.sha256(snapshot).hexdigest() != digest:
                        raise ValueError
                    proof = json.loads(snapshot)
                    account = proof["account_binding"]
                    if (
                        proof["scope"] != scope
                        or not isinstance(account, str)
                        or not account.strip()
                        or (binding and binding != account)
                    ):
                        raise ValueError
                    binding = account
        except (AttributeError, StopIteration, KeyError, TypeError, ValueError) as exc:
            raise DomainError("Check the approved profile, account scopes and margins.") from exc

    def require_dispatch(self, reservation: int, identity: str, authorization: str) -> None:
        with self._db() as db:
            row = db.execute(
                "SELECT identity, model, outcome FROM requests WHERE id=?", (reservation,)
            ).fetchone()
            if not row or tuple(row) != (identity, self.model, "pending"):
                raise DomainError("The dispatch reservation is no longer active.")
            if self._credential is None or any(os.getenv(k) != v for k, v in GROQ_POLICY.items()):
                raise DomainError("An active, approved profile is required.")
            path = self.profile / "free.env"
            self._private_uri(path)
            token = hashlib.sha256(authorization.encode()).hexdigest()
            configured = "Bearer " + os.getenv("GROQ_API_KEY", "")
            if self._credential != (proof_digest(path), token) or configured != authorization:
                raise DomainError("The approved profile changed. No request was sent.")
            self._proof()

    @staticmethod
    def _allowance(
        stage: str, limits: dict[str, int], rows: list[sqlite3.Row], calls: int, tokens: int
    ) -> None:
        scoped = [row for row in rows if row["stage"] == stage]
        stage_calls, stage_tokens = CAPS[stage]
        if (
            len(rows) + calls > limits["rpd"]
            or sum(row["reserved"] for row in rows) + tokens > limits["tpd"]
            or len(scoped) + calls > stage_calls
            or sum(row["reserved"] for row in scoped) + tokens > stage_tokens
        ):
            raise DomainError("The IQ session allowance is exhausted.")

    def _headroom(
        self, rows: list[sqlite3.Row], calls: int, tokens: int, *, probe: bool = False
    ) -> None:
        if self.config["policy"] == "kosh-mq-synthetic-v1":
            receipts = [
                row
                for row in rows
                if row["model"] == self.model and row["identity"] != "prior-probe"
            ]
            if not receipts and probe:
                # A new model still shares the last observed account margin, if any.
                receipts = [row for row in rows if row["identity"] != "prior-probe"]
                if not receipts:
                    return
                probe = False
            if not receipts:
                raise DomainError("MQ requires observed RPD and TPM for the selected model.")
            latest = receipts[-1]
            later = [row for row in rows if row["id"] > latest["id"]]
        else:
            latest = rows[-1]
            later = []
        try:
            headers = json.loads(latest["headers"])
            rpd = int(headers["x-ratelimit-remaining-requests"]) - len(later)
            tpm = int(headers["x-ratelimit-remaining-tokens"]) - sum(
                row["reserved"] for row in later if time.time() - row["at"] < 60
            )
            if later:
                newer = json.loads(later[-1]["headers"])
                rpd = min(rpd, int(newer["x-ratelimit-remaining-requests"]))
                tpm = min(tpm, int(newer["x-ratelimit-remaining-tokens"]))
        except (KeyError, TypeError, ValueError):
            if not (probe and len(rows) == 1):
                raise DomainError(
                    "IQ requires observed RPD and TPM before analytical calls."
                ) from None
        else:
            if probe or rpd < calls + 1 or tpm < tokens + 256:
                raise DomainError("Groq observed headroom does not admit the IQ request budget.")

    @staticmethod
    def _rolling_at(
        entries: list[tuple[float, int]], now: float, reserved: int, limits: dict[str, int]
    ) -> float:
        recent = sorted((at, tokens) for at, tokens in entries if now - at < 60)
        while len(recent) >= min(2, limits["rpm"]) or (
            sum(tokens for _, tokens in recent) + reserved > min(4000, limits["tpm"])
        ):
            oldest, _ = recent.pop(0)
            now = max(now, oldest + 60.05)
        return now

    @staticmethod
    def _model_rpm_at(entries: list[float], now: float, rpm: int | None) -> float:
        if not rpm:
            return now
        recent = sorted(at for at in entries if now - at < 60)
        return max(now, recent[-rpm] + 60.05) if len(recent) >= rpm else now

    def _admission_deadline(self, now: float, interactive: bool) -> float:
        return min(self.deadline, now + IQ_INTERACTIVE_SECONDS) if interactive else self.deadline

    def _check_shared_window(self, dispatch_at: float, now: float, interactive: bool) -> None:
        if dispatch_at >= self.deadline:
            raise DomainError("The rolling IQ allowance cannot fit before authorization ends.")
        if dispatch_at >= self._admission_deadline(now, interactive):
            raise DomainError(
                "The shared Free-tier window cannot fit this turn in time. "
                "Local results are still available."
            )

    @staticmethod
    def _active_turn(db: sqlite3.Connection) -> sqlite3.Row | None:
        return cast(
            sqlite3.Row | None,
            db.execute(
                "SELECT * FROM turns WHERE released=0 AND synthesis_request IS NULL"
            ).fetchone(),
        )

    def _receipts(self, db: sqlite3.Connection) -> list[sqlite3.Row]:
        run = db.execute("SELECT digest FROM run").fetchall()
        rows = db.execute("SELECT * FROM requests ORDER BY id").fetchall()
        if len(run) != 1 or run[0]["digest"] != self.digest or not rows:
            raise DomainError("The IQ ledger does not match this authorization.")
        for row in rows:
            if row["outcome"] != "complete" or row["stop"]:
                raise DomainError("IQ is stopped or a completion is still in flight.")
            if (
                type(row["actual"]) is not int
                or type(row["reserved"]) is not int
                or not 0 < row["actual"] <= row["reserved"]
                or row["model"] not in (GROQ_MODEL, GROQ_CHALLENGER)
            ):
                raise DomainError("IQ requires verified usage for every prior request.")
        return rows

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
        caller, _, digest = identity.rpartition(":")
        if not caller or not digest:
            raise DomainError("The IQ analytical turn requires a bounded request identity.")
        with self._db() as db:
            limits = self._proof()
            if (
                stage not in CAPS
                or type(synthesis_tokens) is not int
                or not 0 < synthesis_tokens <= min(4000, limits["tpm"])
                or planning > min(4000, limits["tpm"])
            ):
                raise DomainError("The analytical turn exceeds the IQ per-minute bound.")
            if interactive and planning + synthesis_tokens > min(4000, limits["tpm"]):
                # Even a fresh rolling minute cannot fit both reservations inside the target.
                raise DomainError(
                    "This question needs two AI requests that cannot fit the shared Free-tier "
                    "window within 30 seconds. Try a narrower question or use the checked "
                    "local results."
                )
            rows = self._receipts(db)
            if db.execute("SELECT 1 FROM turns WHERE identity=?", (identity,)).fetchone():
                raise DomainError("The IQ analytical turn already has a reservation.")
            if self._active_turn(db):
                raise DomainError("Another analytical turn has a reservation.")
            self._allowance(stage, limits, rows, 2, planning + synthesis_tokens)
            entries = [(row["at"], row["reserved"]) for row in self._prior + rows]
            now = time.time()
            planned_at = self._rolling_at(entries, now, planning, limits)
            synthesis_at = self._rolling_at(
                [*entries, (planned_at, planning)], planned_at, synthesis_tokens, limits
            )
            self._check_shared_window(synthesis_at, now, interactive)
            # The provider counter is a minute observation. Reserve both attempts locally,
            # assess their actual temporal overlap, and recheck headers on each dispatch.
            self._headroom(
                rows,
                2,
                max(planning, synthesis_tokens)
                if synthesis_at - planned_at >= 60
                else planning + synthesis_tokens,
            )
            if rpm := limits.get("model_rpm"):
                model_entries = [
                    row["at"] for row in self._prior + rows if row["model"] == self.model
                ]
                model_planning_at = self._model_rpm_at(model_entries, planned_at, rpm)
                model_synthesis_at = self._model_rpm_at(
                    [*model_entries, model_planning_at], max(model_planning_at, synthesis_at), rpm
                )
                model_synthesis_at = self._rolling_at(
                    [*entries, (model_planning_at, planning)],
                    model_synthesis_at,
                    synthesis_tokens,
                    limits,
                )
                if model_synthesis_at >= self._admission_deadline(now, interactive):
                    raise IQModelWindow()
            row = db.execute(
                "INSERT INTO turns(identity,stage,planning,synthesis) "
                "VALUES (?,?,?,?) RETURNING id",
                (identity, stage, planning, synthesis_tokens),
            ).fetchone()
            return int(row[0])

    def wait_for(self, planning: int, synthesis: int) -> float:
        """Seconds until a whole turn of this size fits the rolling minute. Reserves nothing."""
        with self._db() as db:
            limits = self._proof()
            rows = self._receipts(db)
        entries = [(row["at"], row["reserved"]) for row in self._prior + rows]
        now = time.time()
        first = self._rolling_at(entries, now, planning, limits)
        return self._rolling_at([*entries, (first, planning)], first, synthesis, limits) - now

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
        if stage not in CAPS or (probe and (stage != "arena" or turn is not None)):
            raise DomainError("IQ refuses a nonstandard or unbounded completion request.")
        reserved = estimate_tokens(payload, model=self.model)
        with self._db() as db:
            limits = self._proof()
            if reserved > min(4000, limits["tpm"]) or (probe and reserved > 800):
                raise DomainError("The completion exceeds the IQ per-minute bound.")
            rows = self._receipts(db)
            if any(row["identity"] == identity for row in rows):
                raise DomainError("The IQ request already has a reservation.")
            held = self._active_turn(db)
            phase = None
            if turn is not None or held is not None:
                if held is None or turn != held["id"] or stage != held["stage"]:
                    raise DomainError("This completion has no matching active analytical turn.")
                phase = "planning" if held["planning_request"] is None else "synthesis"
                if phase == "planning":
                    matches = identity == held["identity"]
                else:
                    caller, _, digest = identity.rpartition(":")
                    matches = (
                        bool(digest)
                        and caller == held["identity"].rpartition(":")[0]
                        and next(row for row in rows if row["id"] == held["planning_request"])[
                            "model"
                        ]
                        == self.model
                    )
                if not matches:
                    raise DomainError("The completion identity does not match its held turn.")
                if reserved > held[phase]:
                    raise DomainError("The completion exceeds its reserved envelope.")
            self._allowance(stage, limits, rows, 1, reserved)
            now = time.time()
            dispatch_at = self._rolling_at(
                [(row["at"], row["reserved"]) for row in self._prior + rows], now, reserved, limits
            )
            self._check_shared_window(dispatch_at, now, interactive)
            if model_rpm := limits.get("model_rpm"):
                model_entries = [
                    row["at"] for row in self._prior + rows if row["model"] == self.model
                ]
                dispatch_at = self._model_rpm_at(model_entries, dispatch_at, model_rpm)
                if dispatch_at >= self._admission_deadline(now, interactive):
                    self._headroom(rows, 1, reserved, probe=probe)
                    raise IQModelWindow()
            if dispatch_at > now:
                raise IQPacing(dispatch_at - now)
            self._headroom(rows, 1, reserved, probe=probe)
            row = db.execute(
                "INSERT INTO requests(identity,stage,at,reserved,outcome,headers,model) "
                "VALUES (?,?,?,?,'pending','{}',?) RETURNING id",
                (identity, stage, now, reserved, self.model),
            ).fetchone()
            if phase == "planning":
                db.execute("UPDATE turns SET planning_request=? WHERE id=?", (row[0], turn))
            elif phase == "synthesis":
                db.execute("UPDATE turns SET synthesis_request=? WHERE id=?", (row[0], turn))
            return int(row[0])

    def remaining(self, stage: str) -> tuple[int, int]:
        with self._db() as db:
            limits = self._proof()
            rows = db.execute("SELECT * FROM requests").fetchall()
            held = self._active_turn(db)
        if any(row["stop"] or row["outcome"] != "complete" for row in rows):
            return 0, 0
        scoped_tokens = [row["reserved"] for row in rows if row["stage"] == stage]
        total_tokens = [row["reserved"] for row in rows]
        if held:
            envelopes = [
                held[phase]
                for phase in ("planning", "synthesis")
                if held[f"{phase}_request"] is None
            ]
            total_tokens.extend(envelopes)
            if held["stage"] == stage:
                scoped_tokens.extend(envelopes)
        count, tokens = CAPS[stage]
        return (
            max(0, min(count - len(scoped_tokens), limits["rpd"] - len(total_tokens))),
            max(
                0,
                min(
                    tokens - sum(scoped_tokens),
                    limits["tpd"] - sum(total_tokens),
                ),
            ),
        )

    def has_observed_headroom(self) -> bool:
        try:
            with self._db() as db:
                limits = self._proof()
                rows = self._receipts(db)
                if (
                    len(rows) >= limits["rpd"]
                    or sum(row["reserved"] for row in rows) >= limits["tpd"]
                    or self._active_turn(db)
                ):
                    return False
                self._headroom(rows, 1, 0)
        except DomainError:
            return False
        return True

    def stopped(self) -> str | None:
        try:
            with self._db() as db:
                row = db.execute(
                    "SELECT stop FROM requests WHERE stop IS NOT NULL ORDER BY id DESC LIMIT 1"
                ).fetchone()
                return str(row[0]) if row else None
        except DomainError:
            return "accounting-unverified"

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
        completion_cap = diagnostic.get("completion_cap") if diagnostic else None
        with self._db() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (reservation,)).fetchone()
            if row is None or row["outcome"] != "pending":
                raise DomainError("The IQ reservation is no longer pending.")
            stop = got.stop(row["reserved"], completion_cap)
            if status == 200 and (
                row["identity"] == "primary-probe-v1"
                and (got.response_status != "completed" or not got.incoming or not got.outgoing)
            ):
                stop = "probe-unverified"
            elif status == 200 and row["model"] != self.model:
                stop = "model-unverified"
            db.execute(
                "UPDATE requests SET outcome=?,actual=?,headers=?,stop=?,model=?,"
                "input_tokens=?,output_tokens=?,latency_ms=? WHERE id=?",
                (
                    "stopped" if stop else "complete",
                    got.actual,
                    json.dumps(got.captured),
                    stop,
                    self.model if got.reported == self.model else None,
                    got.incoming,
                    got.outgoing,
                    latency_ms,
                    reservation,
                ),
            )
            db.execute(
                "INSERT INTO completions VALUES (?,?,?,?,?)",
                (
                    reservation,
                    got.response_id,
                    got.response_status
                    if got.response_status
                    in (
                        "completed",
                        "incomplete",
                        "stop",
                        "tool_calls",
                        "length",
                        "content_filter",
                    )
                    else None,
                    got.cached,
                    got.reasoning,
                ),
            )
            if diagnostic:
                db.execute(
                    "INSERT INTO diagnostics VALUES (?,?)",
                    (reservation, json.dumps(diagnostic)),
                )
        if stop:
            raise DomainError(f"IQ completion stopped: {stop}.")
