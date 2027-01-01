"""The day in India decides what is left to pay, whatever the clock or the length of a month."""

from datetime import UTC, datetime

import fixed_day
import pytest
from conversation import BOOKS, Chat, words
from fastapi.testclient import TestClient
from kosh import common
from kosh.goals import calculate_goal
from kosh.main import create_app
from test_companion_assistant import HEADERS


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        ("2026-12-27T18:29:59+00:00", "2026-12-27"),  # one second before midnight in India
        ("2026-12-27T18:30:00+00:00", "2026-12-28"),
        ("2026-12-31T18:30:00+00:00", "2027-01-01"),
        ("2028-02-28T18:30:00+00:00", "2028-02-29"),
    ],
)
def test_the_day_changes_at_midnight_in_india(monkeypatch, moment, expected):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(moment).astimezone(tz or UTC)

    monkeypatch.setattr(common, "datetime", Clock)
    assert common.today().isoformat() == expected


@pytest.mark.parametrize(
    ("as_of", "target_date", "months"),
    [
        ("2026-12-26", "2034-10-27", 94),
        ("2026-12-27", "2034-10-27", 94),  # the payment due today still counts
        ("2026-12-28", "2034-10-27", 93),
        ("2027-01-27", "2034-10-27", 93),
        ("2027-01-28", "2034-10-27", 92),
        ("2026-12-31", "2027-02-28", 2),  # February has no 31st, so its last day is a whole month
        ("2027-01-31", "2028-02-29", 13),
        ("2027-01-31", "2028-02-28", 12),
    ],
)
def test_only_whole_months_left_are_paid_for(as_of, target_date, months):
    found = calculate_goal(
        target="2500000",
        target_date=target_date,
        monthly="15000",
        annual_return="0",
        inflation="0",
        as_of=as_of,
        current="180000",
    )
    assert found["months"] == str(months)
    assert common.decimal(found["scenario_value"]) == 180000 + 15000 * months


def test_the_same_question_a_day_later_has_one_payment_fewer(tmp_path, monkeypatch):
    """The application follows the real day. Only tests and evaluations hold it still."""
    told = {}
    for day in ("2026-12-27", "2026-12-28"):
        undo = fixed_day.hold(common.day(day))
        try:
            with TestClient(create_app(tmp_path / day), headers=HEADERS) as client:
                BOOKS["regular"](client)
                told[day] = words(Chat(client).ask("How is my goal going?"))
        finally:
            undo()
    assert "₹15,90,000" in told["2026-12-27"] and "₹9,10,000 short" in told["2026-12-27"]
    assert "₹15,75,000" in told["2026-12-28"] and "₹9,25,000 short" in told["2026-12-28"]
