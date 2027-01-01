from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from kosh.common import DomainError
from kosh.contracts import ExperimentInput
from kosh.desk import DeskService
from kosh.lab import Bar, Specification, experiment, risk_ratios, segment, sma, validate
from test_imports import approve_sample


def fixture():
    sessions = []
    day = date(2026, 1, 1)
    while len(sessions) < 70:
        if day.weekday() < 5:
            sessions.append(day.isoformat())
        day += timedelta(days=1)
    prices = [6, 5, 4, 3, 2, 3, 4, 5, 6, 5, 4, 3, 2, 3] * 5
    bars = [
        Bar(d, "KOSH-EQUITY", "1d", str(p), str(p)) for d, p in zip(sessions, prices, strict=True)
    ]
    spec = Specification(
        2,
        3,
        sessions[5],
        sessions[35],
        sessions[-1],
        capital="10000",
        commission_bps="0",
        slippage_bps="0",
    )
    return spec, bars, sessions


def test_prefix_causality_and_next_session_open_hand_fixture() -> None:
    spec, bars, sessions = fixture()
    values = [Decimal(b.close) for b in bars]
    assert sma(values, 3)[:15] == sma(values[:15], 3)
    validate(spec, bars, sessions)
    result = segment(spec, bars, spec.start, sessions[34])
    fills = result["fills"]
    assert fills[0]["signal_date"] == sessions[6]
    assert fills[0]["date"] == sessions[7]
    assert fills[0]["fill_price"] == "5"
    assert fills[0]["quantity"] == "2000"
    curve = result["curve"]
    assert curve[0]["date"] == spec.start
    assert len(curve) == 30
    assert all(f["date"] > f["signal_date"] for f in fills)
    short = segment(spec, bars, spec.start, sessions[6])
    assert short["fills"] == [] and short["dropped_final_signal"] is True


def test_cost_reserve_rounding_friction_and_reproducibility() -> None:
    spec, bars, sessions = fixture()
    costed = replace(spec, commission_bps="10", slippage_bps="5", quantity_step="0.1")
    result = experiment(costed, bars, sessions)
    assert result == experiment(costed, bars, sessions)
    s = result["development"]
    assert s["fills"] and s["fills"][0]["quantity"] == "1997.0"
    fill = s["fills"][0]
    qty = Decimal(fill["quantity"])
    price = Decimal(fill["fill_price"])
    assert qty * price * (1 + Decimal(".001")) <= 10000
    assert all(Decimal(p["cash"]) >= 0 for p in s["curve"])
    assert abs(
        Decimal(s["total_costs"]) - Decimal(s["commission"]) - Decimal(s["slippage"])
    ) <= Decimal(".01")
    assert Decimal(s["slippage"]) > 0
    assert result["held_out"]["curve"][0]["date"] == spec.split
    assert result["development"]["curve"][-1]["date"] < spec.split


def test_later_held_out_prices_cannot_change_development_results() -> None:
    spec, bars, sessions = fixture()
    changed = [
        replace(bar, open="999", close="999") if bar.date >= spec.split else bar for bar in bars
    ]
    original = experiment(spec, bars, sessions)
    future_changed = experiment(spec, changed, sessions)
    assert future_changed["development"] == original["development"]
    assert future_changed["development_reference"] == original["development_reference"]


@pytest.mark.parametrize(
    "bad",
    ["unsorted", "duplicate", "gap", "instrument", "timeframe", "adjustment", "warmup", "window"],
)
def test_invalid_bar_and_manifest_contracts_refuse(bad: str) -> None:
    spec, bars, sessions = fixture()
    if bad == "unsorted":
        bars[10], bars[11] = bars[11], bars[10]
    if bad == "duplicate":
        bars[11] = bars[10]
    if bad == "gap":
        bars.pop(15)
    if bad == "instrument":
        bars[15] = replace(bars[15], instrument="OTHER")
    if bad == "timeframe":
        bars[15] = replace(bars[15], timeframe="1h")
    if bad == "adjustment":
        spec = replace(spec, adjustment_policy="raw-real-prices")
    if bad == "warmup":
        spec = replace(spec, slow=20)
    if bad == "window":
        spec = replace(spec, end="2027-01-01")
    with pytest.raises(DomainError):
        validate(spec, bars, sessions)


def test_rejected_entry_keeps_actual_state_flat() -> None:
    spec, bars, sessions = fixture()
    expensive = [replace(b, open="1000000") for b in bars]
    result = segment(replace(spec, quantity_step="1"), expensive, spec.start, spec.end)
    assert result["fills"] == []
    assert len(result["rejected"]) > 1
    assert result["final"] == "10000.00"


def test_frozen_runs_failures_and_simulation_cannot_change_ledger(service: DeskService) -> None:
    approve_sample(service)
    before = service.desk().portfolio.model_dump_json()
    spec = ExperimentInput(
        fast=10, slow=30, start="2025-10-01", split="2026-04-01", end="2026-10-23"
    )
    frozen = service.freeze(spec)
    assert frozen.status == "frozen" and frozen.result is None
    completed = service.run(frozen.id)
    assert completed.status == "completed"
    assert completed.specification == frozen.specification
    assert service.run(frozen.id) == completed
    assert service.desk().portfolio.model_dump_json() == before
    second = service.freeze(spec)
    assert second.specification.previous_held_out_runs == 1
    invalid = service.freeze(spec.model_copy(update={"fast": 40, "slow": 30}))
    failed = service.run(invalid.id)
    assert failed.status == "failed" and failed.error
    assert len(service.desk().experiments) == 3
    assert service.desk().portfolio.model_dump_json() == before


def test_sharpe_sortino_and_cagr_unavailable_reasons_are_explicit() -> None:
    spec, bars, _ = fixture()
    flat = [replace(b, open="100", close="100") for b in bars]
    result = segment(spec, flat, spec.start, spec.end)
    assert result["sharpe"] is None and result["sortino"] is None
    assert result["ratio_reason"]
    assert result["cagr"] is None and result["cagr_reason"]


def test_sortino_one_negative_observation_uses_all_periods() -> None:
    values = [Decimal(".01")] * 59 + [Decimal("-.01")]
    sharpe, sortino = risk_ratios(values, 2)
    # Mean = .58/60; downside RMS = sqrt(.0001/60), including all 60 periods.
    expected = (Decimal(".58") / 60) / (Decimal(".0001") / 60).sqrt() * Decimal(252).sqrt()
    assert sortino == expected
    assert sharpe is not None
