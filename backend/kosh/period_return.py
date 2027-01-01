"""Time-weighted return for explicitly confirmed, constant-unit INR closes."""

from decimal import Decimal
from fractions import Fraction

from kosh.api_types import Contract
from kosh.common import decimal, money, today
from kosh.sources import Observation


class ReturnPeriod(Contract):
    start: str
    end: str
    opening: str
    closing: str
    net_flow: str
    gain: str
    return_pct: str
    subperiods: int


def measure_closes(records: list[Observation]) -> ReturnPeriod | None:
    """The caller must confirm completeness and post-flow closes before use.

    Only transfers may change cash. Unit counts stay fixed. Each external
    flow must have a full closing valuation on that date. No interpolation.
    """
    if not 2 <= len(records) <= 5000:
        return None
    dates: dict[str, dict[str, tuple[Decimal, Decimal]]] = {}
    balances: dict[str, Decimal] = {}
    transfers: dict[str, Decimal] = {}
    batches = set()
    identities = set()
    as_of = today().isoformat()
    for row in records:
        source = row.provenance
        batches.add((source.import_batch, source.account_id, source.source_hash))
        stamp = source.effective_at
        if (
            row.currency != "INR"
            or len(stamp) != 10
            or stamp > as_of
            or not source.original_id
            or source.original_id in identities
            or len(batches) != 1
        ):
            return None
        identities.add(source.original_id)
        assets = dates.setdefault(stamp, {})
        if row.kind == "holding" and row.instrument and row.price and row.quantity:
            if row.instrument in assets:
                return None
            units, price = decimal(row.quantity), decimal(row.price)
            if min(units, price) <= 0:
                return None
            value = units * price
            if value > 10**12 or value != Decimal(money(value)):
                return None
            assets[row.instrument] = (units, value)
        elif row.kind in {"cash", "deposit", "withdrawal"} and row.amount:
            amount = decimal(row.amount)
            if amount < 0 or amount != Decimal(money(amount)):
                return None
            if row.kind == "cash":
                if stamp in balances:
                    return None
                balances[stamp] = amount
            else:
                delta = amount if row.kind == "deposit" else -amount
                transfers[stamp] = transfers.get(stamp, Decimal(0)) + delta
        else:
            return None
    timeline = sorted(dates)
    start, end = timeline[0], timeline[-1]
    if start == end or dates.keys() != balances.keys() or start in transfers or not dates[start]:
        return None
    units_by_id = {key: value[0] for key, value in dates[start].items()}
    opening = Decimal(0)
    base_paise = 0
    factor = Fraction(1)
    cash = balances[start]
    for stamp in timeline:
        assets = dates[stamp]
        if {key: value[0] for key, value in assets.items()} != units_by_id:
            return None
        flow = transfers.get(stamp, Decimal(0))
        if cash + flow != balances[stamp]:
            return None
        cash = balances[stamp]
        closing = cash + sum(value for _, value in assets.values())
        if not 0 < closing <= 10**12:
            return None
        if stamp == start:
            opening = closing
            base_paise = int(closing * 100)
            continue
        # Link exact pre-transfer closes only at cash flows and the endpoint.
        through_close = factor * Fraction(int((closing - flow) * 100), base_paise)
        if through_close > 10**10:
            return None
        if flow or stamp == end:
            factor = through_close
            base_paise = int(closing * 100)
    net = sum(transfers.values(), Decimal(0))
    basis_points = round((factor - 1) * 10000)  # Exact half-even, once for the period.
    return ReturnPeriod(
        start=start,
        end=end,
        opening=money(opening),
        closing=money(closing),
        net_flow=money(net),
        gain=money(closing - opening - net),
        return_pct=money(Decimal(basis_points) / 100),
        subperiods=len(timeline) - 1,
    )
