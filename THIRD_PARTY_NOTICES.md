# Third-party notices

| Part | Used for | Licence |
| --- | --- | --- |
| [React and React DOM](https://github.com/facebook/react) | Interface | MIT |
| [Lucide](https://github.com/lucide-icons/lucide) | Icons | ISC |
| [Inter](https://github.com/rsms/inter) | Bundled font. Licence text in `frontend/public/fonts/inter-LICENSE.txt` | SIL OFL 1.1 |
| [FastAPI](https://github.com/fastapi/fastapi), [Pydantic](https://github.com/pydantic/pydantic) | Local server and validation | MIT |
| [Uvicorn](https://github.com/encode/uvicorn), [HTTPX](https://github.com/encode/httpx) | Server and HTTP client | BSD-3-Clause |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (optional) | Read-only tools over stdio | MIT |
| [minishlab/potion-base-4M](https://huggingface.co/minishlab/potion-base-4M), revision `9b3cff41` | `backend/kosh/agent/words.bin` and `words.txt`, reduced by `scripts/word_vectors.py` | MIT, as stated on its model page |

Exact versions are in `uv.lock` and `frontend/package-lock.json`.

The interface takes ideas from public material by Linear, Copilot Money, Midday and Raycast. No code,
image or text of theirs is included.
