"""The only outbound adapter: optional fixed-host, consent-gated structured explanation."""

import asyncio
import json
import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, Protocol

import httpx

from kosh.answer_policy import PROMPT
from kosh.common import DomainError
from kosh.news_budget import NewsBudget
from kosh.provider_config import offline
from kosh.research_contracts import ModelExplanation

MODEL = "gpt-5.4-mini-2026-03-17"
MAX_BODY_BYTES = 8000
MAX_OUTPUT = 600
INPUT_PER_MILLION = Decimal("0.75")
OUTPUT_PER_MILLION = Decimal("4.50")
COST_LIMIT = Decimal("0.01")
PRICING_DATE = "2026-10-25"


@dataclass(frozen=True)
class ProviderResult:
    explanation: ModelExplanation
    model: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: str


class ExplanationProvider(Protocol):
    @property
    def available(self) -> bool: ...
    async def complete(self, context: dict[str, object]) -> ProviderResult: ...


class LocalOnlyExplanation:
    """Legacy library routes retain local reads; external turns use the metered companion."""

    @property
    def available(self) -> bool:
        return False

    async def complete(self, context: dict[str, object]) -> ProviderResult:
        raise DomainError("Use Ask Kosh for the configured, budgeted model pathway.")


class OpenAIExplanation:
    @property
    def available(self) -> bool:
        return (
            not offline()
            and os.environ.get("KOSH_MODEL_ENABLED") == "1"
            and bool(os.environ.get("KOSH_MODEL_API_KEY"))
        )

    async def complete(self, context: dict[str, object]) -> ProviderResult:
        if not self.available:
            raise DomainError(
                "Model unavailable. Enable the optional server adapter deliberately; "
                "local evidence tools remain available."
            )
        body: dict[str, Any] = {
            "model": MODEL,
            "store": False,
            "max_output_tokens": MAX_OUTPUT,
            "reasoning": {"effort": "none"},
            "input": [
                {"role": "developer", "content": PROMPT},
                {"role": "user", "content": json.dumps(context, ensure_ascii=True)},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "kosh_evidence",
                    "strict": True,
                    "schema": ModelExplanation.model_json_schema(),
                }
            },
        }
        payload = json.dumps(body, ensure_ascii=True).encode()
        bound = (
            Decimal(len(payload) + 512) * INPUT_PER_MILLION + MAX_OUTPUT * OUTPUT_PER_MILLION
        ) / 1000000
        if len(payload) > MAX_BODY_BYTES or bound > COST_LIMIT:
            raise DomainError(
                "The selected context exceeds the bounded model request. Narrow the "
                "question; local results are preserved."
            )
        # No custom base URL, redirects, provider tools, retry or ambient proxy credentials.
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15), follow_redirects=False, trust_env=False
        ) as client:
            try:
                async with asyncio.timeout(18):
                    async with client.stream(
                        "POST",
                        "https://api.openai.com/v1/responses",
                        content=payload,
                        headers={
                            "Authorization": "Bearer " + os.environ["KOSH_MODEL_API_KEY"],
                            "Content-Type": "application/json",
                        },
                    ) as response:
                        if response.status_code != 200:
                            raise DomainError(
                                "The model provider refused the request. No retry was made; local "
                                "evidence remains available."
                            )
                        raw = bytearray()
                        async for chunk in response.aiter_bytes():
                            raw.extend(chunk)
                            if len(raw) > 100000:
                                raise DomainError(
                                    "Provider response exceeded the local size limit."
                                )
                decoded = json.loads(raw)
                if decoded.get("status") != "completed":
                    raise DomainError(
                        "Provider response was incomplete or refused; no explanation was accepted."
                    )
                texts = [
                    content["text"]
                    for item in decoded.get("output", [])
                    for content in item.get("content", [])
                    if content.get("type") == "output_text"
                ]
                explanation = ModelExplanation.model_validate_json("".join(texts))
                usage = decoded["usage"]
                incoming, outgoing = int(usage["input_tokens"]), int(usage["output_tokens"])
                cost = (incoming * INPUT_PER_MILLION + outgoing * OUTPUT_PER_MILLION) / 1000000
                if (
                    incoming < 0
                    or outgoing < 0
                    or incoming > MAX_BODY_BYTES + 512
                    or outgoing > MAX_OUTPUT
                    or cost > COST_LIMIT
                ):
                    raise DomainError(
                        "Provider usage exceeded the declared request allowance. No further "
                        "request or retry was made."
                    )
                return ProviderResult(explanation, MODEL, incoming, outgoing, str(cost))
            except (httpx.HTTPError, TimeoutError) as exc:
                raise DomainError(
                    "The model request timed out or lost its connection. No retry was "
                    "made; use the local evidence summary."
                ) from exc
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise DomainError(
                    "Provider output did not match the closed answer contract. No "
                    "explanation was accepted."
                ) from exc


class ReviewedArticleFetcher:
    """No queries or private context: only exact, reviewed public registry destinations."""

    async def read(self, url: str) -> str:
        import re
        from html import unescape
        from pathlib import Path

        if offline():
            raise DomainError("Offline mode disables article requests.")
        registry = json.loads(
            (Path(__file__).parents[1] / "fixtures/public-research.json").read_text()
        )
        if url not in {r["url"] for r in registry}:
            raise DomainError("Research destination is outside the reviewed source registry.")
        try:
            async with httpx.AsyncClient(
                timeout=8, follow_redirects=False, trust_env=False
            ) as client:
                async with client.stream(
                    "GET", url, headers={"User-Agent": "Kosh local research/1.0"}
                ) as response:
                    if response.status_code != 200 or "text/html" not in response.headers.get(
                        "content-type", ""
                    ):
                        raise DomainError("Reviewed source unavailable or unsupported format.")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 1000000:
                            raise DomainError("Research source exceeds the size limit.")
            return " ".join(unescape(re.sub("<[^>]*>", " ", raw.decode("utf-8"))).split())
        except (httpx.HTTPError, UnicodeError) as exc:
            raise DomainError("Reviewed source request failed; no private query was sent.") from exc


class MarketauxTransport:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport
        self.statuses: list[int] = []

    async def read(
        self, endpoint: Literal["entity/search", "news/all"], budget: NewsBudget
    ) -> list[dict[str, Any]]:
        import logging

        # Low-level wire debug logs can include a provider-echoed URL in response headers.
        if any(
            logging.getLogger("httpcore." + name).isEnabledFor(logging.DEBUG)
            for name in ("http11", "http2", "connection")
        ):
            raise DomainError("Disable HTTP wire logging before requesting Marketaux news.")
        # The high-level HTTP client logs URLs. The transport keeps query secrets out of that log.
        try:
            async with self.transport or httpx.AsyncHTTPTransport(trust_env=False) as transport:
                params = budget.dispatch(endpoint)
                request = httpx.Request(
                    "GET",
                    f"https://api.marketaux.com/v1/{endpoint}",
                    params=params,
                    headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                    extensions={"timeout": dict(connect=6, read=6, write=6, pool=6)},
                )
                response = await transport.handle_async_request(request)
                try:
                    self.statuses.append(response.status_code)
                    budget.reconcile(response.status_code, response.headers)
                    if response.status_code == 402:
                        raise DomainError("Marketaux quota exhausted. Try after its quota resets.")
                    if response.status_code == 429:
                        raise DomainError("Marketaux rate limit reached. Check the retry time.")
                    if response.status_code in {401, 403}:
                        raise DomainError(
                            "Marketaux access denied. Check the local token and plan."
                        )
                    if response.status_code != 200:
                        raise DomainError("Marketaux is unavailable. Saved coverage may be older.")
                    if response.headers.get("content-encoding", "identity") != "identity":
                        raise ValueError
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 500_000:
                            raise DomainError("Marketaux returned too much metadata.")
                finally:
                    await response.aclose()
            data = json.loads(raw)["data"]
            if (
                not isinstance(data, list)
                or len(data) > 50
                or params["api_token"] in json.dumps(data, ensure_ascii=False)
            ):
                raise ValueError
            return data
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, RecursionError):
            raise DomainError("Marketaux could not return verified metadata.") from None


class SECSubmissionsFetcher:
    """Free public metadata only; one fixed host, verified CIKs, no redirects or private query."""

    async def read(self, cik: str) -> dict[str, Any]:
        from kosh.news_sources import ISSUERS

        if offline():
            raise DomainError("Offline mode disables issuer lookups.")
        agent = os.getenv("KOSH_SEC_USER_AGENT", "")
        if os.getenv("KOSH_NEWS_ENABLED") != "1" or "@" not in agent or len(agent) > 200:
            raise DomainError(
                "Issuer news needs KOSH_NEWS_ENABLED=1 and an identifying "
                "KOSH_SEC_USER_AGENT with contact email."
            )
        if cik not in {i["cik"] for i in ISSUERS.values()}:
            raise DomainError("Issuer is outside the verified news universe.")
        try:
            async with httpx.AsyncClient(
                timeout=8, follow_redirects=False, trust_env=False
            ) as client:
                async with client.stream(
                    "GET",
                    f"https://data.sec.gov/submissions/CIK{cik}.json",
                    headers={"User-Agent": agent, "Accept": "application/json"},
                ) as response:
                    if response.status_code != 200:
                        raise DomainError(
                            "Issuer news access failed; this is not a no-news result."
                        )
                    if "application/json" not in response.headers.get("content-type", ""):
                        raise DomainError("Issuer news returned an unsupported format.")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 2000000:
                            raise DomainError("Issuer news exceeds the response-size limit.")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise DomainError("Issuer news response must be an object.")
            return result
        except (httpx.HTTPError, ValueError) as exc:
            raise DomainError(
                "Issuer news transport failed; no private portfolio details were sent."
            ) from exc


class GDELTDiscovery:
    """Fixed public-issuer metadata query. Leads are never verified publication evidence."""

    endpoint = "https://api.gdeltproject.org/api/v2/doc/doc"

    async def search(self, issuer: str) -> list[dict[str, str]]:
        # The allowlist prevents sending arbitrary portfolio fields or private questions.
        if offline():
            raise DomainError("Offline mode disables public discovery.")
        if issuer != "Infosys":
            raise DomainError("This discovery source has no verified issuer query mapping.")
        try:
            async with httpx.AsyncClient(
                timeout=10, follow_redirects=False, trust_env=False
            ) as client:
                async with client.stream(
                    "GET",
                    self.endpoint,
                    params={
                        "query": '"Infosys"',
                        "mode": "artlist",
                        "format": "json",
                        "timespan": "24h",
                        "maxrecords": 5,
                        "sort": "datedesc",
                    },
                ) as response:
                    if response.status_code != 200:
                        raise DomainError("News discovery is unavailable or rate limited.")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 100000:
                            raise DomainError("News discovery response exceeds its size bound.")
            data = json.loads(raw)
            articles = data.get("articles")
            if not isinstance(articles, list):
                raise DomainError("News discovery did not return its documented article list.")
            from urllib.parse import urlsplit

            leads = []
            seen = set()
            for article in articles[:5]:
                url, title = article.get("url", ""), article.get("title", "")
                if not isinstance(url, str) or not isinstance(title, str):
                    continue
                parts = urlsplit(url)
                # Only public metadata links; no article request or arbitrary URL fetch.
                if (
                    parts.scheme != "https"
                    or parts.username
                    or parts.password
                    or parts.hostname
                    not in {
                        "www.infosys.com",
                        "www.reuters.com",
                        "www.bbc.com",
                        "www.business-standard.com",
                        "www.thehindu.com",
                    }
                    or parts.port not in {None, 443}
                    or url in seen
                    or len(url) > 2048
                    or "infosys" not in title.casefold()
                ):
                    continue
                seen.add(url)
                leads.append(
                    {
                        "url": url,
                        "title": title[:250],
                        "publisher": parts.hostname,
                        "discovered_at": str(article.get("seendate", ""))[:40],
                        "publication_basis": (
                            "Unverified; GDELT seendate is an index observation, not publication."
                        ),
                    }
                )
            return leads
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            raise DomainError("News discovery failed; prior evidence remains available.") from exc
