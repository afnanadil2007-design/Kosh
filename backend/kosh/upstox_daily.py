"""Offline normalizer for documented Upstox V3 days/1 response data.

No token, client, network or rights assertion. Caller retains original JSON/calendar and
reviews terms, identity and action evidence before the canonical dataset can be accepted.
See docs/integration-1/SOURCES.md. Fixtures do not prove a real provider connection.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from kosh.common import DomainError, day, decimal


def normalize_daily(
    raw: str,
    *,
    instrument_key: str,
    sessions: list[str],
    captured_at: str,
    action_affected: bool = False,
) -> dict[str, Any]:
    if (
        not isinstance(raw, str)
        or not isinstance(instrument_key, str)
        or not isinstance(captured_at, str)
        or not isinstance(sessions, list)
        or not all(isinstance(s, str) for s in sessions)
    ):
        raise DomainError(
            "Supply textual source identity/capture time and a list of session dates."
        )
    if len(raw.encode()) > 4_000_000 or not re.fullmatch(
        r"NSE_EQ\|IN[A-Z0-9]{9}[0-9]", instrument_key
    ):
        raise DomainError("Supply at most 4 MB of daily data and an exact NSE equity/ETF ISIN key.")
    if action_affected:
        raise DomainError(
            "Split/dividend-affected windows are unsupported; choose an unaffected window."
        )
    if not sessions or len(sessions) > 10000 or sessions != sorted(set(sessions)):
        raise DomainError("Supply a complete ordered unique NSE session calendar.")
    for session in sessions:
        day(session)
    try:
        captured = datetime.fromisoformat(captured_at)
        if captured.tzinfo is None:
            raise ValueError
        payload = json.loads(raw, parse_float=Decimal, parse_int=Decimal)
        rows = payload["data"]["candles"]
        if payload["status"] != "success" or not isinstance(rows, list) or len(rows) > 20000:
            raise ValueError
        bars = {}
        for row in rows:
            if not isinstance(row, list) or len(row) != 7:
                raise ValueError
            timestamp = datetime.fromisoformat(row[0])
            if (
                timestamp.utcoffset() != timedelta(hours=5, minutes=30)
                or timestamp.time().isoformat() != "00:00:00"
            ):
                raise ValueError
            session = timestamp.date().isoformat()
            # A midnight bar label is not the daily close's information availability.
            available = timestamp.replace(hour=15, minute=30)
            if available > captured or session in bars or session not in sessions:
                raise ValueError
            opening, high, low, close, volume, interest = [decimal(str(v)) for v in row[1:]]
            if (
                not 0 < low <= min(opening, close) <= max(opening, close) <= high
                or volume < 0
                or interest != 0
            ):
                raise ValueError
            bars[session] = (opening, close)
        if set(bars) != set(sessions):
            raise ValueError
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise DomainError(
            "Invalid daily response: inspect OHLC, timezone, duplicates, "
            "capture time and calendar gaps."
        ) from exc
    isin = instrument_key.split("|")[1]
    text = "date,instrument,open,close\n" + "".join(
        f"{s},ISIN:{isin},{bars[s][0]},{bars[s][1]}\n" for s in sessions
    )
    return {
        "csv": text,
        "raw_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "identity": {
            "instrument": f"ISIN:{isin}",
            "venue": "NSE",
            "currency": "INR",
            "timezone": "Asia/Kolkata",
        },
        "captured_at": captured_at,
        "real_history_accepted": False,
        "limitations": [
            "No action-adjustment or total-return claim.",
            "Usage rights and calendar source require independent acceptance.",
            "Volume is checked but not used to claim liquidity or impact.",
        ],
    }
