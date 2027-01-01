"""Play scripted conversations against the assistant and report what went wrong.

    scripts/evaluate_assistant.py development-v1    inspected cases, for regressions
    scripts/evaluate_assistant.py inspected-v1      the first held-out set, since used for fixes
    scripts/evaluate_assistant.py inspected-v2      the second one, since used for fixes
    scripts/evaluate_assistant.py holdout-v3        written after the code was frozen

Everything runs on this computer with fictional books and no model. A case can switch chats and
books, move between pages and restart the application. ``hosted_evaluation.py`` uses the same runner
for an approved hosted session.
"""

import argparse
import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests")]
SUITES = {
    name: ROOT / f"fixtures/evaluation/assistant-{name}.json"
    for name in ("development-v1", "inspected-v1", "inspected-v2", "holdout-v3")
}


def source() -> dict:
    """What was tested: the commit, whether files differ from it, and a hash of the assistant."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()

    code = hashlib.sha256()
    for path in sorted((ROOT / "backend/kosh").rglob("*")):
        if path.suffix in {".py", ".txt"}:
            code.update(path.relative_to(ROOT).as_posix().encode() + path.read_bytes())
    return {
        "commit": git("rev-parse", "HEAD"),
        "uncommitted_backend": bool(git("status", "--porcelain", "backend/kosh")),
        "backend_sha256": code.hexdigest(),
    }


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def summarise(cases: list[dict]) -> dict:
    rows = [row for case in cases for row in case["rows"]]
    groups: dict[str, list[bool]] = defaultdict(list)
    for case in cases:
        groups[case["covers"]].append(case["passed"])
    times = [row["ms"] for row in rows]
    return {
        "cases": f"{sum(case['passed'] for case in cases)} of {len(cases)}",
        "questions": f"{sum(not row['wrong'] for row in rows)} of {len(rows)}",
        "by_journey": {key: f"{sum(v)} of {len(v)}" for key, v in sorted(groups.items())},
        "latency_ms": {
            "median": round(statistics.median(times)),
            "p95": round(percentile(times, 0.95)),
        },
        "book_changed": sum("the book changed" in row["wrong"] for row in rows),
        "journal_leaked": sum("the Journal leaked" in row["wrong"] for row in rows),
    }


def play(cases: list[dict], directory: Path) -> list[dict]:
    from conversation import Books, Chat, run_case

    times: list[float] = []

    def ask(chat: Chat, question: str) -> dict:
        started = time.perf_counter()
        answer = chat.ask(question)
        times.append((time.perf_counter() - started) * 1000)
        return answer

    done, books = [], Books(directory)
    for case in cases:
        times.clear()
        rows = run_case(case, books, ask)
        for row, taken in zip(rows, times, strict=True):
            row["ms"] = round(taken, 1)
        passed = not any(row["wrong"] for row in rows)
        done.append({"id": case["id"], "covers": case["covers"], "passed": passed, "rows": rows})
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=SUITES)
    parser.add_argument("--output", type=Path, help="Write every question and answer here")
    args = parser.parse_args()
    import fixed_day

    fixed_day.hold()
    os.environ["KOSH_OFFLINE"] = "1"
    raw = SUITES[args.suite].read_bytes()
    suite = json.loads(raw)
    with tempfile.TemporaryDirectory(prefix="kosh-evaluation-") as directory:
        cases = play(suite["cases"], Path(directory))
    report = {
        "suite": args.suite,
        "suite_sha256": hashlib.sha256(raw).hexdigest(),
        "authorship": suite["authorship"],
        "source": source(),
        "model": None,
        "summary": summarise(cases),
        "cases": cases,
    }
    if args.output:
        args.output.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({key: report[key] for key in ("suite", "source", "summary")}, indent=1))
    for case in cases:
        for row in case["rows"]:
            if row["wrong"]:
                print(f"- {case['id']}: “{row['ask']}” {'; '.join(row['wrong'])}")
    raise SystemExit(0 if all(case["passed"] for case in cases) else 1)


if __name__ == "__main__":
    main()
