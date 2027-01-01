"""A small, separately evaluated conditional-quantile research pipeline.

The target is a *portfolio* five-session return for a fixed constant-weight
basket, not the sum of single-asset quantiles. Synthetic diagnostics never
authorize a risk estimate for a real account.
"""

import hashlib
import json
import math
import time
from dataclasses import dataclass
from typing import Any

from kosh.common import DomainError, decimal
from kosh.portfolio_lab import Dataset, _validate_dataset, dataset_hash

MODEL_VERSION = "kosh-downside-linear-quantiles-v1"
HORIZON = 5
LOOKBACK = 20
LOWER = 0.1
UPPER = 0.9
FEATURES = ("last_return", "five_session_return", "twenty_session_volatility", "drawdown")
CONTRACT = {
    "version": MODEL_VERSION,
    "horizon_sessions": HORIZON,
    "target": "next five-session compounded return of a declared constant-weight basket",
    "features": FEATURES,
    "quantiles": (LOWER, UPPER),
    "training": "first 50%, chronological; fixed 240 full-batch pinball-gradient steps",
    "development": "next 25%; overlapping target boundaries purged by five sessions",
    "final": "last 25%; sealed unless caller explicitly reveals; no tuning on this report",
    "baselines": ("expanding historical quantile", "rolling 60-completed-target quantile"),
    "normalization": "training features only; z scores clipped to [-5,5]",
    "risk_boundary": "not calibrated for real accounts by fixture evaluations",
}
CONTRACT_HASH = hashlib.sha256(json.dumps(CONTRACT, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Observation:
    origin: int
    date: str
    target_end: int
    target: float
    features: tuple[float, ...]


def quantile(values: list[float], level: float) -> float:
    if not values:
        raise DomainError("A quantile requires completed observations.")
    ordered = sorted(values)
    position = (len(ordered) - 1) * level
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def pinball(actual: float, predicted: float, level: float) -> float:
    error = actual - predicted
    return max(level * error, (level - 1) * error)


def basket_observations(dataset: Dataset, weights: dict[str, str]) -> list[Observation]:
    """Use only closes available by origin; labels are separately tagged by end session."""
    _validate_dataset(dataset)
    if not weights or len(weights) > 10:
        raise DomainError("Choose a fixed basket of one to ten assets.")
    exact_weights = {a: decimal(w, nonnegative=True) for a, w in weights.items()}
    if not 0 < sum(exact_weights.values()) <= 1:
        raise DomainError("Basket weights must total greater than zero and at most one.")
    bars = {(b.date, b.instrument): b for b in dataset.bars}
    if any((s, a) not in bars for s in dataset.sessions for a in weights):
        raise DomainError(
            "Downside training needs complete daily basket history; no forward fills."
        )
    returns = [0.0]
    for index in range(1, len(dataset.sessions)):
        current, previous = dataset.sessions[index], dataset.sessions[index - 1]
        value = sum(
            exact_weights[a]
            * (decimal(bars[current, a].close) / decimal(bars[previous, a].close) - 1)
            for a in weights
        )
        returns.append(float(value))
    observations = []
    for index in range(LOOKBACK, len(returns) - HORIZON):
        history = returns[index - LOOKBACK + 1 : index + 1]
        mean = sum(history) / LOOKBACK
        volatility = math.sqrt(sum((r - mean) ** 2 for r in history) / LOOKBACK)
        path = [1.0]
        for ret in history:
            path.append(path[-1] * (1 + ret))
        drawdown = path[-1] / max(path) - 1
        five_return = math.prod(1 + r for r in returns[index - 4 : index + 1]) - 1
        target = math.prod(1 + r for r in returns[index + 1 : index + 1 + HORIZON]) - 1
        features = (returns[index], five_return, volatility, drawdown)
        if not all(math.isfinite(v) for v in (*features, target)):
            raise DomainError("The downside history contains non-finite return features.")
        observations.append(
            Observation(index, dataset.sessions[index], index + HORIZON, target, features)
        )
    return observations


def purged_split(
    observations: list[Observation], sessions_count: int
) -> tuple[list[Observation], list[Observation], list[Observation]]:
    development_start, final_start = sessions_count // 2, sessions_count * 3 // 4
    train = [o for o in observations if o.target_end < development_start]
    development = [
        o for o in observations if development_start <= o.origin and o.target_end < final_start
    ]
    final = [o for o in observations if final_start <= o.origin]
    if len(train) < 80 or len(development) < 30 or len(final) < 30:
        raise DomainError(
            "Provide at least 220 complete sessions for purged training and evaluation."
        )
    return train, development, final


@dataclass(frozen=True)
class QuantileModel:
    means: tuple[float, ...]
    scales: tuple[float, ...]
    lower: tuple[float, ...]
    upper: tuple[float, ...]

    def design(self, observation: Observation) -> tuple[float, ...]:
        return (1.0,) + tuple(
            max(-5.0, min(5.0, (value - mean) / scale))
            for value, mean, scale in zip(
                observation.features, self.means, self.scales, strict=True
            )
        )

    def predict(self, observation: Observation) -> tuple[float, float]:
        features = self.design(observation)
        lower = sum(w * x for w, x in zip(self.lower, features, strict=True))
        upper = sum(w * x for w, x in zip(self.upper, features, strict=True))
        # Quantile crossing is resolved explicitly, not hidden by a negative width.
        return min(lower, upper), max(lower, upper)


def train_model(train: list[Observation]) -> QuantileModel:
    if len(train) < 80:
        raise DomainError("At least 80 purged training observations are required.")
    means = tuple(sum(o.features[i] for o in train) / len(train) for i in range(len(FEATURES)))
    scales = tuple(
        max(1e-8, math.sqrt(sum((o.features[i] - means[i]) ** 2 for o in train) / len(train)))
        for i in range(len(FEATURES))
    )
    initial = QuantileModel(means, scales, (), ())
    designs = [initial.design(o) for o in train]
    targets = [o.target for o in train]
    target_scale = max(1e-4, math.sqrt(sum(y * y for y in targets) / len(targets)))

    def fit(level: float) -> tuple[float, ...]:
        coefficients = [quantile(targets, level)] + [0.0] * len(FEATURES)
        for step in range(240):
            gradient = [0.0] * len(coefficients)
            for design, target in zip(designs, targets, strict=True):
                predicted = sum(w * x for w, x in zip(coefficients, design, strict=True))
                derivative = (1.0 if target < predicted else 0.0) - level
                for index, x in enumerate(design):
                    gradient[index] += derivative * x / len(train)
            rate = target_scale * 0.12 / math.sqrt(1 + step / 20)
            for index in range(len(coefficients)):
                coefficients[index] -= rate * (gradient[index] + 0.001 * coefficients[index])
        return tuple(coefficients)

    return QuantileModel(means, scales, fit(LOWER), fit(UPPER))


def _metrics(rows: list[dict[str, Any]]) -> dict[str, object]:
    if not rows:
        return {"n": 0, "status": "insufficient observations"}
    count = len(rows)
    return {
        "n": count,
        "lower_pinball_loss": sum(pinball(r["actual"], r["lower"], LOWER) for r in rows) / count,
        "upper_pinball_loss": sum(pinball(r["actual"], r["upper"], UPPER) for r in rows) / count,
        "lower_coverage": sum(r["actual"] <= r["lower"] for r in rows) / count,
        "interval_coverage": sum(r["lower"] <= r["actual"] <= r["upper"] for r in rows) / count,
        "mean_interval_width": sum(r["upper"] - r["lower"] for r in rows) / count,
        "nominal_lower_coverage": LOWER,
        "nominal_interval_coverage": UPPER - LOWER,
        "units": "fractional five-session portfolio return; multiply by 100 for percent",
    }


def evaluate_downside(
    dataset: Dataset, weights: dict[str, str], *, reveal_holdout: bool = False
) -> dict[str, object]:
    """Chronological research evaluation; all method choices precede held-out reveal."""
    began = time.process_time()
    observations = basket_observations(dataset, weights)
    train, development, final = purged_split(observations, len(dataset.sessions))
    training_began = time.process_time()
    model = train_model(train)
    training_seconds = time.process_time() - training_began
    adverse_threshold = quantile([o.features[2] for o in train], 0.75)

    def score(segment: list[Observation]) -> dict[str, object]:
        records: dict[str, list[dict[str, Any]]] = {
            "learned_linear_quantile": [],
            "expanding_quantile": [],
            "rolling_quantile": [],
        }
        inference_began = time.process_time()
        for observation in segment:
            # A training label becomes usable only after its target window has closed.
            completed = [o.target for o in observations if o.target_end < observation.origin]
            predictions = {
                "learned_linear_quantile": model.predict(observation),
                "expanding_quantile": (quantile(completed, LOWER), quantile(completed, UPPER)),
                "rolling_quantile": (
                    quantile(completed[-60:], LOWER),
                    quantile(completed[-60:], UPPER),
                ),
            }
            for name, (lower, upper) in predictions.items():
                records[name].append(
                    {
                        "date": observation.date,
                        "target_end": dataset.sessions[observation.target_end],
                        "actual": observation.target,
                        "lower": lower,
                        "upper": upper,
                        "adverse": observation.features[2] >= adverse_threshold,
                        "completed_targets_available": len(completed),
                    }
                )
        elapsed = time.process_time() - inference_began
        return {
            "start": segment[0].date,
            "end": segment[-1].date,
            "n": len(segment),
            "models": {
                name: {
                    "overall": _metrics(rows),
                    "high_trailing_volatility": _metrics([r for r in rows if r["adverse"]]),
                }
                for name, rows in records.items()
            },
            "predictions": records,
            "cpu_score_seconds_all_models": elapsed,
            "cpu_score_seconds_per_origin_all_models": elapsed / len(segment),
        }

    result: dict[str, object] = {
        "version": MODEL_VERSION,
        "contract": CONTRACT,
        "contract_hash": CONTRACT_HASH,
        "dataset_hash": dataset_hash(dataset),
        "synthetic": dataset.synthetic,
        "basket_weights": weights,
        "training": {
            "n": len(train),
            "start": train[0].date,
            "end": train[-1].date,
            "last_target_end": dataset.sessions[train[-1].target_end],
            "cpu_seconds": training_seconds,
        },
        "development": score(development),
        "final": score(final)
        if reveal_holdout
        else {
            "status": "sealed",
            "n": len(final),
            "start": final[0].date,
            "end": final[-1].date,
            "reason": "Explicit reveal is required after the contract and feature set are frozen.",
        },
        "adverse_regime": "trailing 20-session basket volatility >= training 75th percentile",
        "evaluation_limits": [
            "Overlapping five-session targets inside a split are dependent; sample count is not "
            "the count of independent observations.",
            "The learned model is fitted once on training. Quantile baselines update using only "
            "targets completed before each origin; baseline history lengths are recorded.",
            "This target is a constant-weight basket with daily rebalancing before costs; it does "
            "not claim the future returns of the investor's changing holdings.",
            "Coverage in one window is not a guarantee or evidence of future calibration.",
        ],
    }
    result["cpu_total_seconds"] = time.process_time() - began
    result["live_portfolio_estimate"] = {
        "status": "blocked",
        "value": None,
        "reason": "Synthetic diagnostic only; representative market training and independent "
        "calibration with lawful data are missing."
        if dataset.synthetic
        else "A declared imported dataset does not establish real-market calibration. Independent "
        "rights, coverage and sealed evaluation review are required before account inference.",
    }
    return result


def risk_report(
    dataset: Dataset, weights: dict[str, str], as_of: str | None = None
) -> dict[str, object]:
    """Safe product-facing report: no current-portfolio risk number from synthetic training."""
    if as_of is not None:
        if as_of not in dataset.sessions:
            raise DomainError("Risk as-of must be an explicit daily session.")
        # Future prices must not enter either feature construction or training.
        from dataclasses import replace

        dataset = replace(
            dataset,
            sessions=tuple(s for s in dataset.sessions if s <= as_of),
            bars=tuple(b for b in dataset.bars if b.date <= as_of),
        )
    return evaluate_downside(dataset, weights)
