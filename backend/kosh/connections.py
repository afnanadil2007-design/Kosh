"""Which connections this computer has, what the owner chose, and what each can do right now.

One small private file holds the paths of the credential folders and the owner's choices. It sits
outside every book, so resetting a book, restarting or changing port never loses a connection. The
file never holds a key, and nothing here sends a request. The owner's lasting permission for a
provider is a separate private file beside its key (`permission.py`).
"""

import math
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter
from pydantic import ConfigDict, Field, ValidationError

from kosh import news_budget as news
from kosh import permission
from kosh.api_types import Contract
from kosh.common import DomainError
from kosh.iq_quota import LASTING_LEDGER
from kosh.permission import private, write_private
from kosh.provider_config import groq_values, offline

if TYPE_CHECKING:
    from kosh.standing import Standing

ROOT = Path(__file__).resolve().parents[2]
Mode = Literal["auto", "local"]
State = Literal[
    "on",
    "ready",
    "off",
    "local_only",
    "offline",
    "not_configured",
    "missing_key",
    "needs_approval",
    "ended",
    "invalid_key",
    "limited",
    "unreachable",
    "model_unavailable",
    "blocked",
]


class Saved(Contract):
    """The whole file. A missing file means nothing was ever set up or chosen."""

    model_config = ConfigDict(strict=True)

    version: Literal[1] = 1
    ai_profile: str | None = None
    news_profile: str | None = None
    mode: Mode | None = None
    news: bool = True


class Connection(Contract):
    state: State
    label: str
    detail: str
    next_step: str | None = None
    # The last request this computer sent, whether or not it succeeded.
    last_used_at: str | None = None
    # The owner's lasting permission: given, needed before anything can be sent, or not in question.
    permission: Literal["given", "needed"] | None = None


class Connections(Contract):
    ai: Connection
    news: Connection
    mode: Mode | None


class Choice(Contract):
    mode: Mode | None = None
    news: bool | None = None


class AIPermission(Contract):
    """What the owner confirms once about their Groq account. Kosh can't check these itself."""

    free_plan: bool = Field(strict=True)
    zero_retention: bool = Field(strict=True)
    fictional_only: bool = Field(strict=True)


class NewsPermission(Contract):
    free_plan: bool = Field(strict=True)
    only_kosh_uses_it: bool = Field(strict=True)
    terms_allow_private_display: bool = Field(strict=True)


class Withdrawal(Contract):
    which: Literal["ai", "news"]


# The file --------------------------------------------------------------------


def place() -> Path:
    return Path(os.getenv("KOSH_CONNECTIONS") or ROOT / ".local/connections.json")


def load() -> Saved:
    path = place()
    try:
        private(path)
        return Saved.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Saved()
    except (OSError, ValidationError, DomainError):
        # An unreadable choice must never turn into permission to send something.
        return Saved(mode="local", news=False)


def save(saved: Saved) -> None:
    write_private(place(), saved.model_dump_json(indent=1) + "\n")


def start() -> None:
    """Tell the news adapter where its folder is. A variable set by the operator wins."""
    saved = load()
    if saved.news_profile:
        os.environ.setdefault("KOSH_MARKETAUX_PROFILE", saved.news_profile)
        os.environ.setdefault("KOSH_NEWS_ENABLED", "1" if saved.news else "0")


def keeps_local() -> bool:
    return load().mode == "local"


# AI --------------------------------------------------------------------------


def key_present(profile: Path) -> bool:
    """Whether the private file holds a key. The value is never returned or logged."""
    path = profile / "free.env"
    try:
        private(path)
        return any(
            re.fullmatch(r"\s*GROQ_API_KEY\s*=\s*['\"]?[^\s'\"]+['\"]?\s*", line)
            for line in path.read_text().splitlines()
        )
    except (OSError, UnicodeError, DomainError):
        return False


def last_request(profile: Path) -> str | None:
    latest = 0.0
    for name, table in ((".iq-quota/account.sqlite3", "charges"), (LASTING_LEDGER, "requests")):
        ledger = profile / name
        if not ledger.is_file():
            continue
        with (
            suppress(sqlite3.Error),
            closing(sqlite3.connect(f"{ledger.as_uri()}?mode=ro", uri=True)) as db,
        ):
            [at] = db.execute(f"SELECT max(at) FROM {table}").fetchone()
            latest = max(latest, at or 0)
    return news.utc(latest) if latest else None


def clock(at: float) -> str:
    """This computer's time, with the day when it isn't today."""
    then = datetime.fromtimestamp(at)
    return f"{then:%H:%M}" if then.date() == datetime.now().date() else f"{then:%-d %B, %H:%M}"


OFFLINE = "This copy of Kosh was started offline, so nothing is sent."
NO_KEY = (
    "The private profile has no readable key.",
    "Check that free.env is in the profile folder and only you can read it.",
)
CONNECT = "Start a session from a terminal. The README has the command."
REPLACE = "Put a working key in free.env in the profile folder, then start a new session."


def ai(
    status: str,
    *,
    session: bool = False,
    scoped: bool = False,
    ends: float = 0,
    on_device: bool = False,
    standing: "Standing | None" = None,
) -> Connection:
    """The one description of the AI connection. The chat, Settings and the API all use it.

    ``session`` is an approved, bounded session, and ``standing`` is everyday use under the owner's
    lasting permission. A stored key alone never reads as connected.
    """
    saved = load()
    profile = Path(saved.ai_profile) if saved.ai_profile else None
    used = last_request(profile) if profile else None

    # An unreadable choice counts as Local only, and then the permission isn't in question.
    held: Literal["given", "needed"] | None = None
    if standing and profile and not offline():
        held = "given" if permission.read(profile, "groq") else "needed"

    def says(state: State, label: str, detail: str, step: str | None = None) -> Connection:
        return Connection(
            state=state,
            label=label,
            detail=detail,
            next_step=step,
            last_used_at=used,
            permission=held if state != "missing_key" else None,
        )

    if saved.mode == "local":
        return says(
            "local_only", "Local only", "You chose to keep every question on this computer."
        )
    if offline():
        return says("offline", "Offline", OFFLINE)
    if session and ends and ends <= time.time():
        return says(
            "ended",
            "Session ended",
            "The hour you approved is over. Your key is still stored, and answers here still work.",
            CONNECT,
        )
    if standing and profile and not on_device:
        if not key_present(profile):
            return says("missing_key", "No key", *NO_KEY)
        if not standing.permitted:
            return says(
                "needs_approval",
                "Not turned on",
                "Your key is stored and ready. Nothing is sent until you turn hosted AI on. It "
                "then stays on, also after a restart or a reset, until you withdraw it.",
            )
        if standing.reason:
            state, label, detail = stopped(standing)
            if state in {"invalid_key", "model_unavailable"} or standing.until == math.inf:
                held = "needed"
            return says(state, label, detail)
        if status == "quota_exhausted":
            return says(
                "limited",
                "Limit reached",
                "This book has used its 20 AI requests for today. Answers here still work.",
            )
        if not scoped:
            return says(
                "blocked",
                "Sample book only",
                "Hosted AI is on, but only for the fictional sample book. What you enter in a book "
                "of your own stays on this computer.",
            )
        return says(
            "on",
            "AI on",
            "Open questions may use the hosted model. It stays on until you withdraw it.",
        )
    if status == "ready":
        if on_device:
            return says("on", "AI on", "Open questions may use the model on this computer.")
        if session and not scoped:
            return says(
                "blocked",
                "Not for this book",
                "The approval covers one fictional book as it was then. This is another book, or "
                "it changed since.",
                CONNECT,
            )
        return says("on", "AI on", "Open questions may use the hosted model you approved.")
    known: dict[str, tuple[State, str, str]] = {
        "invalid_key": ("invalid_key", "Key rejected", "The provider refused the stored key."),
        "model_not_allowed": (
            "model_unavailable",
            "Model unavailable",
            "This account can’t use the chosen model.",
        ),
        "quota_exhausted": (
            "limited",
            "Limit reached",
            "The allowance for this session or day is used up. Kosh won’t retry by itself.",
        ),
        "provider_timeout": (
            "unreachable",
            "No reply",
            "The provider didn’t answer in time. Kosh won’t retry by itself.",
        ),
        "provider_error": (
            "unreachable",
            "Stopped",
            "The provider returned an error, so this session stopped. Kosh won’t retry by itself.",
        ),
    }
    if status == "invalid_key":
        return says(*known[status], REPLACE)
    if status in known:
        return says(*known[status], CONNECT if session else None)
    if session:
        return says(
            "blocked", "Approval changed", "The approval no longer matches this session.", CONNECT
        )
    if profile is None and status in {"not_configured", "provider_off"}:
        return says(
            "not_configured",
            "Not set up",
            "No hosted model is set up on this computer.",
            "The README explains the private profile. A key is never typed into this page.",
        )
    if status == "missing_key" or (profile and not key_present(profile)):
        return says("missing_key", "No key", *NO_KEY)
    return says(
        "needs_approval",
        "Not turned on",
        "Your key is stored and ready, but this copy of Kosh was started without it.",
        "Start Kosh again.",
    )


def stopped(standing: "Standing") -> tuple[State, str, str]:
    """Why everyday hosted AI can't send right now, and when it can."""
    if standing.until == math.inf:
        again = "Kosh won’t use it again until you turn it on again."
    else:
        again = f"You can ask it again after {clock(standing.until)}." if standing.until else ""
    known: dict[str, tuple[State, str, str]] = {
        "http-401": (
            "invalid_key",
            "Key rejected",
            f"Groq refused the stored key. Put a working one in free.env. {again}",
        ),
        "http-403": (
            "model_unavailable",
            "Model unavailable",
            f"This account can’t use the chosen model. {again}",
        ),
        "http-429": ("limited", "Limit reached", f"Groq’s rate limit was reached. {again}"),
        "limit": (
            "limited",
            "Limit reached",
            f"Kosh’s own allowance for this hour or day is used up. {again}",
        ),
        "session": (
            "limited",
            "Paused",
            f"An approved test session has this key to itself. {again}",
        ),
        "plan-changed": (
            "blocked",
            "Plan changed",
            f"Groq reported limits above its free plan, which could cost money. {again}",
        ),
        "records": (
            "blocked",
            "Paused",
            "Kosh can’t read its record of what it sent, so it sends nothing.",
        ),
    }
    if standing.reason in known:
        return known[standing.reason]
    if standing.until == math.inf:
        return "blocked", "Stopped", f"Groq’s reply couldn’t be verified. {again}"
    return "unreachable", "Paused", f"Groq didn’t answer properly. {again}"


# News ------------------------------------------------------------------------


def news_folder(saved: Saved) -> Path | None:
    root = Path(os.getenv("KOSH_MARKETAUX_PROFILE") or saved.news_profile or "")
    return root if root.is_absolute() else None


def news_connection() -> Connection:
    """News has its own key, limits and switch. It works the same with AI on or off."""
    saved = load()

    def says(state: State, label: str, detail: str, step: str | None = None) -> Connection:
        return Connection(
            state=state,
            label=label,
            detail=detail,
            next_step=step,
            last_used_at=used,
            permission=held,
        )

    used: str | None = None
    held: Literal["given", "needed"] | None = None
    root = news_folder(saved)
    if offline():
        return says("offline", "Offline", OFFLINE)
    if root is None:
        if news.news_enabled() and "@" in os.getenv("KOSH_SEC_USER_AGENT", ""):
            return says("ready", "Ready", "Kosh can read public filings from the US regulator.")
        return says("not_configured", "Not set up", "No news provider is set up on this computer.")
    try:
        private(root / "token")
    except (OSError, DomainError):
        return says(
            "missing_key",
            "No key",
            "The private news folder has no readable token.",
            "Check that the token file exists and only you can read it.",
        )
    held = "given" if permission.read(root, "marketaux") else "needed"
    if not saved.news:
        return says("off", "Off", "You turned news off. Your key is still stored.")
    if not news.news_enabled():
        return says("off", "Off", "News was turned off when this copy of Kosh was started.")
    try:
        budget = news.NewsBudget()
        with news.ledger(budget.root, budget.proof) as state:
            status = budget.status(state)
            used = news.utc(state.last_start) if state.last_start else None
    except DomainError:
        return says(
            "needs_approval",
            "Not turned on",
            "Your token is stored and ready. Nothing is sent until you turn news on. It then stays "
            "on, also after a restart or a reset, until you withdraw it.",
        )
    if status.can_refresh:
        # An operator's dated check also allows this, without a lasting permission.
        held = "given" if held == "given" else None
        return says(
            "ready",
            "Ready",
            f"{status.remaining} of Kosh’s {status.daily_limit} requests a day are left.",
        )
    if state.denied:
        held = "needed"
        return says(
            "invalid_key",
            "Key rejected",
            "Marketaux refused the stored token. Put a working one in the token file, then turn "
            "news on again.",
        )
    return says("limited", "Waiting", status.reason)


def allow_ai(given: AIPermission) -> None:
    """Keep the owner's permission to use hosted AI until they withdraw it. Sends nothing."""
    saved = load()
    if not saved.ai_profile:
        raise DomainError("No hosted model is set up on this computer.")
    if not (given.free_plan and given.zero_retention and given.fictional_only):
        raise DomainError("Hosted AI can be turned on only when all three are true.")
    folder = Path(saved.ai_profile)
    try:
        groq_values((folder / "free.env").read_bytes())
    except (OSError, ValueError):
        raise DomainError("The private profile isn’t complete. The README lists it.") from None
    permission.give(folder, "groq", [name for name, agreed in given if agreed])
    save(saved.model_copy(update={"mode": "auto"}))


def allow_news(given: NewsPermission) -> None:
    """The same for news. It has its own key, permission and limits."""
    folder = news_folder(load())
    if folder is None:
        raise DomainError("No news provider is set up on this computer.")
    if not (given.free_plan and given.only_kosh_uses_it and given.terms_allow_private_display):
        raise DomainError("Kosh can check for news only when all three are true.")
    permission.give(folder, "marketaux", [name for name, agreed in given if agreed])
    switch_news(True)


def withdraw(which: Literal["ai", "news"]) -> None:
    saved = load()
    folder = news_folder(saved) if which == "news" else saved.ai_profile
    if folder:
        permission.withdraw(Path(folder))


def switch_news(on: bool) -> None:
    save(load().model_copy(update={"news": on}))
    os.environ["KOSH_NEWS_ENABLED"] = "1" if on else "0"


def connection_routes(model: Callable[[], Awaitable[Connection]]) -> APIRouter:
    router = APIRouter(prefix="/connections")

    async def current() -> Connections:
        return Connections(ai=await model(), news=news_connection(), mode=load().mode)

    @router.get("", response_model=Connections)
    async def read() -> Connections:
        return await current()

    @router.post("", response_model=Connections)
    async def choose(choice: Choice) -> Connections:
        if choice.mode:
            save(load().model_copy(update={"mode": choice.mode}))
        if choice.news is not None:
            switch_news(choice.news)
        return await current()

    @router.post("/allow-ai", response_model=Connections)
    async def ai_allowed(given: AIPermission) -> Connections:
        allow_ai(given)
        return await current()

    @router.post("/allow-news", response_model=Connections)
    async def news_allowed(given: NewsPermission) -> Connections:
        allow_news(given)
        return await current()

    @router.post("/withdraw", response_model=Connections)
    async def withdrawn(what: Withdrawal) -> Connections:
        withdraw(what.which)
        return await current()

    return router
