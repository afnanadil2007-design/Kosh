"""Prepare paired synthetic requests offline; live mode needs a separately approved window.

This runs native transport plus application validators, not the HTTP/book lifecycle.
Never starts Azure or changes a model. Private results retain failed answers too.
"""

import argparse
import asyncio
import json
import sys
import time
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from kosh.assistant_runtime import (  # noqa: E402
    EDUCATION,
    ModelDraft,
    SourceSpan,
    ToolRead,
    validate_draft,
)
from kosh.model_gateway import ACTIVE_RESERVATION, ModelAllowance, ModelSettings  # noqa: E402
from kosh.ollama_explanation import POLICY, prepare_explanation  # noqa: E402
from kosh.ollama_gateway import CONTEXT_TOKENS, OllamaPlanner, compact_schema  # noqa: E402
from kosh.storage import SQLiteStore  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "backend/fixtures/answer-quality-replay.json"
DIGEST = "57163b477ed1b380d19cb7b35373957d281d2990ccffd7f0a9cd1462afa140ec"
PROBE_TOKENS = CONTEXT_TOKENS


def pairs() -> list[dict[str, Any]]:
    result = []
    for case in json.loads(FIXTURE.read_text()):
        baseline = deepcopy(case["body"])
        message = next(m for m in baseline["messages"] if m["role"] == "user")
        envelope = json.loads(message["content"])
        # Add the reviewed reference to BOTH silver arms, never only the candidate.
        if case["id"] == "silver":
            envelope["sources"].append(EDUCATION[2].model_dump())
            message["content"] = json.dumps(envelope, separators=(",", ":"))
            ids = [s["passage_id"] for s in envelope["sources"]]
            schema = baseline["format"]
            schema["$defs"]["Quote"]["properties"]["passage_id"]["enum"] = ids
            schema["$defs"]["AnswerBlock"]["properties"]["citation_ids"]["items"]["enum"] = ids
        plan = prepare_explanation(envelope)
        assert plan is not None
        candidate = deepcopy(baseline)
        candidate["messages"] = [
            {"role": "system", "content": POLICY},
            {"role": "user", "content": json.dumps(plan.context, separators=(",", ":"))},
        ]
        candidate["format"] = compact_schema(plan.schema())
        result.append({"id": case["id"], "envelope": envelope, "A": baseline, "B": candidate})
    return result


async def live(
    rows: list[dict[str, Any]], output: Path, deadline: float, candidate_only: bool = False
) -> None:
    settings = ModelSettings.environment()
    if (
        not settings
        or settings.model != "qwen3:0.6b-kosh4"
        or settings.digest.removeprefix("sha256:") != DIGEST
    ):
        raise SystemExit("Configure the unchanged pinned native model; no fallback permitted.")
    if settings.endpoint != "http://127.0.0.1:11435":
        raise SystemExit("Use the authenticated loopback tunnel on port 11435.")
    meter = ModelAllowance(SQLiteStore(output / "meter"), settings)
    provider = OllamaPlanner(settings, meter)
    records: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        arms = ("B",) if candidate_only else (("A", "B") if i % 2 == 0 else ("B", "A"))
        for arm in arms:
            if deadline - time.time() < 300:
                raise SystemExit("Stop: preserve five minutes for session cleanup/deallocation.")
            identity = f"comparison-{time.time_ns()}"
            token = ACTIVE_RESERVATION.set(identity)
            meter.reserve(identity, PROBE_TOKENS)
            record = {"id": row["id"], "arm": arm, "validated": False, "semantic_review": "pending"}
            started = time.monotonic()
            validation_at: float | None = None
            try:
                async with (
                    asyncio.timeout(45),
                    httpx.AsyncClient(
                        timeout=30, trust_env=False, follow_redirects=False
                    ) as client,
                ):
                    verified = time.monotonic()
                    await provider._verify(client)
                    record["verification_ms"] = (time.monotonic() - verified) * 1000
                    meter.attempted()
                    request_at = time.monotonic()
                    data = await provider._read(client, "/api/chat", row[arm])
                    record["native_ms"] = (time.monotonic() - request_at) * 1000
                    record["response"] = data
                    incoming, outgoing = data["prompt_eval_count"], data["eval_count"]
                    if (
                        data.get("done_reason") == "length"
                        or data.get("done") is not True
                        or type(incoming) is not int
                        or type(outgoing) is not int
                        or not 0 <= incoming <= 3584
                        or not 0 <= outgoing <= 512
                    ):
                        raise ValueError("Incomplete generation or invalid measured usage.")
                    meter.record(incoming, outgoing, Decimal(0))
                    validation_at = time.monotonic()
                    envelope = row["envelope"]
                    content = data["message"]["content"]
                    if data["message"].get("tool_calls"):
                        raise ValueError("An explanation may not request additional tools.")
                    plan = prepare_explanation(envelope)
                    assert plan is not None
                    draft = (
                        plan.draft(content)
                        if arm == "B"
                        else ModelDraft.model_validate_json(content)
                    )
                    validate_draft(
                        draft,
                        [ToolRead.model_validate(r) for r in envelope["reads"]],
                        [SourceSpan.model_validate(s) for s in envelope["sources"]],
                    )
                    record.update(
                        validated=True,
                        draft=draft.model_dump(),
                        validation_ms=(time.monotonic() - validation_at) * 1000,
                    )
            except Exception as exc:
                record["error"] = {"type": type(exc).__name__, "message": str(exc)}
            finally:
                if validation_at is not None and "validation_ms" not in record:
                    record["validation_ms"] = (time.monotonic() - validation_at) * 1000
                meter.finish(identity)
                ACTIVE_RESERVATION.reset(token)
                record["wall_ms"] = (time.monotonic() - started) * 1000
                records.append(record)
                (output / "results.json").write_text(json.dumps(records, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".local/answer-quality/comparison"))
    parser.add_argument("--run-live", action="store_true")
    parser.add_argument(
        "--candidate-only",
        action="store_true",
        help="Six repaired smoke probes, no baseline replay",
    )
    parser.add_argument(
        "--deadline-utc", help="Absolute original session deadline, including startup"
    )
    args = parser.parse_args()
    if args.run_live:
        parser.error("The Student VM comparison is retired. Offline preparation remains available.")
    rows = pairs()
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "requests.json").write_text(json.dumps(rows, indent=2) + "\n")
    if args.run_live:
        if not args.deadline_utc:
            parser.error("Live mode requires an approved absolute --deadline-utc.")
        deadline = datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00"))
        if (
            deadline.tzinfo is None
            or not 0 < deadline.timestamp() - datetime.now(UTC).timestamp() <= 900
        ):
            parser.error("Deadline must be timezone-aware and within fifteen minutes.")
        asyncio.run(live(rows, args.output, deadline.timestamp(), args.candidate_only))
    else:
        print(f"Prepared {len(rows)} pairs offline. No inference or Azure operation ran.")


if __name__ == "__main__":
    main()
