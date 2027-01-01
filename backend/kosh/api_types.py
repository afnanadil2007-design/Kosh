"""Shared HTTP value contracts; authoritative financial values remain Decimal strings."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Figure(Contract):
    value: str | None
    unit: str
    as_of: str
    status: Literal["supported", "missing", "stale", "conflicting", "unsupported", "not_applicable"]
    reason: str
    method: str
    sources: list[str]
