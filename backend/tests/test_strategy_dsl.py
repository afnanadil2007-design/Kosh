from dataclasses import replace
from decimal import Decimal

import pytest
from kosh.common import DomainError
from kosh.portfolio_lab import PortfolioSpec, PriceBar, run_comparison, synthetic_dataset
from kosh.portfolio_metrics import return_metrics
from kosh.strategy_dsl import StrategyDefinition, builtins, indicator_series, resolve


def test_rule_provider_contract_and_unknown_negation() -> None:
    for key, payload in builtins().items():
        rule = StrategyDefinition.from_dict(payload)
        assert rule == StrategyDefinition.from_dict(builtins()[key])
        assert rule.warmup >= 2
        assert rule.describe()
    payload = builtins()["sma_cross"]
    payload["entry"] = {"operator": "not", "conditions": [payload["entry"]]}
    rule = StrategyDefinition.from_dict(payload)
    assert resolve(rule.entry, {"fast": [None], "slow": [None]}, [Decimal(1)], 0) is None


@pytest.mark.parametrize("mutation", ["reference", "unused", "same", "timeframe", "code", "period"])
def test_rule_rejects_incoherent_or_executable_input(mutation: str) -> None:
    payload = builtins()["sma_cross"]
    if mutation == "reference":
        payload["indicators"][0]["name"] = "undeclared"
    elif mutation == "unused":
        payload["indicators"].append({"name": "unused", "kind": "ema", "period": 4})
    elif mutation == "same":
        payload["exit"] = payload["entry"]
    elif mutation == "timeframe":
        payload["timeframe"] = "1h"
    elif mutation == "code":
        payload["python"] = "raise SystemExit()"
    else:
        payload["indicators"][0]["period"] = True
    with pytest.raises(DomainError):
        StrategyDefinition.from_dict(payload)


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("sma", [None, None, "2", "3", "4"]),
        ("ema", [None, None, "2", "3.0", "4.00"]),
        ("rsi", [None, None, None, "100", "100"]),
        ("highest", [None, None, "3", "4", "5"]),
        ("lowest", [None, None, "1", "2", "3"]),
    ],
)
def test_indicator_known_values_and_future_causality(kind: str, expected: list[str | None]) -> None:
    values = [Decimal(v) for v in [1, 2, 3, 4, 5]]
    result = indicator_series(kind, values, 3)
    assert result == [None if v is None else Decimal(v) for v in expected]
    assert indicator_series(kind, values + [Decimal(9999)], 3)[:5] == result


def test_dsl_drives_existing_next_open_accounting() -> None:
    data = synthetic_dataset(["A"])
    sessions = data.sessions[:12]
    closes = [5, 4, 3, 2, 1, 2, 4, 5, 6, 3, 2, 1]
    data = replace(
        data,
        sessions=sessions,
        bars=tuple(
            PriceBar(s, "A", str(v + 1), str(v)) for s, v in zip(sessions, closes, strict=True)
        ),
    )
    payload = builtins()["sma_cross"]
    payload["indicators"][0]["period"] = 2
    payload["indicators"][1]["period"] = 3
    spec = PortfolioSpec(
        sessions[5],
        sessions[-1],
        "1000",
        {},
        {"A": "1"},
        fast=2,
        slow=3,
        commission_bps="0",
        slippage_bps="0",
        strategy=payload,
    )
    result = run_comparison(spec, data)
    rule = result["families"]["rules"]
    assert rule["fills"][0]["signal_date"] == sessions[6]
    assert rule["fills"][0]["date"] == sessions[7]
    assert rule["fills"][0]["fill_price"] == "6"
    future = replace(
        data, bars=tuple(replace(b, close="999") if b.date > sessions[8] else b for b in data.bars)
    )
    assert run_comparison(spec, future)["families"]["rules"]["curve"][:4] == rule["curve"][:4]
    assert result["specification"]["strategy"] == payload


def test_sortino_uses_all_periods_in_downside_denominator() -> None:
    # Mean .025; downside squared sum .0125 / ALL FOUR periods, not two losses minus one.
    metrics = return_metrics([Decimal(".10"), Decimal("-.05"), Decimal(".15"), Decimal("-.10")])
    assert abs(
        Decimal(metrics["downside_deviation"]) - Decimal("0.05590169943749474241022934172")
    ) < Decimal("1e-25")
    assert metrics["target_daily_return"] == "0"
    assert return_metrics([Decimal(".1"), Decimal(".2")])["sortino"] is None
    assert return_metrics([])["sortino"] is None


def test_validation_segments_and_as_of_refuse_future_available_data() -> None:
    dataset = synthetic_dataset(["A"])
    spec = PortfolioSpec(
        dataset.sessions[30],
        dataset.sessions[80],
        "1000",
        {},
        {"A": "1"},
        validation_start=dataset.sessions[60],
        as_of=dataset.sessions[80],
    )
    result = run_comparison(spec, dataset)
    segments = result["baseline"]["evaluation_segments"]
    assert segments["development"]["observations"] == 30
    assert segments["validation"]["observations"] == 21
    assert segments["validation"]["status"] == "disclosed_regression_segment"
    with pytest.raises(DomainError):
        run_comparison(replace(spec, as_of=dataset.sessions[70]), dataset)
    late = replace(
        dataset,
        bars=tuple(
            replace(b, available_at="2027-01-01T00:00:00Z") if b.date == dataset.sessions[50] else b
            for b in dataset.bars
        ),
    )
    with pytest.raises(DomainError):
        run_comparison(spec, late)


def test_delayed_warmup_record_cannot_inform_a_prior_signal() -> None:
    dataset = synthetic_dataset(["A"])
    spec = PortfolioSpec(dataset.sessions[30], dataset.sessions[80], "1000", {}, {"A": "1"})
    late = replace(
        dataset,
        bars=tuple(
            replace(b, available_at="2027-01-01T00:00:00Z") if b.date == dataset.sessions[20] else b
            for b in dataset.bars
        ),
    )
    with pytest.raises(DomainError):
        run_comparison(spec, late)


def test_same_session_information_after_decision_close_is_unavailable() -> None:
    dataset = synthetic_dataset(["A"])
    spec = PortfolioSpec(dataset.sessions[30], dataset.sessions[80], "1000", {}, {"A": "1"})
    late = replace(
        dataset,
        bars=tuple(
            replace(b, available_at=b.date + "T23:59:00+05:30")
            if b.date == dataset.sessions[40]
            else b
            for b in dataset.bars
        ),
    )
    with pytest.raises(DomainError):
        run_comparison(spec, late)


def test_reference_baseline_provider_50_200_and_long_indicator_bound() -> None:
    baseline = StrategyDefinition.from_dict(builtins()["sma_50_200"])
    assert [(i.kind, i.period) for i in baseline.indicators] == [("sma", 50), ("sma", 200)]
    assert baseline.warmup == 201
    values = [Decimal(n) for n in range(1, 5201)]
    assert indicator_series("sma", values, 5000)[4999:5002] == [
        Decimal("2500.5"),
        Decimal("2501.5"),
        Decimal("2502.5"),
    ]
    assert indicator_series("highest", values, 5000)[4999:5002] == [
        Decimal(5000),
        Decimal(5001),
        Decimal(5002),
    ]
    assert indicator_series("lowest", values, 5000)[4999:5002] == [
        Decimal(1),
        Decimal(2),
        Decimal(3),
    ]


def test_a_rule_is_explained_in_the_words_it_will_run_with():
    ready = StrategyDefinition.from_dict(builtins()["sma_cross"])
    assert ready.explain() == (
        "Buy when the 5-day average rises above the 20-day average. "
        "Sell when the 5-day average falls below the 20-day average."
    )

    def side(kind, reference=None, value=None):
        return {"kind": kind, **({"value": value} if value else {"reference": reference})}

    nested = {
        **builtins()["sma_cross"],
        "indicators": [
            {"name": "strength", "kind": "rsi", "period": 14},
            {"name": "high", "kind": "highest", "period": 20},
            {"name": "trend", "kind": "ema", "period": 50},
        ],
        "entry": {
            "operator": "and",
            "conditions": [
                {
                    "operator": "less_or_equal",
                    "left": side("indicator", "strength"),
                    "right": side("constant", value="30"),
                },
                {
                    "operator": "or",
                    "conditions": [
                        {
                            "operator": "greater_than",
                            "left": side("price", "close"),
                            "right": side("indicator", "trend"),
                        },
                        {
                            "operator": "greater_or_equal",
                            "left": side("price", "close"),
                            "right": side("indicator", "high"),
                        },
                    ],
                },
            ],
        },
        "exit": {
            "operator": "not",
            "conditions": [
                {
                    "operator": "less_than",
                    "left": side("indicator", "strength"),
                    "right": side("constant", value="70"),
                }
            ],
        },
    }
    assert StrategyDefinition.from_dict(nested).explain() == (
        "Buy when the 14-day RSI is at or below 30 and (the closing price is above the 50-day "
        "exponential average or the closing price is at or above the 20-day highest close). "
        "Sell when it is not true that the 14-day RSI is below 70."
    )
