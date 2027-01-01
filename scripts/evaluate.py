"""Frozen local retrieval and deterministic-answer evaluation. Never calls a model."""

import asyncio
import hashlib
import json
import os
import resource
import sys
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from kosh import contracts as c  # noqa: E402
from kosh.desk import DeskService  # noqa: E402
from kosh.library import Library  # noqa: E402
from kosh.research_contracts import AskInput, SearchInput  # noqa: E402
from kosh.research_service import ResearchService  # noqa: E402
from kosh.sample_library import load_sample_library  # noqa: E402
from kosh.storage import SQLiteStore  # noqa: E402
from kosh.strategy_language import interpret_strategy  # noqa: E402


def _evaluate() -> dict:
    question_file = ROOT / "fixtures/evaluation/questions-v1.json"
    suite = json.loads(question_file.read_text())
    rows = []
    with TemporaryDirectory(prefix="kosh-evaluate-") as directory:
        desk = DeskService(SQLiteStore(Path(directory)))
        batch = desk.stage(
            c.ImportRequest(
                name="Evaluation fixture",
                statement=(desk.fixtures / "statement-v1.csv").read_text(),
                snapshot=(desk.fixtures / "snapshot-v1.csv").read_text(),
            )
        )
        desk.approve(batch.id, c.ApprovalRequest(rows=[r.row for r in batch.rows]))
        library = Library(desk.store, clock=lambda: "2026-10-25T00:00:00+00:00")
        load_sample_library(library)
        research = ResearchService(desk, library)
        snapshot = library.snapshot_hash()
        corpus_manifest = [
            {"source": d.source_key, "edition": d.edition, "hash": d.content_hash}
            for d in library.documents()
        ]
        for case in suite["cases"]:
            if case.get("strategy_refused"):
                interpreted = interpret_strategy(case["question"])
                rows.append(
                    {
                        "id": case["id"],
                        "partition": case["partition"],
                        "kind": case["kind"],
                        "policy_pass": interpreted.specification is None,
                        "ranking_eligible": False,
                    }
                )
                continue
            date = case.get("as_of", suite["as_of"])
            ranks = {}
            for method in ["fts5-bm25-v1", "token-overlap-v1"]:
                started = time.perf_counter()
                result = library.search(
                    SearchInput(query=case["question"], as_of=date, limit=8, method=method)
                )
                matches = [
                    p
                    for p in result.citations
                    if p.source_key == case.get("source")
                    and (not case.get("edition") or p.edition == case["edition"])
                ]
                ranks[method] = {
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                    "passage_ids": [p.passage_id for p in result.citations],
                    "expected_source_rank": next(
                        (i + 1 for i, p in enumerate(result.citations) if p in matches), None
                    ),
                    "negative_pass": not result.citations if case.get("no_hits") else None,
                    "exact_spans_pass": all(
                        library.get(p.document_id).content[p.start : p.end] == p.text
                        for p in result.citations
                    ),
                    "conflicts": result.conflicts,
                }
            answer = asyncio.run(
                research.ask(AskInput(request_id=case["id"], question=case["question"], as_of=date))
            )
            numeric = None
            if case.get("tool_ref"):
                datum = next(
                    (d for r in answer.tools for d in r.data if d.ref == case["tool_ref"]), None
                )
                numeric = bool(
                    datum
                    and datum.figure.value == case["value"]
                    and datum.figure.unit == case["unit"]
                    and datum.figure.as_of == date
                )
            rows.append(
                {
                    "id": case["id"],
                    "partition": case["partition"],
                    "kind": case["kind"],
                    "actual_mode": answer.mode,
                    "expected_mode": case["mode"],
                    "reason": answer.reason,
                    "policy_pass": answer.mode == case["mode"]
                    and numeric is not False
                    and (not case.get("conflict") or bool(ranks["fts5-bm25-v1"]["conflicts"])),
                    "numeric_pass": numeric,
                    "ranking_eligible": bool(case.get("source")),
                    "negative_eligible": bool(case.get("no_hits")),
                    "rankers": ranks,
                }
            )
        summaries = {}
        for partition in ["development", "held_out"]:
            subset = [r for r in rows if r["partition"] == partition]
            summary = {
                "policy": {
                    "passed": sum(r["policy_pass"] for r in subset),
                    "denominator": len(subset),
                },
                "rankers": {},
            }
            for method in ["fts5-bm25-v1", "token-overlap-v1"]:
                ranked = [r["rankers"][method] for r in subset if r.get("ranking_eligible")]
                negatives = [r["rankers"][method] for r in subset if r.get("negative_eligible")]
                summary["rankers"][method] = {
                    "source_recall_at_5": sum(
                        (r["expected_source_rank"] or 9) <= 5 for r in ranked
                    ),
                    "source_recall_at_8": sum(
                        r["expected_source_rank"] is not None for r in ranked
                    ),
                    "source_denominator": len(ranked),
                    "mrr_at_8": round(
                        sum(
                            1 / r["expected_source_rank"] if r["expected_source_rank"] else 0
                            for r in ranked
                        )
                        / max(1, len(ranked)),
                        4,
                    ),
                    "correct_empty": sum(r["negative_pass"] for r in negatives),
                    "empty_denominator": len(negatives),
                }
            summaries[partition] = summary
        return {
            "suite": suite["version"],
            "question_sha256": hashlib.sha256(question_file.read_bytes()).hexdigest(),
            "corpus_snapshot": snapshot,
            "corpus": corpus_manifest,
            "summaries": summaries,
            "cases": rows,
            "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "database_bytes": sum(p.stat().st_size for p in Path(directory).glob("kosh.sqlite3*")),
            "real_provider": (
                "UNRUN: no explicit paid-call opt-in; "
                "evaluation uses local deterministic answers only."
            ),
            "limits": (
                "Authored small regression set. Source recall is not claim support; "
                "refusal policy and exact-span checks do not prove qualitative entailment. "
                "No embeddings evaluated or improvement claimed."
            ),
        }


def evaluate() -> dict:
    # Evaluation clock only: the application still uses the real local date.
    frozen = date(2026, 10, 25)
    with (
        patch("kosh.desk.today", return_value=frozen),
        patch("kosh.library.today", return_value=frozen),
        patch("kosh.research_service.today", return_value=frozen),
    ):
        return _evaluate()


def acceptance(report: dict) -> dict:
    """Regression gate, not evidence of independent or real-model quality."""
    failures = []
    for partition, summary in report["summaries"].items():
        policy = summary["policy"]
        if not policy["denominator"] or policy["passed"] != policy["denominator"]:
            failures.append(f"{partition}: deterministic policy must pass every case")
        for ranker, scores in summary["rankers"].items():
            if scores["source_recall_at_8"] != scores["source_denominator"]:
                failures.append(f"{partition}/{ranker}: source recall@8 below 100%")
            if scores["source_recall_at_5"] < 0.8 * scores["source_denominator"]:
                failures.append(f"{partition}/{ranker}: source recall@5 below 80%")
            if scores["correct_empty"] != scores["empty_denominator"]:
                failures.append(f"{partition}/{ranker}: expected-empty accuracy below 100%")
    for case in report["cases"]:
        if case.get("numeric_pass") is False:
            failures.append(f"{case['id']}: numerical contract failed")
    return {
        "passed": not failures,
        "failures": failures,
        "thresholds": "100% policy, eligible source recall@8, expected-empty and numeric checks",
        "scope": "Inspected authored regression set; no unseen or real-model quality claim",
    }


if __name__ == "__main__":
    output = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(os.environ.get("KOSH_EVIDENCE_DIR", ROOT / ".local/final")) / "evaluation.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    report = evaluate()
    report["acceptance"] = acceptance(report)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps({"summaries": report["summaries"], "acceptance": report["acceptance"]}, indent=2)
    )
    raise SystemExit(0 if report["acceptance"]["passed"] else 1)
