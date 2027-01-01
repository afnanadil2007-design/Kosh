"""Replay captured synthetic native output; no network or live-quality claim."""

import asyncio
import json
from pathlib import Path

import pytest
from kosh.assistant_runtime import Budget, ToolFigure, ToolRead, validate_draft
from kosh.common import DomainError
from test_ollama_gateway import response, setup


@pytest.mark.parametrize("variant", ["captured", "valid-number", "bad-number", "bad-citation"])
def test_saved_native_response_through_adapter_and_financial_validator(tmp_path, variant):
    import httpx

    payload = json.loads(
        (Path(__file__).parents[1] / "fixtures/ollama-synthetic-stop.json").read_text()
    )
    if variant != "captured":
        block = {
            "category": "observed_fact",
            "text": "Value: {{total}} · INR, as of 2026-11-02.",
            "numeric_refs": ["total"],
        }
        if variant == "bad-number":
            block["text"] = "Dated value is 999999."
        if variant == "bad-citation":
            block["citation_ids"] = ["invented-page"]
        payload["message"]["content"] = json.dumps({"blocks": [block]})
    provider, _ = setup(
        tmp_path, lambda r: response(r, lambda body: httpx.Response(200, json=payload))
    )
    step = asyncio.run(provider.step([{"role": "user", "content": "Explain"}], [], Budget()))
    read = ToolRead(
        name="get_holdings",
        as_of="2026-11-02",
        summary="Synthetic observation.",
        figures=[
            ToolFigure(
                ref="total",
                label="Value",
                value="235000.00",
                unit="INR",
                as_of="2026-11-02",
                status="supported",
                category="observed_fact",
            )
        ],
    )
    if variant.startswith("bad-"):
        with pytest.raises(DomainError):
            validate_draft(step.draft, [read], [])
    else:
        validate_draft(step.draft, [read], [])
    assert (step.input_tokens, step.output_tokens) == (2050, 106)
    # Captured output passes structural rules, but its relevance failed self-review.


def test_actual_completed_native_answer_with_invented_ids_stays_rejected(tmp_path):
    import httpx

    payload = json.loads(
        (Path(__file__).parents[1] / "fixtures/ollama-synthetic-invalid-refs.json").read_text()
    )
    provider, _ = setup(
        tmp_path, lambda r: response(r, lambda body: httpx.Response(200, json=payload))
    )
    step = asyncio.run(provider.step([{"role": "user", "content": "Explain"}], [], Budget()))
    with pytest.raises(DomainError, match="invented a citation"):
        validate_draft(step.draft, [], [])
    assert step.input_tokens == 2161 and step.output_tokens == 227
