"""Closed daily rule data, adapted from AI-Trading-Platform's MIT strategy contracts.

Copyright (c) 2026 Afnan Adil. See LICENSE.
Only close-price fields are supported by Kosh's current daily data contract.
No imports, executable expressions, dynamic providers or user plugins are evaluated.
"""

from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from kosh.common import DomainError, decimal


@dataclass(frozen=True)
class Operand:
    kind: str
    reference: str = ""
    value: Decimal | None = None


@dataclass(frozen=True)
class Condition:
    operator: str
    left: Operand | None = None
    right: Operand | None = None
    conditions: tuple["Condition", ...] = ()


@dataclass(frozen=True)
class Indicator:
    name: str
    kind: str
    period: int


def _fields(payload: Any, allowed: set[str], required: set[str]) -> dict[str, Any]:
    if not isinstance(payload, dict) or set(payload) - allowed or required - set(payload):
        raise DomainError("Rule fields do not match the supported schema.")
    return payload


def _operand(payload: Any, names: set[str]) -> Operand:
    p = _fields(payload, {"kind", "reference", "value"}, {"kind"})
    kind = p["kind"]
    if not isinstance(kind, str):
        raise DomainError("Operand kind must be a string.")
    if kind == "constant" and set(p) == {"kind", "value"} and isinstance(p["value"], str):
        return Operand(kind, value=decimal(p["value"]))
    if set(p) != {"kind", "reference"} or not isinstance(p.get("reference"), str):
        raise DomainError("Operands require one explicit reference or decimal-string constant.")
    ref = p["reference"]
    if (kind == "indicator" and ref in names) or (kind == "price" and ref == "close"):
        return Operand(kind, ref)
    raise DomainError("Unknown indicator or unsupported price field; only close is available.")


def _condition(payload: Any, names: set[str], depth: int = 1) -> Condition:
    if depth > 8:
        raise DomainError("Rule nesting must not exceed eight levels.")
    p = _fields(payload, {"operator", "left", "right", "conditions"}, {"operator"})
    op = p["operator"]
    if not isinstance(op, str):
        raise DomainError("Rule operator must be a string.")
    if op in {"and", "or", "not"}:
        children = p.get("conditions")
        if set(p) != {"operator", "conditions"} or not isinstance(children, list):
            raise DomainError("Logical rules need a conditions list.")
        if not 1 <= len(children) <= 16 or (op == "not" and len(children) != 1):
            raise DomainError("Logical rules need one to sixteen children; NOT needs exactly one.")
        return Condition(op, conditions=tuple(_condition(c, names, depth + 1) for c in children))
    if op not in {
        "greater_than",
        "greater_or_equal",
        "less_than",
        "less_or_equal",
        "crosses_above",
        "crosses_below",
    } or set(p) != {"operator", "left", "right"}:
        raise DomainError("Use a supported comparison and two operands.")
    left, right = _operand(p["left"], names), _operand(p["right"], names)
    if left.kind == right.kind == "constant":
        raise DomainError("A rule must depend on market data.")
    return Condition(op, left, right)


@dataclass(frozen=True)
class StrategyDefinition:
    indicators: tuple[Indicator, ...]
    entry: Condition
    exit: Condition
    version: int

    @classmethod
    def from_dict(cls, payload: Any) -> "StrategyDefinition":
        p = _fields(
            payload,
            {"schema_version", "version", "timeframe", "indicators", "entry", "exit", "sizing"},
            {"schema_version", "version", "timeframe", "indicators", "entry", "exit", "sizing"},
        )
        if (
            type(p["schema_version"]) is not int
            or p["schema_version"] != 1
            or p["timeframe"] != "1d"
            or p["sizing"] != "portfolio_target_weights"
        ):
            raise DomainError("Use schema 1, daily bars and explicit portfolio target weights.")
        if type(p["version"]) is not int or not 1 <= p["version"] <= 1000000:
            raise DomainError("Strategy version must be a positive bounded integer.")
        raw = p["indicators"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= 12:
            raise DomainError("Declare one to twelve indicators.")
        indicators = []
        for item in raw:
            i = _fields(item, {"name", "kind", "period"}, {"name", "kind", "period"})
            name = i["name"]
            if (
                not isinstance(name, str)
                or not 1 <= len(name) <= 32
                or not set(name) <= set("abcdefghijklmnopqrstuvwxyz0123456789_")
            ):
                raise DomainError("Indicator names use lowercase letters, digits and underscore.")
            if (
                not isinstance(i["kind"], str)
                or i["kind"] not in {"sma", "ema", "rsi", "highest", "lowest"}
                or type(i["period"]) is not int
                or not 2 <= i["period"] <= 5000
            ):
                raise DomainError(
                    "Choose a supported close-price indicator and integer period 2–5000."
                )
            indicators.append(Indicator(name, i["kind"], i["period"]))
        names = {i.name for i in indicators}
        if len(names) != len(indicators):
            raise DomainError("Indicator names must be unique.")
        entry, exit = _condition(p["entry"], names), _condition(p["exit"], names)

        def references(c: Condition) -> set[str]:
            return {
                o.reference for o in (c.left, c.right) if o and o.kind == "indicator"
            } | set().union(*(references(child) for child in c.conditions))

        if (references(entry) | references(exit)) != names or entry == exit:
            raise DomainError("Use every declared indicator and distinct entry/exit rules.")
        return cls(tuple(indicators), entry, exit, p["version"])

    @property
    def warmup(self) -> int:
        return max(i.period + (1 if i.kind == "rsi" else 0) for i in self.indicators) + 1

    def describe(self) -> str:
        def describe(c: Condition) -> str:
            if c.conditions:
                return f"{c.operator} ({'; '.join(describe(child) for child in c.conditions)})"

            def operand(o: Operand | None) -> str:
                assert o is not None
                return str(o.value) if o.kind == "constant" else o.reference

            return f"{operand(c.left)} {c.operator.replace('_', ' ')} {operand(c.right)}"

        return (
            "Daily long-only. "
            + ", ".join(
                f"{i.name} = {i.kind.upper()}({i.period} close sessions)" for i in self.indicators
            )
            + f". Enter when {describe(self.entry)}; "
            f"exit when {describe(self.exit)}. "
            "Size to declared portfolio weight; fill next eligible open."
        )

    def explain(self) -> str:
        """The same parsed rule in everyday words, for the person who has to approve it."""
        measures = {i.name: MEASURES[i.kind].format(i.period) for i in self.indicators}

        def side(o: Operand | None) -> str:
            assert o is not None
            if o.kind == "constant":
                return str(o.value)
            return "the " + ("closing price" if o.kind == "price" else measures[o.reference])

        def words(c: Condition, nested: bool = False) -> str:
            if c.operator == "not":
                return f"it is not true that {words(c.conditions[0], True)}"
            if c.conditions:
                text = f" {c.operator} ".join(words(child, True) for child in c.conditions)
                return f"({text})" if nested and len(c.conditions) > 1 else text
            return f"{side(c.left)} {COMPARISONS[c.operator]} {side(c.right)}"

        return f"Buy when {words(self.entry)}. Sell when {words(self.exit)}."


MEASURES = {
    "sma": "{}-day average",
    "ema": "{}-day exponential average",
    "rsi": "{}-day RSI",
    "highest": "{}-day highest close",
    "lowest": "{}-day lowest close",
}
COMPARISONS = {
    "greater_than": "is above",
    "greater_or_equal": "is at or above",
    "less_than": "is below",
    "less_or_equal": "is at or below",
    "crosses_above": "rises above",
    "crosses_below": "falls below",
}


def indicator_series(kind: str, values: list[Decimal], period: int) -> list[Decimal | None]:
    if (
        kind not in {"sma", "ema", "rsi", "highest", "lowest"}
        or type(period) is not int
        or not 2 <= period <= 5000
    ):
        raise DomainError("Unsupported indicator or period.")
    result: list[Decimal | None] = [None] * len(values)
    average = gain = loss = rolling = Decimal(0)
    extremes: deque[int] = deque()
    for n, value in enumerate(values):
        rolling += value
        if n >= period:
            rolling -= values[n - period]
        if kind in {"highest", "lowest"}:
            while extremes and extremes[0] <= n - period:
                extremes.popleft()
            while extremes and (
                values[extremes[-1]] <= value
                if kind == "highest"
                else values[extremes[-1]] >= value
            ):
                extremes.pop()
            extremes.append(n)
        if n < period - 1:
            continue
        if kind == "sma":
            result[n] = rolling / period
        elif kind == "ema":
            average = (
                rolling / period
                if n == period - 1
                else average + (value - average) * 2 / (period + 1)
            )
            result[n] = average
        elif kind == "highest":
            result[n] = values[extremes[0]]
        elif kind == "lowest":
            result[n] = values[extremes[0]]
        elif n >= period:
            if n == period:
                changes = [values[i] - values[i - 1] for i in range(1, period + 1)]
                gain = sum((max(v, Decimal(0)) for v in changes), Decimal(0)) / period
                loss = sum((max(-v, Decimal(0)) for v in changes), Decimal(0)) / period
            else:
                change = value - values[n - 1]
                gain = (gain * (period - 1) + max(change, Decimal(0))) / period
                loss = (loss * (period - 1) + max(-change, Decimal(0))) / period
            result[n] = Decimal(100) if not loss else 100 - 100 / (1 + gain / loss)
    return result


def resolve(
    c: Condition, series: dict[str, list[Decimal | None]], closes: list[Decimal], index: int
) -> bool | None:
    if c.conditions:
        values = [resolve(child, series, closes, index) for child in c.conditions]
        if c.operator == "not":
            return None if values[0] is None else not values[0]
        if c.operator == "and":
            return False if False in values else None if None in values else True
        return True if True in values else None if None in values else False

    def value(o: Operand | None, n: int) -> Decimal | None:
        assert o is not None
        if n < 0:
            return None
        return (
            o.value
            if o.kind == "constant"
            else closes[n]
            if o.kind == "price"
            else series[o.reference][n]
        )

    left, right = value(c.left, index), value(c.right, index)
    if left is None or right is None:
        return None
    if c.operator in {"crosses_above", "crosses_below"}:
        pl, pr = value(c.left, index - 1), value(c.right, index - 1)
        if pl is None or pr is None:
            return None
        return (
            pl <= pr and left > right
            if c.operator == "crosses_above"
            else pl >= pr and left < right
        )
    return {
        "greater_than": left > right,
        "greater_or_equal": left >= right,
        "less_than": left < right,
        "less_or_equal": left <= right,
    }[c.operator]


READY = {"sma_cross": "Quick trend rule", "sma_50_200": "Slow trend rule"}


def crossover(fast: int, slow: int) -> dict[str, Any]:
    """Hold while the shorter average is above the longer one."""

    def compare(operator: str) -> dict[str, Any]:
        left, right = ({"kind": "indicator", "reference": name} for name in ("fast", "slow"))
        return {"operator": operator, "left": left, "right": right}

    return {
        "schema_version": 1,
        "version": 1,
        "timeframe": "1d",
        "sizing": "portfolio_target_weights",
        "indicators": [
            {"name": "fast", "kind": "sma", "period": fast},
            {"name": "slow", "kind": "sma", "period": slow},
        ],
        "entry": compare("crosses_above"),
        "exit": compare("crosses_below"),
    }


def builtins() -> dict[str, dict[str, Any]]:
    """The rules Kosh ships with, as fresh data. No plugin is ever loaded."""
    return {"sma_cross": crossover(5, 20), "sma_50_200": crossover(50, 200)}
