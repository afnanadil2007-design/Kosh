"""Verify the exact tracked HEAD and current product in a clean offline local clone.

Evidence is external to Git so saving a report never changes the tested revision.
"""

import json
import os
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = [
    ["uv", "sync", "--frozen", "--extra", "mcp", "--managed-python"],
    ["uv", "lock", "--check"],
    ["npm", "ci", "--ignore-scripts", "--prefix", "frontend"],
    ["uv", "run", "--frozen", "ruff", "check", "backend", "scripts"],
    ["uv", "run", "--frozen", "ruff", "format", "--check", "backend", "scripts"],
    ["uv", "run", "--frozen", "mypy"],
    ["uv", "run", "--frozen", "pytest", "-q"],
    [".venv/bin/python", "scripts/contracts.py", "--check"],
    ["npm", "run", "format", "--prefix", "frontend"],
    ["npm", "run", "lint", "--prefix", "frontend"],
    ["npm", "run", "typecheck", "--prefix", "frontend"],
    ["npm", "run", "build", "--prefix", "frontend"],
    ["npm", "audit", "--omit=dev", "--prefix", "frontend", "--audit-level=low"],
    [".venv/bin/python", "scripts/evaluate.py"],
    ["npm", "run", "test:product", "--prefix", "frontend"],
]


def main() -> None:
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, text=True
    ).strip():
        raise SystemExit("Commit the intended code/docs before exact-HEAD verification.")
    output = ROOT / ".local/releases" / revision
    output.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("KOSH_")}
    env.update(
        KOSH_MODEL_ENABLED="0",
        KOSH_OLLAMA_ENABLED="0",
        KOSH_FREE_MODEL_ENABLED="0",
        KOSH_ASSISTANT_ENABLED="0",
        KOSH_NEWS_ENABLED="0",
        KOSH_RESEARCH_LIVE="0",
        KOSH_GDELT_ENABLED="0",
        KOSH_EVIDENCE_DIR=str(output),
        KOSH_SYNTHETIC_REVIEW="1",
    )
    checks: list[dict] = []
    report = {
        "application_commit": revision,
        "source": "clean disposable local clone",
        "checks": checks,
        "passed": False,
        "real_provider": "UNRUN; no paid opt-in",
    }

    def save() -> None:
        (output / "verification.json").write_text(json.dumps(report, indent=2) + "\n")

    with TemporaryDirectory(prefix="kosh-fresh-") as temporary:
        checkout = Path(temporary) / "Kosh"
        subprocess.run(
            ["git", "clone", "--no-hardlinks", str(ROOT), str(checkout)],
            check=True,
            capture_output=True,
        )
        clone_head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=checkout, text=True
        ).strip()
        assert clone_head == revision
        assert not subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=checkout, text=True
        ).strip()
        report["clone_commit"] = clone_head

        def run(command: list[str]) -> bool:
            started = time.time()
            outcome = subprocess.run(command, cwd=checkout, env=env, capture_output=True, text=True)
            log = f"check-{len(checks) + 1:02d}.log"
            (output / log).write_text(outcome.stdout + outcome.stderr)
            checks.append(
                {
                    "command": command,
                    "exit_code": outcome.returncode,
                    "seconds": round(time.time() - started, 2),
                    "log": log,
                }
            )
            save()
            print(" ".join(command), "→", outcome.returncode, flush=True)
            return outcome.returncode == 0

        for command in COMMANDS:
            current = list(command)
            if "scripts/evaluate.py" in current:
                current.append(str(output / "evaluation.json"))
            if not run(current):
                raise SystemExit(f"Gate failed; inspect {output / 'verification.json'}")
        book = Path(temporary) / "review-book"
        if not run([".venv/bin/python", "scripts/seed_companion_review.py", str(book)]):
            raise SystemExit("Reviewer fixture failed")
        server_env = {**env, "PYTHONPATH": str(checkout / "backend")}
        with (output / "sample-server.log").open("w") as log:
            server = subprocess.Popen(
                [
                    str(checkout / ".venv/bin/python"),
                    "-m",
                    "kosh",
                    "--data",
                    str(book),
                    "--port",
                    "18775",
                ],
                cwd=checkout,
                env=server_env,
                stdout=log,
                stderr=log,
            )
            try:
                for _ in range(100):
                    try:
                        with urlopen("http://127.0.0.1:18775/api/health", timeout=1) as reply:
                            if reply.status == 200:
                                break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise SystemExit("Fresh sample server did not start")
                with urlopen("http://127.0.0.1:18775/api/companion", timeout=5) as reply:
                    state = json.load(reply)
                assert state["setup"]["complete"] and state["sample"]
                assert state["portfolio"]["equity"]["value"] == "235000.00"
                assert state["portfolio"]["cash"]["value"] == "25000.00"
                report["sample_http"] = {
                    "path": "/api/companion",
                    "sample": state["sample"],
                    "setup_complete": state["setup"]["complete"],
                    "total": state["portfolio"]["equity"]["value"],
                    "cash": state["portfolio"]["cash"]["value"],
                }
            finally:
                server.terminate()
                server.wait(timeout=10)
        report["clone_working_tree_after"] = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=checkout, text=True
        ).strip()
        report["passed"] = (
            all(c["exit_code"] == 0 for c in checks) and not report["clone_working_tree_after"]
        )
        save()
    print(f"Exact-HEAD evidence: {output}", flush=True)
    if not report["passed"]:
        raise SystemExit("Tracked clone changed during verification")


if __name__ == "__main__":
    main()
