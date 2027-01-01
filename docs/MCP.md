# Local read-only MCP

The optional `mcp==2.3.0` dependency supplies the official Python SDK. The adapter
uses its actual `MCPServer` and `Client` APIs, verified against the installed
package and [official documentation](https://py.sdk.modelcontextprotocol.io/).
The SDK is [MIT licensed](https://github.com/modelcontextprotocol/python-sdk/blob/main/LICENSE).
No SDK source is copied into Kosh. The extra adds no model or paid service.

Install from the repository root:

```bash
uv sync --frozen --extra mcp
```

One process is bound to one existing initialized book. The host selects the data
directory and exact book identity in a private owner-only configuration; a model
cannot supply a path, token or `book_id`. Authentication is checked before opening
the book. Each tool rechecks the current book identity. Changing that identity
revokes existing tool access. This is local host authentication, not OAuth or
multi-user authorization. The owning Linux account can read the book directly;
the token does not protect against compromise of that account.

Create the configuration outside the repository. Replace `/absolute/book/path`
with the verified data directory used by the application. This code prints no
secret and refuses to overwrite existing credentials/configuration:

```bash
PYTHONPATH=backend .venv/bin/python - <<'PY'
import hashlib
import json
import os
import secrets
import sqlite3
from pathlib import Path

data = Path('/absolute/book/path').resolve()
with sqlite3.connect(f'file:{data / "kosh.sqlite3"}?mode=ro', uri=True) as db:
    book = json.loads(db.execute('SELECT payload FROM companion_setup WHERE id=1').fetchone()[0])['book_id']
directory = Path.home() / '.config/kosh-mcp'
directory.mkdir(parents=True, exist_ok=True, mode=0o700)
os.chmod(directory, 0o700)
token = secrets.token_urlsafe(32)
for name, content in {
    'token': token + '\n',
    'config.json': json.dumps({'data': str(data), 'book_id': book,
                              'token_sha256': hashlib.sha256(token.encode()).hexdigest()}) + '\n',
}.items():
    descriptor = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as output:
        output.write(content)
PY
```

Launch through a trusted local MCP host or test client, with the token in its
child environment. Do not paste it into chat, host arguments, committed JSON or
terminal output. The shell form is:

```bash
read -r KOSH_MCP_TOKEN < "$HOME/.config/kosh-mcp/token"
export KOSH_MCP_TOKEN
PYTHONPATH=backend .venv/bin/python -m kosh.mcp_server \
  --config "$HOME/.config/kosh-mcp/config.json"
```

The last command speaks JSON-RPC on stdin/stdout; it is not a browser server.
Configure the host to execute that Python module with an absolute interpreter,
absolute config path and repository `backend` in `PYTHONPATH`. Stop the child and
unset `KOSH_MCP_TOKEN` when finished. Rotate by stopping all host children, creating
a new token and matching `token_sha256` in the private config, then restarting.
Existing authorized processes must be stopped to revoke a rotated token.

Available tools: `portfolio_summary`, `holding`, `goal`, `saved_scenario`,
`experiment`, `search_evidence`, and `paper_history`. These call existing
application services. They cannot run an experiment, create/approve a goal,
submit paper/real orders, execute code/SQL, fetch URLs or access arbitrary files.
Document queries accept at most 600 characters and six citations. Paper history
returns at most twenty recent orders; all outputs have a 48,000-byte bound.
Oversized records fail clearly instead of returning a truncated financial result.

No HTTP transport is exposed. HTTP Origin/Host/OAuth deployment therefore remains
outside this adapter. Do not change `server.run(transport="stdio")` to publicly
exposed HTTP without a separate authenticated deployment review. SDK cancellation
can abandon a protocol request; a short synchronous SQLite read may finish in its
worker thread. Cancellation never submits a write or starts external work.

Run the actual protocol suite:

```bash
uv run --frozen --extra mcp pytest -q backend/tests/test_mcp.py
```

The suite launches a real SDK stdio subprocess and checks tool discovery, values,
schema errors, unsupported tools, scope overrides, cross-book identifiers and
unchanged financial state. In-process SDK tests verify book revocation and
protocol cancellation. Missing/wrong host tokens and unsafe config permissions
fail startup authorization. Tests without the optional extra are explicitly
skipped and must not be reported as MCP verification.
