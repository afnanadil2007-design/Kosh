from dataclasses import replace

import pytest
from kosh.common import DomainError
from kosh.downside import (
    CONTRACT_HASH,
    basket_observations,
    evaluate_downside,
    pinball,
    purged_split,
    quantile,
    risk_report,
    train_model,
)
from kosh.portfolio_lab import PriceBar, synthetic_dataset


def test_hand_quantiles_pinball_and_joint_portfolio_target() -> None:
    assert quantile([0, 10], 0.1) == 1
    assert pinball(-0.10, -0.05, 0.1) == pytest.approx(0.045)
    assert pinball(0.10, -0.05, 0.1) == pytest.approx(0.015)
    original = synthetic_dataset(["A", "B"])
    sessions = original.sessions[:40]
    # Perfectly offsetting same-session returns: portfolio return is zero even
    # though each asset has non-zero downside. This is not a sum of quantiles.
    a = b = 100.0
    bars = []
    for index, session in enumerate(sessions):
        ret = 0.1 if index % 2 else -0.1
        a *= 1 + ret
        b *= 1 - ret
        bars.extend(
            [
                PriceBar(session, "A", f"{a:.8f}", f"{a:.8f}"),
                PriceBar(session, "B", f"{b:.8f}", f"{b:.8f}"),
            ]
        )
    dataset = replace(original, sessions=sessions, bars=tuple(bars))
    observations = basket_observations(dataset, {"A": ".5", "B": ".5"})
    assert max(abs(o.target) for o in observations) < 1e-8


def test_purged_chronological_split_and_feature_causality() -> None:
    dataset = synthetic_dataset(["A", "B"])
    observations = basket_observations(dataset, {"A": ".6", "B": ".4"})
    train, development, final = purged_split(observations, len(dataset.sessions))
    assert train[-1].target_end < development[0].origin
    assert development[-1].target_end < final[0].origin
    cutoff = dataset.sessions[250]
    changed = replace(
        dataset,
        bars=tuple(replace(b, close="999999") if b.date > cutoff else b for b in dataset.bars),
    )
    future = basket_observations(changed, {"A": ".6", "B": ".4"})
    assert [(o.date, o.features) for o in observations if o.date <= cutoff] == [
        (o.date, o.features) for o in future if o.date <= cutoff
    ]
    assert [o for o in observations if o.target_end <= 250] == [
        o for o in future if o.target_end <= 250
    ]
    assert train_model(train) == train_model(train)


def test_evaluation_denominators_baselines_seal_and_no_live_fixture_estimate() -> None:
    dataset = synthetic_dataset(["A", "B"])
    report = evaluate_downside(dataset, {"A": ".6", "B": ".4"})
    assert report["contract_hash"] == CONTRACT_HASH
    assert report["final"]["status"] == "sealed"
    assert report["live_portfolio_estimate"]["value"] is None
    assert report["live_portfolio_estimate"]["status"] == "blocked"
    assert report["training"]["n"] >= 80
    dev = report["development"]
    assert set(dev["models"]) == {
        "learned_linear_quantile",
        "expanding_quantile",
        "rolling_quantile",
    }
    for model in dev["models"].values():
        metrics = model["overall"]
        assert metrics["n"] == dev["n"]
        assert 0 <= metrics["interval_coverage"] <= 1
        assert 0 <= metrics["lower_coverage"] <= 1
        assert metrics["lower_pinball_loss"] >= 0
        assert metrics["mean_interval_width"] >= 0
    for rows in dev["predictions"].values():
        assert all(r["target_end"] > r["date"] for r in rows)
        assert all(r["completed_targets_available"] >= report["training"]["n"] for r in rows)
    assert report["cpu_total_seconds"] >= report["training"]["cpu_seconds"] > 0
    revealed = evaluate_downside(dataset, {"A": ".6", "B": ".4"}, reveal_holdout=True)
    assert revealed["final"]["n"] == report["final"]["n"]
    assert "models" in revealed["final"]


def test_final_price_changes_do_not_change_training_or_development() -> None:
    dataset = synthetic_dataset(["A", "B"])
    final_start = dataset.sessions[len(dataset.sessions) * 3 // 4]
    changed = replace(
        dataset,
        bars=tuple(
            replace(b, open="9999", close="9999") if b.date >= final_start else b
            for b in dataset.bars
        ),
    )
    before = evaluate_downside(dataset, {"A": ".5", "B": ".5"})
    after = evaluate_downside(changed, {"A": ".5", "B": ".5"})
    assert before["development"]["models"] == after["development"]["models"]
    assert before["development"]["predictions"] == after["development"]["predictions"]


def test_missing_histories_unknown_assets_and_truncated_asof_refuse() -> None:
    dataset = synthetic_dataset(["A", "B"])
    with pytest.raises(DomainError):
        risk_report(dataset, {"A": "1"}, as_of=dataset.sessions[100])
    with pytest.raises(DomainError):
        risk_report(dataset, {"UNKNOWN": "1"})
    with pytest.raises(DomainError):
        risk_report(replace(dataset, bars=dataset.bars[1:]), {"A": "1"})
    with pytest.raises(DomainError):
        risk_report(dataset, {"A": ".8", "B": ".8"})
