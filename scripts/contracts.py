"""Regenerate or check the exact local OpenAPI and TypeScript contracts."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from kosh.main import create_app  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
with TemporaryDirectory(prefix="kosh-contracts-") as directory:
    temporary = Path(directory)
    specification = temporary / "openapi.json"
    specification.write_text(
        json.dumps(create_app(temporary / "database").openapi(), indent=2) + "\n"
    )
    declarations = temporary / "schema.d.ts"
    # A private TMPDIR can be under .gitignore. Always format generated contracts.
    empty_ignore = temporary / "empty.ignore"
    empty_ignore.touch()
    subprocess.run(
        [
            "node",
            str(ROOT / "frontend/node_modules/openapi-typescript/bin/cli.js"),
            str(specification),
            "-o",
            str(declarations),
        ],
        check=True,
    )
    subprocess.run(
        [
            "node",
            str(ROOT / "frontend/node_modules/prettier/bin/prettier.cjs"),
            "--write",
            "--ignore-path",
            str(empty_ignore),
            str(specification),
            str(declarations),
        ],
        check=True,
    )
    for source, target in [
        (specification, ROOT / "frontend/openapi.json"),
        (declarations, ROOT / "frontend/src/schema.d.ts"),
    ]:
        if args.check:
            if source.read_bytes() != target.read_bytes():
                raise SystemExit(f"Contract drift: {target.relative_to(ROOT)}")
        else:
            target.write_bytes(source.read_bytes())
print("API contracts match." if args.check else "API contracts generated.")
