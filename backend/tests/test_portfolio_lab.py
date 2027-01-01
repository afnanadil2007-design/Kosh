import json
import random
from dataclasses import asdict, replace
from decimal import Decimal

import pytest
from kosh.common import DomainError
from kosh.portfolio_lab import (
    Cashflow,
    Dataset,
    PortfolioSpec,
    PriceBar,
    load_price_csv,
    run_comparison,
    synthetic_dataset,
)


def flat_fixture() -> tuple[PortfolioSpec, Dataset]:
    original = synthetic_dataset(["A", "B"])
    sessions = original.sessions[:80]
    bars = tuple(PriceBar(s, a, p, p) for s in sessions for a, p in [("A", "100"), ("B", "50")])
    dataset = replace(original, sessions=sessions, bars=bars)
    spec = PortfolioSpec(
        start=sessions[5],
        end=sessions[-1],
        initial_cash="1000",
        initial_positions={"A": "0", "B": "0"},
        target_weights={"A": "0.5", "B": "0.5"},
        fast=2,
        slow=3,
        commission_bps="0",
        slippage_bps="0",
        goal_id="education-v1",
    )
    return spec, dataset


def test_hand_calculated_identical_resources_two_families_and_baseline() -> None:
    spec, dataset = flat_fixture()
    result = run_comparison(spec, dataset)
    assert set(result["families"]) == {"sma", "rebalance"}
    rebalanced = result["families"]["rebalance"]
    baseline = result["baseline"]
    assert rebalanced["fills"][0]["quantity"] == "5"
    assert rebalanced["fills"][1]["quantity"] == "10"
    assert rebalanced["curve"][0]["cash"] == "0.00"
    assert baseline["final"] == rebalanced["final"]
    assert rebalanced["final"] == "1000.00"
    assert rebalanced["total_costs"] == "0.00"
    assert rebalanced["flow_adjusted_return_pct"] == "0.0000"
    for run in [*result["families"].values(), baseline]:
        assert run["initial"] == "1000.00"
        assert run["final"] == "1000.00"
        assert run["max_drawdown_pct"] == "0.0000"
        assert all(f["signal_date"] < f["date"] for f in run["fills"])
    assert result["specification"]["goal_id"] == "education-v1"
    assert result["dataset"]["synthetic"] is True


def test_independent_fee_and_external_flow_arithmetic() -> None:
    spec, dataset = flat_fixture()
    spec = replace(
        spec,
        initial_positions={"A": "0"},
        target_weights={"A": "1"},
        commission_bps="100",
        cashflows=(Cashflow(dataset.sessions[15], "100"),),
    )
    run = run_comparison(spec, dataset)["baseline"]
    # INR1,000 buys nine INR100 shares, fee INR9, leaving INR91.
    # A later INR100 deposit adds resources, not investment return.
    assert run["fills"][0]["quantity"] == "9"
    assert run["commission"] == "9.00"
    assert run["final"] == "1091.00"
    assert run["external_flows"] == "100.00"
    assert run["net_change_excluding_flows"] == "-9.00"
    assert run["flow_adjusted_return_pct"] == "-0.9000"


def test_reference_crossover_uses_previous_close_then_next_open() -> None:
    spec, dataset = flat_fixture()
    prices = [6, 5, 4, 3, 2, 3, 4, 5, 6, 5, 4, 3, 2, 3] * 6
    bars = tuple(
        PriceBar(s, "A", str(p), str(p)) for s, p in zip(dataset.sessions, prices, strict=False)
    )
    dataset = replace(dataset, bars=bars)
    spec = replace(
        spec, initial_cash="10000", initial_positions={"A": "0"}, target_weights={"A": "1"}
    )
    run = run_comparison(spec, dataset)["families"]["sma"]
    assert run["fills"][0]["signal_date"] == dataset.sessions[6]
    assert run["fills"][0]["date"] == dataset.sessions[7]
    assert run["fills"][0]["fill_price"] == "5"
    assert run["fills"][0]["quantity"] == "2000"


@pytest.mark.parametrize("seed", [1, 42, 2026])
def test_cash_conservation_no_margin_determinism_and_untouched_inputs(seed: int) -> None:
    spec, dataset = flat_fixture()
    generator = random.Random(seed)
    bars = tuple(
        replace(b, open=str(generator.randint(20, 200)), close=str(generator.randint(20, 200)))
        for b in dataset.bars
    )
    dataset = replace(dataset, bars=bars)
    spec = replace(
        spec,
        initial_cash="10000",
        initial_positions={"A": "2", "B": "3"},
        commission_bps="10",
        slippage_bps="5",
        cashflows=(Cashflow(dataset.sessions[20], "1234"),),
    )
    frozen = json.dumps([asdict(spec), asdict(dataset)], sort_keys=True)
    result = run_comparison(spec, dataset)
    assert result == run_comparison(spec, dataset)
    assert frozen == json.dumps([asdict(spec), asdict(dataset)], sort_keys=True)
    marks = {(b.date, b.instrument): Decimal(b.close) for b in dataset.bars}
    for run in [*result["families"].values(), result["baseline"]]:
        cash = Decimal(spec.initial_cash)
        positions = {a: Decimal(q) for a, q in spec.initial_positions.items()}
        for row in run["curve"]:
            cash += Decimal(row["external_flow"])
            for fill in row["orders"]:
                units, price, fee = (
                    Decimal(fill[k]) for k in ("quantity", "fill_price", "commission")
                )
                # Fees displayed in paise can differ from exact engine fees by <= half a paisa.
                if fill["side"] == "purchase":
                    cash -= units * price + fee
                    positions[fill["instrument"]] += units
                else:
                    cash += units * price - fee
                    positions[fill["instrument"]] -= units
            assert Decimal(row["cash"]) >= 0
            assert abs(Decimal(row["cash"]) - cash) <= Decimal(".01") * (len(run["fills"]) + 1)
            assert all(Decimal(q) >= 0 and Decimal(q) % 1 == 0 for q in row["positions"].values())
            assert positions == {a: Decimal(q) for a, q in row["positions"].items()}
            marked = Decimal(row["cash"]) + sum(
                q * marks[row["date"], a] for a, q in positions.items()
            )
            assert abs(marked - Decimal(row["equity"])) <= Decimal(".01")


def test_future_prices_cannot_change_preceding_orders_or_marks() -> None:
    dataset = synthetic_dataset(["A", "B"])
    spec = PortfolioSpec(
        dataset.sessions[25],
        dataset.sessions[120],
        "10000",
        {"A": "10", "B": "5"},
        {"A": ".5", "B": ".5"},
    )
    cutoff = dataset.sessions[80]
    changed = replace(
        dataset,
        bars=tuple(
            replace(b, open="99999", close="99999") if b.date > cutoff else b for b in dataset.bars
        ),
    )
    before, after = run_comparison(spec, dataset), run_comparison(spec, changed)
    for family in ["sma", "rebalance", "baseline"]:
        a = before["baseline"] if family == "baseline" else before["families"][family]
        b = after["baseline"] if family == "baseline" else after["families"][family]
        assert [r for r in a["curve"] if r["date"] <= cutoff] == [
            r for r in b["curve"] if r["date"] <= cutoff
        ]


@pytest.mark.parametrize(
    "bad", ["gap", "offcalendar", "duplicate", "fx", "actions", "units", "weights", "withdrawal"]
)
def test_coverage_actions_currency_and_resources_fail_explicitly(bad: str) -> None:
    spec, dataset = flat_fixture()
    if bad == "gap":
        dataset = replace(dataset, bars=dataset.bars[:25] + dataset.bars[26:])
    if bad == "offcalendar":
        dataset = replace(
            dataset, bars=(replace(dataset.bars[0], date="2024-12-31"), *dataset.bars[1:])
        )
    if bad == "duplicate":
        dataset = replace(dataset, bars=(dataset.bars[0], *dataset.bars))
    if bad == "fx":
        dataset = replace(dataset, currency="USD")
    if bad == "actions":
        dataset = replace(dataset, synthetic=False, adjustment="split-adjusted")
    if bad == "units":
        spec = replace(spec, initial_positions={"A": ".5"})
    if bad == "weights":
        spec = replace(spec, target_weights={"A": ".8", "B": ".8"})
    if bad == "withdrawal":
        spec = replace(spec, cashflows=(Cashflow(spec.start, "-1001"),))
    with pytest.raises(DomainError):
        run_comparison(spec, dataset)


def test_daily_csv_contract_hash_and_license_provenance() -> None:
    _, dataset = flat_fixture()
    text = "date,instrument,open,close\n" + "\n".join(
        f"{b.date},{b.instrument},{b.open},{b.close}" for b in dataset.bars
    )
    manifest = asdict(dataset)
    manifest["sessions"] = list(dataset.sessions)
    loaded = load_price_csv(text, manifest)
    assert loaded == dataset
    real = dict(
        manifest,
        synthetic=False,
        adjustment="unadjusted-actions-attested-none",
        actions_complete=True,
        license="User attests private research permission",
    )
    assert load_price_csv(text, real).synthetic is False
    for changed in [
        dict(real, license=""),
        dict(real, actions_complete=False),
        dict(real, currency="USD"),
        dict(real, sessions=[]),
        dict(real, adjustment="dividend-adjusted"),
    ]:
        with pytest.raises(DomainError):
            load_price_csv(text, changed)
    with pytest.raises(DomainError):
        load_price_csv(text.replace("date,instrument,open,close", "symbol,price"), manifest)


@pytest.mark.parametrize("captured", ["not-a-date", "2026-10-27", "2024-01-01T00:00:00Z"])
def test_import_refuses_invalid_or_pre_economic_capture_time(captured: str) -> None:
    spec, dataset = flat_fixture()
    manifest = {**asdict(dataset), "sessions": list(dataset.sessions), "captured_at": captured}
    text = "date,instrument,open,close\n" + "".join(
        f"{b.date},{b.instrument},{b.open},{b.close}\n" for b in dataset.bars
    )
    with pytest.raises(DomainError):
        load_price_csv(text, manifest)


def test_frozen_research_records_cost_stress_drawdown_exposure_and_benchmark():
    spec, dataset = flat_fixture()
    spec = replace(spec, validation_start=dataset.sessions[45])
    result = run_comparison(spec, dataset)
    baseline = result["baseline"]
    assert all(point["next_rule"] == "" for point in baseline["curve"])
    assert all(point["drawdown_pct"] == "0.0000" for point in baseline["curve"])
    assert baseline["turnover_pct"] == "100.0000"
    assert baseline["mean_exposure_pct"] == "100.0000"
    evidence = result["evidence_quality"]
    assert evidence["version"] == 1
    assert evidence["coverage"]["valued_sessions"] == 75
    assert evidence["validation"]["sessions"] == 35
    assert evidence["holdout"] == "disclosed_synthetic"
    stress = evidence["cost_sensitivity"]
    assert stress["commission_bps"] == stress["slippage_bps"] == "5"
    assert Decimal(stress["families"]["baseline"]["final"]) < Decimal(baseline["final"])
    assert len(result["result_hash"]) == 64
    assert run_comparison(spec, dataset)["result_hash"] == result["result_hash"]


def test_cost_stress_outside_supported_bounds_keeps_primary_result():
    spec, dataset = flat_fixture()
    result = run_comparison(replace(spec, commission_bps="100"), dataset)
    assert result["evidence_quality"]["cost_sensitivity"]["status"] == "outside_cost_limits"
    assert "families" not in result["evidence_quality"]["cost_sensitivity"]
