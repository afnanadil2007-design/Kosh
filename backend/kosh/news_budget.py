"""One private Marketaux Free profile and atomic ledger for every local book and CLI."""

import os
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import time as time
from typing import Any, Literal

from pydantic import AwareDatetime, ConfigDict, Field

from kosh import permission
from kosh.api_types import Contract
from kosh.common import DomainError
from kosh.permission import PRIVATE, private

ISSUER = "ISIN:INE009A01021"
LISTINGS = {"INFY.NS": "NSE", "INFY.BO": "BSE"}
DISABLED = "Live issuer news is disabled."
PROOF = "Verify Marketaux Free access, remaining requests, reset, permission and cache rights."
# Under a lasting permission Kosh keeps its own day, from midnight UTC. Marketaux's day may start at
# another time, so half the usual 25 a day can never add up to more than 25 in one of theirs.
DAILY = 12


def utc(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


class Account(Contract):
    model_config = ConfigDict(strict=True)

    issuer: Literal["ISIN:INE009A01021"]
    plan: Literal["free-no-billing"]
    endpoints: tuple[Literal["entity/search"], Literal["news/all"]]
    rights: Literal["private-attributed-display-and-cache"]
    exclusive_use: bool
    verified_at: AwareDatetime
    reset_at: AwareDatetime
    expires_at: AwareDatetime
    daily_limit: int = Field(ge=1, le=25)
    remaining: int = Field(ge=0, le=25)
    authorized_refreshes: int = Field(ge=1, le=25)
    retention_seconds: int = Field(gt=0, le=86400)
    allow_schedule: bool = False


class MarketauxStatus(Contract):
    reason: str
    can_refresh: bool = False
    schedule_allowed: bool = False
    remaining: int | None = None
    daily_limit: int | None = None
    reset_at: str | None = None
    next_eligible_at: str | None = None
    cache_expires_at: str | None = None


class Snapshot(Contract):
    fetched_at: str
    expires: float
    articles: list[dict[str, Any]]
    rejected: int

    def fresh(self) -> bool:
        return 0 <= time() - datetime.fromisoformat(self.fetched_at).timestamp() < 900


class Ledger(Contract):
    reset: float
    remaining: int
    starts: int = 0
    last_start: float = 0
    busy_until: float = 0
    retry: float = 0
    denied: bool = False
    listings: dict[str, str] = {}
    mapping_expires: float = 0
    snapshots: list[Snapshot] = []


def lasting(given: permission.Permission) -> Account:
    """Today's limits under the owner's permission. The dates are Kosh's day, not a new check."""
    today = datetime.fromtimestamp(time(), UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return Account(
        issuer="ISIN:INE009A01021",
        plan="free-no-billing",
        endpoints=("entity/search", "news/all"),
        rights="private-attributed-display-and-cache",
        exclusive_use="only_kosh_uses_it" in given.agreed,
        verified_at=today,
        reset_at=today + timedelta(days=1),
        expires_at=today + timedelta(days=1),
        daily_limit=DAILY,
        remaining=DAILY,
        authorized_refreshes=DAILY,
        retention_seconds=7200,
    )


def account(root: Path) -> Account:
    try:
        if not root.is_absolute() or root.resolve() != root:
            raise DomainError(PRIVATE)
        private(root, directory=True)
        if given := permission.read(root, "marketaux"):
            return lasting(given)
        path = root / "account.json"
        private(path)
        with path.open("rb") as source:
            raw = source.read(8193)
            if len(raw) > 8192:
                raise DomainError(PROOF)
            proof = Account.model_validate_json(raw)
        verified, reset = proof.verified_at.timestamp(), proof.reset_at.timestamp()
        if (
            not proof.exclusive_use
            or proof.remaining > proof.daily_limit
            or verified > time()
            or not verified < proof.expires_at.timestamp() <= reset <= verified + 86400
        ):
            raise DomainError(PROOF)
        return proof
    except (OSError, ValueError, OverflowError):
        raise DomainError(PROOF) from None


@contextmanager
def ledger(root: Path, proof: Account) -> Iterator[Ledger]:
    """Commit reservation before the network. A crash keeps the full charge."""
    path = root / "ledger.sqlite3"
    try:
        if not path.exists() and not path.is_symlink():
            path.touch(mode=0o600)
        private(path)
        with closing(sqlite3.connect(path, timeout=1)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, state TEXT)")
            row = db.execute("SELECT state FROM account WHERE id=1").fetchone()
            reset = proof.reset_at.timestamp()
            state = Ledger.model_validate_json(row[0]) if row else None
            given = permission.read(root, "marketaux")
            if state is None:
                state = Ledger(reset=reset, remaining=proof.remaining)
            elif proof.verified_at.timestamp() >= state.reset:
                # A refused key stays refused the next day, until the owner turns news on again.
                refused = state.denied and given is not None
                last = state.last_start if refused else 0
                state = Ledger(
                    reset=reset,
                    remaining=proof.remaining,
                    retry=state.retry,
                    denied=refused,
                    last_start=last,
                )
            if given:
                state.reset = reset  # an earlier dated check may have ended at another hour
                if given.given_at.timestamp() > state.last_start:
                    state.denied = False
            if state.reset != reset or time() < state.last_start:
                raise DomainError(PROOF)
            state.remaining = min(state.remaining, proof.remaining)
            deadline = proof.expires_at.timestamp()
            if min(state.mapping_expires, deadline) <= time():
                state.listings = {}
            for snapshot in state.snapshots:
                fetched = datetime.fromisoformat(snapshot.fetched_at).timestamp()
                snapshot.expires = min(
                    snapshot.expires, deadline, fetched + proof.retention_seconds
                )
            state.snapshots = [s for s in state.snapshots if s.expires > time()]
            yield state
            payload = state.model_dump_json()
            if not row or row[0] != payload:
                db.execute("INSERT OR REPLACE INTO account VALUES (1,?)", (payload,))
    except (OSError, ValueError, sqlite3.Error):
        raise DomainError("Marketaux account ledger unavailable. No retry made.") from None


def news_enabled() -> bool:
    from kosh import connections  # it reads this module for the news status

    # The saved switch counts at once in every running copy, not only where it was pressed.
    return (
        os.getenv("KOSH_NEWS_ENABLED") == "1"
        and os.getenv("KOSH_OFFLINE") != "1"
        and connections.load().news
    )


class NewsBudget:
    def __init__(self) -> None:
        self.root = Path(os.getenv("KOSH_MARKETAUX_PROFILE", ""))
        self.proof = account(self.root)
        self.calls = 0
        self.reported: int | None = None
        self.active = False

    def status(self, state: Ledger) -> MarketauxStatus:
        proof = self.proof
        wait = max(state.retry, state.busy_until)
        status = MarketauxStatus(
            reason="Marketaux checks only the reviewed Indian listings for Infosys.",
            remaining=state.remaining,
            daily_limit=proof.daily_limit,
            reset_at=utc(state.reset),
            next_eligible_at=utc(wait) if wait > time() else None,
        )
        try:
            if time() >= proof.expires_at.timestamp():
                raise DomainError(PROOF)
            if not news_enabled():
                raise DomainError(DISABLED)
            private(self.root / "token")
            if state.denied:
                raise DomainError("Marketaux access denied. Verify the private account.")
            if wait > time():
                raise DomainError("Marketaux refresh is busy or temporarily rate limited.")
            cost = 1 if state.listings else 2
            if state.remaining < cost:
                status.next_eligible_at = status.reset_at
                raise DomainError("Too few verified Marketaux requests for a complete refresh.")
            if state.starts >= proof.authorized_refreshes:
                raise DomainError("The approved Marketaux refresh allowance is used.")
            status.can_refresh = True
            status.schedule_allowed = (
                proof.allow_schedule
                and time() - state.last_start >= 21600
                and state.remaining >= cost + 2
                and state.starts + 2 <= proof.authorized_refreshes
            )
        except OSError:
            status.reason = "Check the private Marketaux token."
        except DomainError as exc:
            status.reason = str(exc)
        return status

    @contextmanager
    def reserve(self, scheduled: bool, current: Callable[[], bool]) -> Iterator[Ledger]:
        with ledger(self.root, self.proof) as state:
            if state.snapshots and state.snapshots[-1].fresh():
                yield state
                return
            status = self.status(state)
            if not status.can_refresh:
                raise DomainError(status.reason)
            cost = 1 if state.listings else 2
            if scheduled and not status.schedule_allowed:
                raise DomainError("Six-hour checks are paused to protect manual refreshes.")
            state.busy_until = time() + 25
            state.last_start = time()
            state.starts += 1
            state.remaining -= cost
        self.current, self.state, self.cost = current, state, cost
        self.active = True
        try:
            yield state
        finally:
            self.active = False
            with ledger(self.root, self.proof) as saved:
                if saved.busy_until != state.busy_until:
                    raise DomainError("The Marketaux reservation expired.")
                saved.busy_until = 0
                saved.remaining += cost - self.calls
                if self.reported is not None:
                    saved.remaining = min(saved.remaining, self.reported)
                saved.retry, saved.denied = state.retry, state.denied
                saved.listings, saved.mapping_expires = state.listings, state.mapping_expires
                saved.snapshots = state.snapshots

    def check_authorization(self) -> None:
        if (
            not self.active
            or not news_enabled()
            or not self.current()
            or time() >= min(self.state.busy_until, self.proof.expires_at.timestamp())
            or Path(os.getenv("KOSH_MARKETAUX_PROFILE", "")) != self.root
            or account(self.root) != self.proof
        ):
            raise DomainError("Marketaux authorization changed. Refresh stopped.")

    def dispatch(self, endpoint: str) -> dict[str, str]:
        self.check_authorization()
        if self.calls >= self.cost or self.reported == 0 or self.state.retry > time():
            raise DomainError("Marketaux allowance changed. Refresh stopped.")
        if endpoint == "entity/search" and self.cost == 2 and not self.calls:
            params = {"symbols": ",".join(LISTINGS), "countries": "in"}
        elif endpoint == "news/all" and self.calls == self.cost - 1 and self.state.listings:
            symbols = sorted(self.state.listings)
            if any(LISTINGS.get(s) != self.state.listings[s] for s in symbols):
                raise DomainError("Unverified Marketaux listing.")
            params = {
                "symbols": ",".join(symbols),
                "countries": "in",
                "filter_entities": "true",
                "limit": "3",
            }
        else:
            raise DomainError("Invalid Marketaux request.")
        try:
            path = self.root / "token"
            private(path)
            with path.open("rb") as source:
                raw = source.read(259)
                if len(raw) > 258:
                    raise ValueError
                token = raw.decode("ascii").strip()
            if not re.fullmatch(r"[a-zA-Z0-9._~-]{8,256}", token):
                raise ValueError
        except (OSError, ValueError):
            raise DomainError("Check the private Marketaux token.") from None
        self.calls += 1
        if self.reported is not None:
            self.reported -= 1
        return {**params, "api_token": token}

    def reconcile(self, status: int, headers: Mapping[str, str]) -> None:
        for key in ("x-ratelimit-remaining", "x-ratelimit-remaining-requests"):
            value = headers.get(key, "")
            if re.fullmatch("[0-9]{1,9}", value):
                self.reported = min(25 if self.reported is None else self.reported, int(value))
        if status == 402:
            self.reported = 0
        if status in {401, 403}:
            self.state.denied = True
        if status >= 500:
            self.state.retry = max(self.state.retry, time() + 120)
        if status == 429 or "retry-after" in headers:
            retry = headers.get("retry-after", "")
            try:
                until = (
                    time() + int(retry)
                    if re.fullmatch("[0-9]{1,9}", retry)
                    else parsedate_to_datetime(retry).timestamp()
                )
            except (ValueError, TypeError, OverflowError, OSError):
                until = self.state.reset
            self.state.retry = max(until, time() + 1)
