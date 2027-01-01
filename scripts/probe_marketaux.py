"""Use the same public Infosys admission, cache and transport as the local application."""

import argparse
import asyncio
import json
from datetime import UTC, datetime

from kosh.common import DomainError
from kosh.marketaux import Marketaux, marketaux_view
from kosh.news_budget import ISSUER


async def probe(confirmed: bool) -> None:
    client = Marketaux()
    try:
        articles, rejected = await client.refresh(ISSUER, confirmed=confirmed)
        print(json.dumps({"accepted": len(articles), "rejected": rejected}))
    finally:
        status, _ = marketaux_view()
        print(
            json.dumps(
                {
                    "checked_at": datetime.now(UTC).isoformat(),
                    "requests": client.calls,
                    "http_statuses": client.transport.statuses,
                    "fetched_at": client.fetched_at,
                    "remaining": status.remaining if status else None,
                    "reset_at": status.reset_at if status else None,
                    "next_eligible_at": status.next_eligible_at if status else None,
                }
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-infosys",
        action="store_true",
        required=True,
        help="Allow up to two Free requests sending public Infosys listing identifiers.",
    )
    args = parser.parse_args()
    try:
        asyncio.run(probe(args.confirm_infosys))
    except DomainError as error:
        raise SystemExit(str(error)) from None
