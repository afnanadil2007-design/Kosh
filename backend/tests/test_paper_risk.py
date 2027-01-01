from dataclasses import replace
from decimal import Decimal as D

from kosh.paper_risk import AccountState, PendingOrder, Policy, Proposal, assess


def state() -> AccountState:
    return AccountState(D(1000), {"A": D(5)}, {"A": D(100)}, {"A": D(1)}, "2026-01-05", D(1500))


def test_sell_needs_held_units_and_does_not_bypass_freshness_or_halt() -> None:
    account = state()
    assert (
        assess(account, Proposal("A", "sell", D(6)), Policy(), [], "2026-01-05").approved is False
    )
    assert (
        assess(account, Proposal("A", "sell", D(5)), Policy(), [], "2026-01-06").approved is False
    )
    assert (
        assess(
            account, Proposal("A", "sell", D(1)), replace(Policy(), halted=True), [], "2026-01-05"
        ).approved
        is False
    )
    assert assess(account, Proposal("A", "sell", D(5)), Policy(), [], "2026-01-05").approved is True


def test_pending_buys_reserve_cash_and_projected_exposure_without_crediting_pending_sales() -> None:
    account = replace(state(), positions={})
    pending = [PendingOrder("A", "buy", D(8), D(100), D(8))]
    assert not assess(account, Proposal("A", "buy", D(3)), Policy(), pending, "2026-01-05").approved
    assert (
        "position_limit"
        in assess(
            account,
            Proposal("A", "buy", D(1)),
            replace(Policy(), max_position_fraction=D(".8")),
            pending,
            "2026-01-05",
        ).reasons
    )
    pending_sell = [PendingOrder("A", "sell", D(3), D(100), D(0))]
    assert not assess(
        state(), Proposal("A", "sell", D(3)), Policy(), pending_sell, "2026-01-05"
    ).approved


def test_unknown_state_units_currency_fees_drawdown_and_notional_refuse() -> None:
    for account in [
        replace(state(), prices={}),
        replace(state(), currency="USD"),
        replace(state(), high_water=D(2000)),
    ]:
        assert not assess(account, Proposal("A", "sell", D(1)), Policy(), [], "2026-01-05").approved
    assert not assess(state(), Proposal("A", "buy", D(".5")), Policy(), [], "2026-01-05").approved
    assert not assess(
        replace(state(), positions={}), Proposal("A", "buy", D(10)), Policy(), [], "2026-01-05"
    ).approved
    assert (
        "order_limit"
        in assess(
            state(),
            Proposal("A", "buy", D(2)),
            replace(Policy(), max_order_notional=D(100)),
            [],
            "2026-01-05",
        ).reasons
    )


def test_position_count_measures_projected_nonzero_holdings_and_pending_buys() -> None:
    account = replace(state(), prices={"A": D(100), "B": D(100)}, steps={"A": D(1), "B": D(1)})
    policy = replace(Policy(), max_open_positions=1)
    buy = Proposal("B", "buy", D(1))
    assert "position_count_limit" in assess(account, buy, policy, [], "2026-01-05").reasons
    # A pending sale does not free its slot before the fill is committed.
    pending_sale = [PendingOrder("A", "sell", D(5), D(100), D(0))]
    assert not assess(account, buy, policy, pending_sale, "2026-01-05").approved
    assert assess(account, Proposal("A", "buy", D(1)), policy, [], "2026-01-05").approved
    assert assess(account, Proposal("A", "sell", D(5)), policy, [], "2026-01-05").approved
    # A committed zero position is not an open position; a pending buy is.
    closed = replace(account, positions={"A": D(0)}, cash=D(1500))
    assert assess(closed, buy, policy, [], "2026-01-05").approved
    pending_buy = [PendingOrder("A", "buy", D(1), D(100), D(0))]
    assert not assess(closed, buy, policy, pending_buy, "2026-01-05").approved
