"""Faithful synthetic response shapes; no broker request or licensed dataset proof."""

import json

import pytest
from kosh.common import DomainError
from kosh.upstox_daily import normalize_daily


def response(rows: list) -> str:
    return json.dumps({"status": "success", "data": {"candles": rows}})


def test_daily_normalization_identity_calendar_ohlc_and_capture_boundary() -> None:
    raw = response(
        [
            ["2026-01-06T00:00:00+05:30", 100, 110, 90, 105, 1000, 0],
            ["2026-01-05T00:00:00+05:30", 90, 105, 85, 100, 900, 0],
        ]
    )
    result = normalize_daily(
        raw,
        instrument_key="NSE_EQ|INE009A01021",
        sessions=["2026-01-05", "2026-01-06"],
        captured_at="2026-01-07T12:00:00+05:30",
    )
    assert (
        result["csv"] == "date,instrument,open,close\n"
        "2026-01-05,ISIN:INE009A01021,90,100\n2026-01-06,ISIN:INE009A01021,100,105\n"
    )
    assert result["identity"] == {
        "instrument": "ISIN:INE009A01021",
        "venue": "NSE",
        "currency": "INR",
        "timezone": "Asia/Kolkata",
    }
    assert len(result["raw_sha256"]) == 64
    assert result["real_history_accepted"] is False


@pytest.mark.parametrize(
    "bad", ["gap", "duplicate", "ohlc", "timezone", "future", "identity", "action"]
)
def test_daily_refuses_unsupported_or_incoherent_data(bad: str) -> None:
    rows = [["2026-01-05T00:00:00+05:30", 100, 110, 90, 105, 1000, 0]]
    sessions = ["2026-01-05"]
    key = "NSE_EQ|INE009A01021"
    if bad == "gap":
        sessions.append("2026-01-06")
    if bad == "duplicate":
        rows *= 2
    if bad == "ohlc":
        rows[0][2] = 99
    if bad == "timezone":
        rows[0][0] = "2026-01-05T00:00:00Z"
    if bad == "future":
        rows[0][0] = "2026-01-07T00:00:00+05:30"
        sessions = ["2026-01-07"]
    if bad == "identity":
        key = "NYSE|INE009A01021"
    with pytest.raises(DomainError):
        normalize_daily(
            response(rows),
            instrument_key=key,
            sessions=sessions,
            captured_at="2026-01-06T12:00:00+05:30",
            action_affected=bad == "action",
        )
