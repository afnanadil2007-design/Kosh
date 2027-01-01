"""Bounded metadata-only Marketaux integration for reviewed Indian issuers."""

import asyncio
import hashlib
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field, ValidationError

from kosh import news_budget as budget
from kosh.common import DomainError
from kosh.news_sources import ISSUERS, timestamp
from kosh.provider import MarketauxTransport

# Require the verified ordinary share identity and an exact provider listing match.
QUALIFIED_EXCHANGES = {budget.ISSUER: budget.LISTINGS}
EXCHANGES = {"NSE": "NSE", "XNSE": "NSE", "BSE": "BSE", "XBOM": "BSE"}


def headline_relationship(instrument: str, title: str) -> str:
    """Conservative headline scope for a previously verified listing match."""
    if re.search(
        r"\b(sensex|nifty|stock markets?|market wrap|stocks to watch|top gainers)\b",
        title,
        re.IGNORECASE,
    ):
        return "market-context"
    if re.search(r"\b(it|technology|tech) (stocks|sector|shares|index)\b", title, re.I):
        return "sector-context"
    issuer = ISSUERS[instrument]
    name = re.escape(str(issuer["name"]))
    if re.match(
        rf"^{name}(?: limited| ltd\.?|['’]s)? (?:announces|reports|posts|signs|"
        r"acquires|appoints|launches|raises|cuts|wins|results|earnings)\b",
        title,
        re.IGNORECASE,
    ):
        return "company-subject"
    return "issuer-mention"


class Entity(BaseModel):
    symbol: str = Field(max_length=50)
    name: str = Field(max_length=200)
    exchange: str
    country: str
    type: str


class ArticleMetadata(BaseModel):
    uuid: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=3, max_length=250)
    url: str = Field(max_length=2048)
    source: str = Field(min_length=2, max_length=100)
    published_at: str = Field(max_length=50)
    entities: list[Entity] = Field(max_length=100)


def publisher_link(value: str) -> str:
    if re.search(r"[\x00-\x20\x7f-\x9f<>\\]", value):
        raise ValueError("Invalid publisher URL")
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host)
        or host.endswith((".local", ".internal", ".localhost", ".test"))
        or host == "api.marketaux.com"
        or host.endswith((".arpa", ".onion"))
    ):
        raise ValueError("Invalid publisher URL")
    return urlunsplit(("https", host, parsed.path, "", ""))


def marketaux_view() -> tuple[budget.MarketauxStatus | None, list[budget.Snapshot]]:
    if not os.getenv("KOSH_MARKETAUX_PROFILE"):
        return None, []
    try:
        account = budget.NewsBudget()
        with budget.ledger(account.root, account.proof) as state:
            return account.status(state), state.snapshots
    except DomainError as exc:
        return budget.MarketauxStatus(reason=str(exc)), []


class Marketaux:
    def __init__(self, transport: MarketauxTransport | None = None) -> None:
        self.transport = transport or MarketauxTransport()
        self.calls = 0
        self.fetched_at: str | None = None

    async def refresh(
        self,
        instrument: str,
        *,
        confirmed: bool = False,
        scheduled: bool = False,
        current: Callable[[], bool] = lambda: True,
    ) -> tuple[list[dict[str, Any]], int]:
        if not budget.news_enabled():
            raise DomainError(budget.DISABLED)
        if instrument != budget.ISSUER or confirmed is not True:
            raise DomainError("Confirm a public Infosys lookup for this reviewed issuer.")
        account = budget.NewsBudget()
        try:
            async with asyncio.timeout(18):
                with account.reserve(scheduled, current) as state:
                    if not account.active:
                        cached = state.snapshots[-1]
                        self.fetched_at = cached.fetched_at
                        return cached.articles, cached.rejected
                    if not state.listings:
                        rows = await self.transport.read("entity/search", account)
                        state.listings = verified_listings(instrument, rows)
                        if not state.listings:
                            raise DomainError("Marketaux returned no verified Indian listing.")
                        state.mapping_expires = budget.time() + account.proof.retention_seconds
                    rows = await self.transport.read("news/all", account)
                    account.check_authorization()
                    instant = datetime.fromtimestamp(budget.time(), UTC)
                    articles, rejected = self._editions(instrument, state.listings, rows, instant)
                    if rejected and not articles:
                        raise DomainError(
                            "Marketaux items failed publisher, date or issuer checks."
                        )
                    self.fetched_at = instant.isoformat()
                    state.snapshots.append(
                        budget.Snapshot(
                            fetched_at=self.fetched_at,
                            expires=instant.timestamp() + account.proof.retention_seconds,
                            articles=articles,
                            rejected=rejected,
                        )
                    )
                    return articles, rejected
        except TimeoutError:
            raise DomainError("Marketaux timed out. No retry made.") from None
        finally:
            self.calls = account.calls

    @staticmethod
    def _editions(
        instrument: str,
        listings: dict[str, str],
        rows: list[dict[str, Any]],
        instant: datetime,
    ) -> tuple[list[dict[str, Any]], int]:
        found = []
        seen_ids: set[str] = set()
        seen_urls: set[str] = set()
        accepted = 0
        for row in rows[:3]:
            try:
                article = ArticleMetadata.model_validate(row)
                url = publisher_link(article.url)
                published = timestamp(article.published_at)
            except (ValueError, OverflowError, ValidationError):
                continue
            if (
                not published
                or published > instant
                or not re.search(r"\b(?:infosys|infy)\b", article.title, re.I)
                or not article.source.strip()
                or not article.uuid.strip()
                or re.search(
                    r"[<>\x00-\x1f\x7f-\x9f\u202a-\u202e\ud800-\udfff]",
                    article.source + article.title + article.uuid,
                )
            ):
                continue
            if not any(
                match.symbol.upper() in listings
                and listing_exchange(instrument, match) == listings[match.symbol.upper()]
                for match in article.entities
            ):
                continue
            accepted += 1
            if article.uuid in seen_ids or url in seen_urls:
                continue
            seen_ids.add(article.uuid)
            seen_urls.add(url)
            found.append(
                {
                    "id": hashlib.sha256(f"marketaux:{article.uuid}".encode()).hexdigest(),
                    "title": article.title,
                    "url": url,
                    "publisher": article.source,
                    "published": published.date().isoformat(),
                    "available_at": instant.isoformat(),
                    "fetched_at": instant.isoformat(),
                    "quote": "",
                    "summary": "Publisher link from Marketaux. Read the full text at the source.",
                    "why": "Marketaux matched this article to the verified listing.",
                    "interests": ["diversification", "liquidity", "costs"],
                    "exposures": [instrument],
                    "mode": "issuer-news",
                    "category": "news",
                    "edition": "marketaux-private",
                    "published_at": published.isoformat(),
                    "relationship": headline_relationship(instrument, article.title),
                    "rights": "Link and publication metadata only. Publisher terms apply.",
                }
            )
        return found, len(rows[:3]) - accepted


def listing_exchange(instrument: str, entity: Entity) -> str | None:
    issuer = ISSUERS[instrument]
    aliases = {name.casefold() for name in issuer["aliases"]}
    if (
        entity.country.casefold() != "in"
        or entity.name.casefold() not in aliases
        or entity.type.casefold() != "equity"
    ):
        return None
    symbol = entity.symbol.upper()
    qualified_exchange = QUALIFIED_EXCHANGES[instrument].get(symbol)
    if EXCHANGES.get(entity.exchange.upper()) != qualified_exchange:
        return None
    return qualified_exchange


def verified_listings(instrument: str, rows: list[dict[str, Any]]) -> dict[str, str]:
    if instrument not in QUALIFIED_EXCHANGES:
        return {}
    listings = {}
    for row in rows:
        try:
            entity = Entity.model_validate(row)
        except ValidationError:
            continue
        exchange = listing_exchange(instrument, entity)
        if exchange is not None:
            listings[entity.symbol.upper()] = exchange
    return listings
