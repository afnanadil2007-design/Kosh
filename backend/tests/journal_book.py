"""Journal entries on known dates, for tests and previews."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

ENTRIES = [
    (
        "Separating cash",
        "I wrote down what belongs to the reserve before trying a new split.",
        "cash",
    ),
    ("An unanswered question", "What would change my reading of this decision?", "questions"),
    ("A date to check", "The date on a price matters when I compare two of them.", "sources"),
    (
        "Comparing costs",
        "Two examples used different fees. I want to keep the fee next to each result.",
        "costs",
    ),
    (
        "What I noticed",
        "I can leave a goal undecided while I learn how the accounts fit together.",
        "questions",
    ),
    (
        "The first comparison",
        "The rule and holding used the same dates and the same money.",
        "tests",
    ),
]


def seed(client: TestClient) -> None:
    """Two entries a day, the newest on the evening of 18 November 2026 in India."""
    for index, (title, text, tag) in enumerate(ENTRIES):
        written = datetime(2026, 11, 18, 14, tzinfo=UTC) - timedelta(days=index // 2)
        with patch("kosh.companion_service.now", return_value=written.isoformat()):
            client.post(
                "/api/companion/journal",
                json={
                    "title": title,
                    "text": text,
                    "tags": [tag],
                    "request_id": f"{index + 1:032x}",
                },
            ).raise_for_status()
