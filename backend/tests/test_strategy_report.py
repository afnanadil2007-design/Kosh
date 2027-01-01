"""The short report of a test must say exactly what the frozen record says."""

import json
from contextlib import closing
from decimal import Decimal
from itertools import pairwise

import pytest
from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.strategy_dsl import READY, builtins
from kosh.strategy_report import deepest_fall, report, sat_out
from test_companion_assistant import HEADERS, approve, post, sampled


def replay(client: TestClient, rule: str | dict, name: str = "Mine", **changes) -> dict:
    """Confirm a rule, replay it on the made-up sample prices and return the full record."""
    definition = builtins()[rule] if isinstance(rule, str) else rule
    identity = f"rule-{abs(hash(json.dumps(definition)))}-{name}".replace(" ", "-")
    confirmed = post(
        client,
        "/strategies/approve",
        {"name": name, "definition": definition, "request_id": identity},
    )
    assert confirmed.status_code == 200, confirmed.text
    start = "2025-10-09" if rule == "sma_50_200" else "2025-05-21"
    run = post(
        client,
        "/experiments",
        {
            "request_id": f"run-{identity}-{len(changes)}",
            "dataset_id": "sample",
            "strategy_id": confirmed.json()["id"],
            "start": start,
            "end": "2026-10-06",
            "as_of": "2026-10-06",
            "validation_start": "2026-05-07",
            "initial_cash": "100000",
            "target_weights": {"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
            **changes,
        },
    )
    assert run.status_code == 200 and run.json()["status"] == "completed", run.text
    return run.json()


@pytest.fixture
def book(tmp_path):
    client = TestClient(create_app(tmp_path / "book"), headers=HEADERS)
    approve(client, sampled(client))
    return client


def listed(client: TestClient) -> list[dict]:
    return client.get("/api/companion").json()["runs"]


def test_the_list_repeats_the_frozen_figures_under_readable_names(book):
    run = replay(book, "sma_50_200")
    (entry,) = listed(book)
    summary = entry["report"]
    assert (summary["rule_id"], summary["rule"]) == ("sma_50_200", "Slow trend rule")
    assert summary["plain"].startswith("Buy when the 50-day average rises above the 200-day")
    assert summary["synthetic"] is True and summary["prices"] == "Made-up sample prices"
    assert (summary["fee_pct"], summary["gap_pct"]) == ("0.1", "0.05")
    assert [line["name"] for line in summary["lines"]] == [
        "Slow trend rule",
        "Trend rule, 5 and 20 days",
        "Monthly rebalancing",
        "Buy and hold",
    ]
    segments = {**run["result"]["families"], "baseline": run["result"]["baseline"]}
    for line in summary["lines"]:
        frozen = segments[line["line"]]
        assert line["final"] == frozen["final"]
        assert line["costs"] == frozen["total_costs"]
        assert line["trades"] == len(frozen["fills"])
        assert line["return_pct"] == frozen["flow_adjusted_return_pct"]
        assert line["fall"]["pct"] == frozen["max_drawdown_pct"]
        before = next(p for p in reversed(frozen["curve"]) if p["date"] < "2026-05-07")
        growth = Decimal(frozen["curve"][-1]["equity"]) / Decimal(before["equity"]) - 1
        assert abs(Decimal(line["check_return_pct"]) - growth * 100) < Decimal("0.001")


def test_a_repeat_of_the_engines_own_rule_is_listed_once(book):
    replay(book, "sma_cross")
    lines = listed(book)[0]["report"]["lines"]
    assert [line["line"] for line in lines] == ["rules", "rebalance", "baseline"]
    assert lines[0]["name"] == READY["sma_cross"] == "Quick trend rule"


def test_an_own_rule_keeps_the_name_it_was_confirmed_with(book):
    own = builtins()["sma_cross"]
    own["indicators"][0]["period"] = 10
    run = replay(book, own, "Ten and twenty")
    summary = listed(book)[0]["report"]
    assert summary["rule"] == "Ten and twenty"
    assert summary["rule_id"] == run["specification"]["strategy_id"]


def test_the_list_stays_small_and_the_full_test_is_read_by_identity(book):
    run = replay(book, "sma_cross")
    assert len(json.dumps(listed(book))) < 3_000 < 500_000 < len(json.dumps(run))
    path = "/api/companion/experiments/"
    assert book.get(path + run["id"]).json() == run
    refused = book.get(path + "from-another-book")
    assert refused.status_code == 422 and "not in this book" in refused.text


def test_a_result_no_longer_understood_does_not_stop_the_book_from_opening(book, tmp_path):
    with closing(book.app.state.service.store.connect()) as db:
        db.execute(
            "INSERT INTO companion_runs VALUES('old','old','2025-01-01','completed',?,?,NULL)",
            ("{}", '{"families": {}}'),
        )
        db.commit()
    (entry,) = listed(book)
    assert (entry["id"], entry["status"], entry["report"]) == ("old", "completed", None)


def segment(*indexes: str, **rest) -> dict:
    curve = [
        {"date": f"2026-01-{number:02}", "flow_adjusted_index": index}
        for number, index in enumerate(indexes, 1)
    ]
    return {"curve": curve, "max_drawdown_pct": "20.0000", **rest}


@pytest.mark.parametrize(
    ("indexes", "high", "low"),
    [
        # The later, deeper fall wins over the first one, and a second equal high is the start.
        (("100", "95", "120", "120", "96", "110"), "2026-01-04", "2026-01-05"),
        # Falling from the first day is measured from the starting money.
        (("90", "80", "85"), "2026-01-01", "2026-01-02"),
        # A line that never falls has no such days.
        (("100", "101", "102"), None, None),
    ],
)
def test_deepest_fall_names_its_high_and_its_low(indexes, high, low):
    fall = deepest_fall(segment(*indexes))
    assert (fall.high, fall.low) == (high, low)


def test_deepest_fall_agrees_with_the_engine(book):
    run = replay(book, "sma_cross")
    for part in (*run["result"]["families"].values(), run["result"]["baseline"]):
        fall = deepest_fall(part)
        index = {p["date"]: Decimal(p["flow_adjusted_index"]) for p in part["curve"]}
        measured = (1 - index[fall.low] / index[fall.high]) * 100
        assert abs(measured - Decimal(part["max_drawdown_pct"])) < Decimal("0.0001")


def test_days_out_and_days_in_add_up_to_all_of_buy_and_hold(book):
    run = replay(book, "sma_cross")
    spec, result = run["specification"], run["result"]
    out = sat_out(spec, result, "rules")
    assert out.of_days == 359 and 0 < out.days < 359
    close = {
        (b["instrument"], b["date"]): Decimal(b["close"]) for b in spec["dataset_snapshot"]["bars"]
    }
    holding, ours = result["baseline"]["curve"], result["families"]["rules"]["curve"]
    inside = Decimal(0)
    for number, (before, after) in enumerate(pairwise(ours)):
        for asset, units in holding[number]["positions"].items():
            if Decimal(before["positions"][asset]) or Decimal(after["positions"][asset]):
                move = close[asset, after["date"]] - close[asset, before["date"]]
                inside += Decimal(units) * move
    whole = Decimal(holding[-1]["equity"]) - Decimal(holding[0]["equity"])
    assert inside + Decimal(out.holding_change) == whole


def test_rebalancing_is_never_out_of_the_market(book):
    run = replay(book, "sma_cross")
    out = sat_out(run["specification"], run["result"], "rebalance")
    assert (out.days, out.holding_change) == (0, "0.00")


def test_a_test_without_a_chosen_rule_names_the_engines_own(book):
    run = replay(book, "sma_cross")
    plain = {**run["specification"], "strategy": None, "fast": 10, "slow": 30}
    result = {**run["result"], "families": {**run["result"]["families"]}}
    del result["families"]["rules"]
    summary = report(plain, result)
    assert summary.rule == "Trend rule, 10 and 30 days" and summary.rule_id is None
    assert [line.line for line in summary.lines] == ["sma", "rebalance", "baseline"]
