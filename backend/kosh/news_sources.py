"""Verified issuer identities and publication-time policy, independent of account valuation."""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from kosh.common import DomainError, now

# Ordinary shares and US ADS have the same issuer, not interchangeable prices/units.
ISSUERS = {
    "ISIN:INE009A01021": {
        "id": "infosys-ordinary-in",
        "name": "Infosys",
        "cik": "0001067491",
        "exchange": "NSE/BSE",
        "symbol": "INFY",
        "kind": "ordinary equity",
        "aliases": ["Infosys Limited", "Infosys Ltd"],
        "verified_on": "2026-10-31",
        "identity_source": "https://www.infosys.com/investors/shareholder-services/faqs.html",
        "issuer_source": "https://www.sec.gov/Archives/edgar/data/1067491/000119312526270520/infy-20260331.htm",
    }
}


def timestamp(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.astimezone(UTC) if result.tzinfo else None
    except ValueError:
        return None


def news_window(published: str | None, instant: datetime) -> str:
    value = timestamp(published)
    if value is None:
        return "unknown-time"
    if value > instant:
        return "future"
    return "recent" if instant - timedelta(hours=24) <= value else "earlier"


def filing_editions(data: dict[str, Any], instrument: str) -> tuple[list[dict[str, Any]], int]:
    identity = ISSUERS[instrument]
    if str(data.get("cik", "")).lstrip("0") != str(identity["cik"]).lstrip("0"):
        raise DomainError("The news response issuer differs from the verified holding identity.")
    filings = data.get("filings")
    if not isinstance(filings, dict) or not isinstance(filings.get("recent"), dict):
        raise DomainError("Issuer filings metadata has an invalid shape.")
    recent = filings["recent"]
    keys = ("accessionNumber", "primaryDocument", "form", "filingDate")
    if any(not isinstance(recent.get(k), list) for k in keys):
        raise DomainError("The issuer submissions response has no valid recent-filings arrays.")
    count = len(recent["accessionNumber"])
    if any(len(recent[k]) != count for k in keys):
        raise DomainError("Issuer filings arrays do not reconcile.")
    accepted = recent.get("acceptanceDateTime", [])
    if not isinstance(accepted, list):
        raise DomainError("Issuer publication timestamps must be a list.")
    rows, rejected = [], 0
    for i in range(min(count, 100)):
        form = recent["form"][i]
        if not isinstance(form, str) or form not in {
            "6-K",
            "6-K/A",
            "20-F",
            "20-F/A",
            "8-K",
            "10-K",
            "10-Q",
        }:
            continue
        accession, document = recent["accessionNumber"][i], recent["primaryDocument"][i]
        published = accepted[i] if i < len(accepted) else None
        if (
            not isinstance(accession, str)
            or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)
            or not isinstance(document, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+\.(htm|html)", document)
            or news_window(published, datetime.now(UTC)) == "future"
        ):
            rejected += 1
            continue
        published_at = timestamp(published)
        filing_date = recent["filingDate"][i]
        if not isinstance(filing_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", filing_date):
            rejected += 1
            continue
        title = f"{identity['name']} · {form} filing · {filing_date}"
        url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(str(identity['cik']))}/"
            f"{accession.replace('-', '')}/{document}"
        )
        rows.append(
            {
                "id": hashlib.sha256((accession + document).encode()).hexdigest(),
                "title": title,
                "url": url,
                "publisher": "SEC EDGAR · issuer filing",
                "published": filing_date,
                "published_at": published_at.isoformat() if published_at else None,
                "available_at": now(),
                "fetched_at": now(),
                "quote": title,
                "summary": "Issuer filing metadata. Open the source for its contents; "
                "no article body is republished.",
                "why": "Direct holding in the same verified issuer. US disclosure context; "
                "no price-move cause is established.",
                "interests": ["diversification", "liquidity", "costs"],
                "exposures": [instrument],
                "mode": "issuer-news",
                "category": "news",
                "rights": "Public EDGAR filing metadata; source attribution retained.",
                "edition": accession,
                "relationship": "direct-issuer",
            }
        )
        if len(rows) == 20:
            break
    return rows, rejected
