"""Small reviewed-source universe. Immutable editions, book-local relevance and refresh tasks."""

import asyncio
import hashlib
import json
import os
import re
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter
from pydantic import Field, TypeAdapter, ValidationError

from kosh.assistant_runtime import SourceSpan
from kosh.common import DomainError, day, decimal, now, today
from kosh.companion_service import CompanionService
from kosh.contracts import Contract
from kosh.marketaux import Marketaux, headline_relationship, marketaux_view, publisher_link
from kosh.news_budget import ISSUER, MarketauxStatus, Snapshot, news_enabled, utc
from kosh.news_sources import ISSUERS, filing_editions, news_window, timestamp
from kosh.provider import GDELTDiscovery, ReviewedArticleFetcher, SECSubmissionsFetcher
from kosh.storage import decode, encode

REGISTRY = json.loads((Path(__file__).parents[1] / "fixtures/public-research.json").read_text())
VERIFIED = "2026-10-31"
EXPOSURES = {"KOSH-EQUITY": "equity", "KOSH-GOLD": "gold", "KOSH-BOND": "bond", "Cash": "cash"}


class Article(Contract):
    id: str
    title: str = Field(min_length=3, max_length=250)
    url: str = Field(max_length=2048)
    publisher: str = Field(min_length=2, max_length=100)
    published: str
    available_at: str
    fetched_at: str
    quote: str = Field(max_length=500)
    summary: str = Field(max_length=600)
    why: str = Field(max_length=800)
    interests: list[str]
    exposures: list[str]
    mode: Literal["replay", "verified-refresh", "explicit-link", "issuer-news"]
    category: Literal["reference", "news"] = "reference"
    published_at: str | None = None
    edition: str | None = None
    relationship: str = "asset-class context; no look-through"
    window: Literal["recent", "earlier", "unknown-time", "future", "reference"] = "reference"
    rights: str = "SEC government-created educational material; metadata and short quotation only."


def combined_demo_articles(path: Path) -> list[Article]:
    """Load only the metadata cache exported from the verified Infosys demo."""
    try:
        with path.open("rb") as source:
            raw = source.read(32769)
        if len(raw) > 32768:
            raise ValueError("Cache exceeds the metadata limit")
        articles = TypeAdapter(list[Article]).validate_json(raw)
        if len(articles) > 3 or len({article.url for article in articles}) != len(articles):
            raise ValueError("Unexpected cache size or duplicate URLs")
        for article in articles:
            published, fetched, available = (
                timestamp(value)
                for value in (article.published_at, article.fetched_at, article.available_at)
            )
            if (
                article.mode != "issuer-news"
                or article.category != "news"
                or article.exposures != ["ISIN:INE009A01021"]
                or article.quote
                or article.rights != "Link and publication metadata only. Publisher terms apply."
                or not re.fullmatch(r"[0-9a-f]{64}", article.id)
                or publisher_link(article.url) != article.url
                or not published
                or not fetched
                or not available
                or not published <= available <= fetched <= datetime.now(UTC)
                or article.published != published.date().isoformat()
            ):
                raise ValueError("Unverified demonstration metadata")
    except (OSError, ValueError, ValidationError):
        raise DomainError(
            "The configured demonstration news cache is unavailable or invalid."
        ) from None
    return articles


def install_combined_demo_articles(service: CompanionService, articles: list[Article]) -> None:
    with service.store.transaction() as db:
        if service.setup(db).mode != "sample":
            raise DomainError("News replay is available only for a demonstration book.")
        db.executemany(
            "INSERT OR IGNORE INTO portfolio_articles VALUES(?,?)",
            [(article.id, article.model_dump_json()) for article in articles],
        )


class RefreshInput(Contract):
    kind: Literal["reference", "news", "discovery"] = "reference"
    instrument: str | None = Field(default=None, max_length=100)
    use_cache: bool = True
    confirm_issuer: bool = Field(default=False, strict=True)
    scheduled: bool = Field(default=False, strict=True)


class DiscoveryLead(Contract):
    url: str
    title: str
    publisher: str
    discovered_at: str
    publication_basis: str


class ResearchTaskView(Contract):
    id: str
    status: Literal["refreshing", "completed", "partial", "error", "cancelled", "interrupted"]
    scope: str | None
    mode: Literal["replay", "verified-refresh", "issuer-news", "gdelt-discovery"]
    leads: list[DiscoveryLead] = Field(default_factory=list, max_length=5)
    articles: list[str]
    errors: list[str]
    calls: int = Field(ge=0, le=3)
    last_success: str | None
    news_provider: Literal["sec", "marketaux"] | None = None


class ResearchAllowance(Contract):
    daily_calls: int
    request_calls: int
    remaining_refreshes: int = Field(ge=0, le=2)
    seconds: int
    tokens: Literal[0]
    spend_usd: Literal["0"]


class PublicCompany(Contract):
    instrument: str
    name: str
    articles: list[Article]
    last_checked: str | None


class ResearchOverview(Contract):
    articles: list[Article]
    tasks: list[ResearchTaskView]
    allowance: ResearchAllowance
    mode: Literal["replay", "verified-refresh"]
    verified_on: str
    news_configured: bool
    marketaux: MarketauxStatus | None = None
    news_provider: Literal["sec", "marketaux"] | None = None
    discovery_configured: bool = False
    news_coverage: str
    supported_instruments: list[str]
    last_news_success: str | None
    # News about the reviewed public company when it isn't held. Never mixed into the book's news.
    public_company: PublicCompany | None = None


class ArticleLink(Contract):
    title: str = Field(min_length=3, max_length=250)
    url: str = Field(max_length=2048)
    publisher: str = Field(min_length=2, max_length=100)
    published: str
    instrument: str = Field(max_length=100)
    acknowledge_link_only: Literal[True]


def checked_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise DomainError("The article URL has an invalid host or port.") from exc
    if (
        parts.scheme != "https"
        or parts.hostname not in {"www.investor.gov", "www.sec.gov"}
        or parts.username
        or parts.password
        or port not in {None, 443}
        or parts.fragment
        or parts.query
        or "\\" in value
        or any(ord(c) < 33 for c in value)
    ):
        raise DomainError("Use a direct HTTPS SEC or Investor.gov article link without parameters.")
    return value


def edition(record: dict[str, Any], *, live: bool = False) -> Article:
    value = {k: v for k, v in record.items() if k not in {"key", "date_marker"}}
    checked_url(value["url"])
    digest = hashlib.sha256(encode({**value, "live": live}).encode()).hexdigest()
    return Article(
        id=digest,
        **value,
        available_at=VERIFIED,
        fetched_at=now() if live else VERIFIED,
        mode="verified-refresh" if live else "replay",
    )


class PortfolioResearch:
    def __init__(self, service: CompanionService) -> None:
        self.service, self.store = service, service.store
        self.running: dict[str, asyncio.Task[None]] = {}

    def relevant(self, instrument: str | None = None) -> list[Article]:
        state = self.service.state()
        holdings = {h["instrument"] for h in state["portfolio"]["holdings"]} | {"Cash"}
        if instrument and instrument not in holdings:
            raise DomainError("Research selection is outside this book.")
        profile = state["profiles"][0]["profile"] if state["profiles"] else {}
        subjects = {instrument} if instrument else set(holdings)
        cash = state["portfolio"]["cash"]["value"]
        if cash is None or decimal(cash) <= 0:
            subjects.discard("Cash")
        exposure = {value for i in subjects for value in (i, EXPOSURES.get(i, i))}
        goal = state["active_goal"]
        near = bool(goal and (day(goal["target_date"]) - today()).days <= 1461)
        with closing(self.store.connect()) as db:
            rows = [
                Article.model_validate(decode(r[0]))
                for r in db.execute("SELECT payload FROM portfolio_articles ORDER BY rowid DESC")
            ]
            # A private cache entry is visible only after this book requested its exact IDs.
            if ISSUER in subjects and os.getenv("KOSH_MARKETAUX_PROFILE"):
                _, snapshots = marketaux_view()
                if snapshots:
                    permitted = {
                        (task["last_success"], identity)
                        for record in db.execute(
                            "SELECT payload FROM research_refreshes "
                            "WHERE status IN ('completed','partial') ORDER BY rowid DESC LIMIT 30"
                        )
                        if (task := decode(record[0])).get("news_provider") == "marketaux"
                        and task["scope"] == ISSUER
                        for identity in task["articles"]
                    }
                    for snapshot in reversed(snapshots):
                        for item in snapshot.articles:
                            if (snapshot.fetched_at, str(item.get("id"))) in permitted:
                                try:
                                    article = Article.model_validate(item)
                                except ValidationError:
                                    continue
                                if (
                                    article.edition == "marketaux-private"
                                    and article.exposures == [ISSUER]
                                    and article.category == "news"
                                    and not article.quote
                                ):
                                    rows.append(article)
        # Replay remains usable before a refresh, without writing anything on a GET.
        rows += [edition(r) for r in REGISTRY]
        chosen = []
        seen: set[str] = set()
        for article in rows:
            if (
                article.url in seen
                or article.id in seen
                or not exposure.intersection(article.exposures)
            ):
                continue
            if article.category == "news" and not article.quote:
                issuer = next(
                    (key for key in article.exposures if key in subjects and key in ISSUERS),
                    None,
                )
                try:
                    if not issuer or publisher_link(article.url) != article.url:
                        continue
                except ValueError:
                    continue
                # Previously saved Marketaux rows equated listing match with article subject.
                article = article.model_copy(
                    update={"relationship": headline_relationship(issuer, article.title)}
                )
            seen.update((article.url, article.id))
            score = int(profile.get("interests") in article.interests) * 4
            score += int(near and "liquidity" in article.interests) * 2
            if instrument and article.mode == "explicit-link":
                score += 1
            reason = article.why
            if goal:
                reason += f" Goal: {goal['title']}; fixed deadline {goal['target_date']}."
            if profile.get("depth") == "detailed":
                reason += (
                    " Relevance comes from asset class, confirmed interest and horizon; "
                    "no look-through constituent or price-causation claim is made."
                )
            window = (
                news_window(article.published_at, datetime.now(UTC))
                if article.category == "news"
                else "reference"
            )
            if window == "future":
                continue
            chosen.append((score, article.model_copy(update={"why": reason, "window": window})))
        chosen.sort(key=lambda item: (item[0], item[1].published), reverse=True)
        return [a for _, a in chosen[:30]]

    def selected_news_metadata(
        self, instrument: str | None, as_of: str, identity: str
    ) -> Article | None:
        """Resolve a selected publisher link without retrieving the article body."""
        article = next((a for a in self.relevant(instrument) if a.id == identity), None)
        if article is None:
            raise DomainError("Selected article is outside the current research scope.")
        if article.category != "news" or article.quote:
            return None
        if article.edition == "marketaux-private":
            raise DomainError("Private provider headlines cannot be saved as chat citations.")
        publication = timestamp(article.published_at)
        availability = timestamp(article.available_at)
        cutoff = day(as_of)
        if (
            publication is None
            or availability is None
            or publication.date() > cutoff
            or availability.date() > cutoff
        ):
            raise DomainError("That headline was not available on the selected date.")
        return article

    def source_spans(
        self, instrument: str | None, as_of: str, identity: str | None = None
    ) -> list[SourceSpan]:
        articles = self.relevant(instrument)
        if identity:
            articles = [a for a in articles if a.id == identity]
            if not articles:
                raise DomainError("Selected article is outside the current research scope.")
        return [
            SourceSpan(
                passage_id="article:" + a.id,
                title=a.title,
                text=a.quote,
                published=a.published,
                effective=a.available_at[:10],
                source_url=a.url,
                rights=a.rights,
                content_hash=a.id,
                locator="SEC filing metadata" if a.category == "news" else "Reviewed short passage",
            )
            for a in articles
            if a.quote and a.available_at[:10] <= as_of and a.published <= as_of
        ][:3]

    def overview(self, instrument: str | None = None) -> dict[str, Any]:
        self.recover()
        with closing(self.store.connect()) as db:
            rows = list(db.execute("SELECT * FROM research_refreshes ORDER BY rowid DESC LIMIT 30"))
        used = sum(r["day"] == datetime.now(UTC).date().isoformat() for r in rows)
        tasks: list[dict[str, Any]] = [
            {"id": r["id"], "status": r["status"], **decode(r["payload"])} for r in rows
        ]
        supported = [
            h["instrument"]
            for h in self.service.state()["portfolio"]["holdings"]
            if h["instrument"] in ISSUERS and (instrument is None or h["instrument"] == instrument)
        ]
        sec_agent = os.getenv("KOSH_SEC_USER_AGENT", "")
        offline = os.getenv("KOSH_OFFLINE") == "1"
        marketaux, snapshots = marketaux_view()
        if marketaux:
            successes = {
                task["last_success"]
                for task in tasks
                if task.get("news_provider") == "marketaux"
                and task["status"] in {"completed", "partial"}
                and task["scope"] == ISSUER
            }
            marketaux.cache_expires_at = next(
                (utc(s.expires) for s in snapshots if s.fetched_at in successes), None
            )
        news_provider = None
        if not news_enabled():
            news_coverage = "Live issuer news is disabled."
        elif marketaux:
            news_coverage = marketaux.reason
            if marketaux.can_refresh or (snapshots and snapshots[-1].fresh()):
                news_provider = "marketaux"
        elif "@" in sec_agent and len(sec_agent) <= 200:
            news_provider = "sec"
            news_coverage = "SEC provides US disclosures for the verified Infosys issuer."
        else:
            news_coverage = (
                "Live issuer news is enabled. Set a server-side Marketaux token profile "
                "or SEC contact."
            )
        if news_provider:
            news_coverage += " No fund look-through. " + (
                "Supported direct issuer holdings only."
                if supported
                else "No supported issuer in this selection."
            )
        held = any(h["instrument"] == ISSUER for h in self.service.state()["portfolio"]["holdings"])
        return {
            "articles": [a.model_dump() for a in self.relevant(instrument)],
            "tasks": tasks,
            "allowance": {
                "daily_calls": 6,
                "request_calls": 3,
                "remaining_refreshes": max(0, 2 - used),
                "seconds": 30,
                "tokens": 0,
                "spend_usd": "0",
            },
            "mode": "verified-refresh"
            if not offline and os.getenv("KOSH_RESEARCH_LIVE") == "1"
            else "replay",
            "verified_on": VERIFIED,
            "news_configured": news_provider is not None,
            "news_provider": news_provider,
            "marketaux": marketaux.model_dump() if marketaux else None,
            "discovery_configured": not offline and os.getenv("KOSH_GDELT_ENABLED") == "1",
            "news_coverage": news_coverage,
            "supported_instruments": supported,
            "public_company": self.public_company(tasks, snapshots)
            if marketaux and not held and instrument is None
            else None,
            "last_news_success": next(
                (
                    task["last_success"]
                    for task in tasks
                    if supported
                    and task["mode"] == "issuer-news"
                    and task["status"] in {"completed", "partial"}
                    and task.get("last_success")
                    and (task["scope"] is None or task["scope"] in supported)
                ),
                None,
            ),
        }

    def news_subjects(self) -> list[str]:
        overview = self.overview()
        public = overview["public_company"]
        return [*overview["supported_instruments"], *([public["instrument"]] if public else [])]

    def public_company(
        self, tasks: list[dict[str, Any]], snapshots: list[Snapshot]
    ) -> dict[str, Any]:
        """The reviewed listed company, for a book that doesn't hold it. Never part of the book."""
        asked = {
            task["last_success"]: task["articles"]
            for task in tasks
            if task.get("news_provider") == "marketaux"
            and task["scope"] == ISSUER
            and task["status"] in {"completed", "partial"}
        }
        latest = next((item for item in reversed(snapshots) if item.fetched_at in asked), None)
        kept = asked[latest.fetched_at] if latest else []
        shown = [
            Article.model_validate(item)
            for item in (latest.articles if latest else [])
            if str(item.get("id")) in kept
        ]
        return {
            "instrument": ISSUER,
            "name": str(ISSUERS[ISSUER]["name"]),
            "articles": [
                article
                for article in shown
                if news_window(article.published_at, datetime.now(UTC)) != "future"
            ],
            "last_checked": latest.fetched_at if latest else None,
        }

    async def fetch(self, record: dict[str, Any]) -> Article:
        text = await ReviewedArticleFetcher().read(checked_url(record["url"]))
        if record["quote"] not in text or record["date_marker"] not in text:
            raise DomainError("The source edition changed. Manual provenance review is required.")
        return edition(record, live=True)

    def start(self, payload: RefreshInput) -> dict[str, Any]:
        self.recover()
        everything = self.overview()
        # The public company is the one selection allowed outside the book, and only for news.
        public = (
            payload.kind == "news"
            and payload.instrument == ISSUER
            and everything["public_company"] is not None
        )
        if not public:
            self.relevant(payload.instrument)
        news_provider = None
        offline = os.getenv("KOSH_OFFLINE") == "1"
        live = not offline and os.getenv("KOSH_RESEARCH_LIVE") == "1"
        if payload.kind == "news":
            overview = everything if public else self.overview(payload.instrument)
            if not overview["news_configured"]:
                if news_enabled() and payload.confirm_issuer and payload.instrument == ISSUER:
                    for task in overview["tasks"]:
                        if (
                            task["status"] == "refreshing"
                            and task.get("news_provider") == "marketaux"
                            and task["scope"] == ISSUER
                        ):
                            return {"id": task["id"], "status": "pending"}
                raise DomainError(overview["news_coverage"])
            if not overview["supported_instruments"] and not public:
                raise DomainError(
                    "No verified issuer news mapping for this selection; this is unsupported "
                    "coverage, not a quiet news period."
                )
            news_provider = overview["news_provider"]
        if news_provider == "marketaux":
            if not payload.confirm_issuer or payload.instrument != ISSUER:
                raise DomainError("Confirm the public Infosys lookup for this holding.")
            if payload.scheduled and not overview["marketaux"]["schedule_allowed"]:
                raise DomainError("Scheduled Marketaux checks are disabled.")
        elif payload.scheduled or payload.confirm_issuer:
            raise DomainError("Marketaux authorization is unavailable.")
        if payload.kind == "discovery":
            if offline or os.getenv("KOSH_GDELT_ENABLED") != "1":
                raise DomainError("Public news discovery is not configured.")
            if payload.instrument != "ISIN:INE009A01021":
                raise DomainError(
                    "Choose a verified supported direct issuer holding for discovery."
                )
        scope = encode(
            {
                "instrument": payload.instrument,
                "mode": live,
                "kind": payload.kind,
                **(
                    {"confirmed": payload.confirm_issuer, "scheduled": payload.scheduled}
                    if news_provider == "marketaux"
                    else {}
                ),
                "news_provider": news_provider,
            }
        )
        with self.store.transaction() as db:
            active = db.execute(
                "SELECT id FROM research_refreshes WHERE status='refreshing'"
            ).fetchone()
            if active:
                matching = db.execute(
                    "SELECT id FROM research_refreshes WHERE status='refreshing' AND scope=?",
                    (scope,),
                ).fetchone()
                if matching and payload.kind == "news":
                    return {"id": matching["id"], "status": "pending"}
                raise DomainError("A research refresh is already running for this book.")
            if news_provider == "marketaux":
                _, snapshots = marketaux_view()
                if snapshots and snapshots[-1].fresh():
                    for task in overview["tasks"]:
                        if (
                            task.get("news_provider") == "marketaux"
                            and task["scope"] == payload.instrument
                            and task["status"] in {"completed", "partial"}
                            and task["last_success"] == snapshots[-1].fetched_at
                        ):
                            return {"id": task["id"], "status": "cached"}
            elif payload.use_cache:
                cached = db.execute(
                    "SELECT id FROM research_refreshes WHERE scope=? "
                    "AND status='completed' AND created_at>=? ORDER BY rowid DESC",
                    (
                        scope,
                        (
                            datetime.now(UTC) - timedelta(minutes=15)
                            if payload.kind == "news"
                            else datetime.now(UTC) - timedelta(hours=24)
                        ).isoformat(),
                    ),
                ).fetchone()
                if cached:
                    return {"id": cached["id"], "status": "cached"}
            used = db.execute(
                "SELECT count(*) FROM research_refreshes WHERE day=?",
                (datetime.now(UTC).date().isoformat(),),
            ).fetchone()[0]
            if used >= 2:
                raise DomainError("Research allowance exhausted: two refreshes per UTC day.")
            if payload.scheduled and used:
                raise DomainError("The remaining book refresh is reserved for manual use.")
            identity = uuid4().hex
            db.execute(
                "INSERT INTO research_refreshes VALUES(?,?,?,?,?,?)",
                (
                    identity,
                    datetime.now(UTC).date().isoformat(),
                    scope,
                    "refreshing",
                    now(),
                    encode(
                        {
                            "scope": payload.instrument,
                            "mode": "gdelt-discovery"
                            if payload.kind == "discovery"
                            else "issuer-news"
                            if payload.kind == "news"
                            else "verified-refresh"
                            if live
                            else "replay",
                            "news_provider": news_provider,
                            "articles": [],
                            "errors": [],
                            "calls": 0,
                            "last_success": None,
                        }
                    ),
                ),
            )
        return {"id": identity, "status": "refreshing"}

    async def run(self, identity: str) -> None:
        with closing(self.store.connect()) as db:
            row = db.execute("SELECT * FROM research_refreshes WHERE id=?", (identity,)).fetchone()
        if not row or row["status"] != "refreshing":
            return
        payload = decode(row["payload"])
        options = decode(row["scope"])
        marketaux: Marketaux | None = None
        results: list[str] = []
        errors: list[str] = []
        calls = 0
        leads: list[dict[str, str]] = []
        try:
            async with asyncio.timeout(20):
                if os.getenv("KOSH_OFFLINE") == "1" and payload["mode"] != "replay":
                    raise DomainError("Offline mode stopped the refresh.")
                if payload["mode"] == "gdelt-discovery":
                    calls += 1
                    leads = await GDELTDiscovery().search("Infosys")
                records = (
                    [
                        {"instrument": i}
                        for i in self.news_subjects()
                        if not payload["scope"] or i == payload["scope"]
                    ][:3]
                    if payload["mode"] == "issuer-news"
                    else []
                    if payload["mode"] == "gdelt-discovery"
                    else REGISTRY[:3]
                )
                if payload["mode"] == "issuer-news" and not records:
                    raise DomainError("No supported issuer remains in this selection.")
                for record in records:
                    await asyncio.sleep(0)
                    with closing(self.store.connect()) as db:
                        status_row = db.execute(
                            "SELECT status FROM research_refreshes WHERE id=?", (identity,)
                        ).fetchone()
                    if not status_row or status_row[0] != "refreshing":
                        raise asyncio.CancelledError
                    try:
                        if payload["mode"] == "issuer-news":
                            instrument = record["instrument"]
                            if payload.get("news_provider") == "marketaux":
                                marketaux = Marketaux()
                                try:
                                    editions, rejected = await marketaux.refresh(
                                        instrument,
                                        confirmed=options.get("confirmed") is True,
                                        scheduled=options.get("scheduled") is True,
                                        current=lambda: self._current_news_request(identity),
                                    )
                                finally:
                                    calls += marketaux.calls
                                if rejected:
                                    errors.append(
                                        f"{rejected} Marketaux items failed "
                                        "publisher, date or issuer checks."
                                    )
                            else:
                                if not news_enabled():
                                    raise DomainError("Live issuer news is disabled.")
                                calls += 1
                                response = await SECSubmissionsFetcher().read(
                                    str(ISSUERS[instrument]["cik"])
                                )
                                editions, rejected = filing_editions(response, instrument)
                                if rejected:
                                    errors.append(
                                        f"{rejected} filings excluded for invalid identity, URL "
                                        "or future publication time."
                                    )
                            articles = [Article.model_validate(a) for a in editions]
                        elif payload["mode"] == "verified-refresh":
                            if os.getenv("KOSH_OFFLINE") == "1":
                                raise DomainError("Offline mode stopped the refresh.")
                            calls += 1
                            article = await self.fetch(record)
                            articles = [article]
                        else:
                            articles = [edition(record)]
                        with self.store.transaction() as db:
                            if (
                                db.execute(
                                    "SELECT status FROM research_refreshes WHERE id=?", (identity,)
                                ).fetchone()[0]
                                != "refreshing"
                            ):
                                raise asyncio.CancelledError
                            for article in articles:
                                if marketaux:
                                    continue
                                db.execute(
                                    "INSERT OR IGNORE INTO portfolio_articles VALUES(?,?)",
                                    (article.id, article.model_dump_json()),
                                )
                        results.extend(article.id for article in articles)
                    except (DomainError, UnicodeError) as exc:
                        errors.append(
                            str(exc)
                            if isinstance(exc, DomainError)
                            else "Reviewed source request failed; no private query was sent."
                        )
            status = "partial" if errors and results else "error" if errors else "completed"
        except asyncio.CancelledError:
            status = "cancelled"
        except TimeoutError:
            status = "partial" if results else "error"
            errors.append("Refresh time limit reached.")
        except DomainError as exc:
            status = "partial" if results else "error"
            errors.append(str(exc))
        payload.update(
            articles=results,
            leads=leads,
            errors=errors,
            calls=calls,
            last_success=(marketaux.fetched_at if marketaux else now())
            if status == "completed" or results
            else None,
        )
        with self.store.transaction() as db:
            db.execute(
                "UPDATE research_refreshes SET status=CASE WHEN status='refreshing' "
                "THEN ? ELSE status END,payload=? WHERE id=? "
                "AND status IN ('refreshing','cancelled')",
                (status, encode(payload), identity),
            )
        self.running.pop(identity, None)

    def _current_news_request(self, identity: str) -> bool:
        with closing(self.store.connect()) as db:
            active = db.execute(
                "SELECT 1 FROM research_refreshes WHERE id=? AND status='refreshing'", (identity,)
            ).fetchone()
        return bool(active) and ISSUER in self.news_subjects()

    def launch(self, identity: str) -> None:
        self.running[identity] = asyncio.create_task(self.run(identity))

    def cancel(self, identity: str) -> bool:
        task = self.running.get(identity)
        with self.store.transaction() as db:
            updated = db.execute(
                "UPDATE research_refreshes SET status='cancelled' WHERE id=? "
                "AND status='refreshing'",
                (identity,),
            ).rowcount
        if task and updated:
            task.cancel()
        return bool(updated)

    def recover(self) -> None:
        # A crashed worker cannot leave the book permanently locked; its attempt stays counted.
        cutoff = (datetime.now(UTC) - timedelta(seconds=35)).isoformat()
        with self.store.transaction() as db:
            db.execute(
                "UPDATE research_refreshes SET status='interrupted' "
                "WHERE status='refreshing' AND created_at<?",
                (cutoff,),
            )


def portfolio_research_routes(service: CompanionService) -> APIRouter:
    research = PortfolioResearch(service)
    router = APIRouter(prefix="/api/companion/research")

    @router.get("", response_model=ResearchOverview)
    def overview(instrument: str | None = None) -> dict[str, Any]:
        return research.overview(instrument)

    @router.post("/refresh")
    async def refresh(payload: RefreshInput) -> dict[str, Any]:
        task = research.start(payload)
        if task["status"] == "refreshing":
            research.launch(task["id"])
        return task

    @router.post("/{identity}/cancel")
    async def cancel(identity: str) -> dict[str, bool]:
        return {"cancelled": research.cancel(identity)}

    @router.post("/links")
    def add_link(payload: ArticleLink) -> Article:
        checked_url(payload.url)
        if day(payload.published) > today():
            raise DomainError("Article publication cannot be future dated.")
        current = service.state()
        if payload.instrument not in {h["instrument"] for h in current["portfolio"]["holdings"]}:
            raise DomainError("Link instrument is outside this book.")
        identity = hashlib.sha256(payload.model_dump_json().encode()).hexdigest()
        article = Article(
            id=identity,
            title=payload.title,
            url=payload.url,
            publisher=payload.publisher,
            published=payload.published,
            available_at=today().isoformat(),
            fetched_at=now(),
            quote="",
            summary="Owner-provided link. Content and metadata not verified.",
            why="Explicit interest for this holding; no causal claim.",
            interests=[current["setup"]["profile"]["interests"]],
            exposures=[payload.instrument],
            mode="explicit-link",
            rights="Link only; no content fetched or republished.",
        )
        with service.store.transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO portfolio_articles VALUES(?,?)",
                (identity, article.model_dump_json()),
            )
        return article

    return router
