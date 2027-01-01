"""Explicit, backend-only configuration for the synthetic Groq Free route."""

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_CHALLENGER = "qwen/qwen3.8-27b"
GROQ_RESPONSES = "https://api.groq.com/openai/v1/responses"
GROQ_CHAT = "https://api.groq.com/openai/v1/chat/completions"
GROQ_PROVIDER = "Groq Free · owner-verified no-billing organization"


@dataclass(frozen=True)
class GroqModel:
    endpoint: str
    preview_only: bool


GROQ_MODELS = {
    GROQ_MODEL: GroqModel(GROQ_RESPONSES, preview_only=False),
    GROQ_CHALLENGER: GroqModel(GROQ_CHAT, preview_only=True),
}

# The most Groq's Free plan allows for this model. A higher limit means another plan.
FREE_LIMITS = {"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000}

GROQ_POLICY = {
    "KOSH_OLLAMA_ENABLED": "0",
    "KOSH_FREE_MODEL_ENABLED": "1",
    "KOSH_FREE_MODEL_PLAN": "free-no-billing",
    "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
}


def offline() -> bool:
    return os.getenv("KOSH_OFFLINE") == "1"


def verify_groq_account(
    manifest: Path, *, model: str = GROQ_MODEL, digest: str | None = None
) -> dict[str, Any]:
    """Check current owner attestation. A credential alone cannot verify billing."""
    snapshot = manifest.read_bytes()
    if digest is not None and hashlib.sha256(snapshot).hexdigest() != digest:
        raise ValueError("The account proof changed.")
    payload: object = json.loads(snapshot)
    if not isinstance(payload, dict):
        raise ValueError("Groq account proof must be an object.")
    record: dict[str, Any] = payload
    if record.get("provider") != "groq-free" or record.get("model") != model:
        raise ValueError("Verify access to the configured Groq Free model.")
    if record.get("plan") != "free" or record.get("billing_enabled") is not False:
        raise ValueError("Verify that the Groq organization is Free with billing disabled.")
    for field in ("model_access_verified", "quotas_verified", "data_controls_reviewed"):
        if record.get(field) is not True:
            raise ValueError(f"Required operator account proof missing: {field}")
    verified_at = record.get("verified_at_utc")
    if not isinstance(verified_at, str) or not isinstance(record.get("limits"), dict):
        raise ValueError("Groq account proof requires a verification time and limits.")
    verified = datetime.fromisoformat(verified_at)
    if verified.tzinfo is None or not 0 <= (datetime.now(UTC) - verified).total_seconds() < 86400:
        raise ValueError("Groq account proof must be timezone-aware and less than 24 hours old.")
    limits = record.get("limits", {})
    for field, maximum in FREE_LIMITS.items():
        value = limits.get(field)
        if type(value) is not int or not 0 < value <= maximum:
            raise ValueError(f"Verify a positive Free-plan account limit for {field}.")
    return record


def load_groq_profile(directory: Path) -> str:
    if offline():
        raise ValueError("Offline mode disables connected AI.")
    manifest = directory / "account.json"
    profile = directory / "free.env"
    for path in (manifest, profile):
        info = path.stat()
        if (
            path.is_symlink()
            or not path.is_file()
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("Groq configuration files must be private and owned by this user.")
    try:
        verify_groq_account(manifest)
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Groq account proof is invalid or expired. Check account.json.") from None
    snapshot = profile.read_bytes()
    os.environ.update(groq_values(snapshot))
    return hashlib.sha256(snapshot).hexdigest()


def groq_values(snapshot: bytes) -> dict[str, str]:
    """The key and the fixed policy from a private free.env, or a reason it can't be used."""
    values: dict[str, str] = {}
    for line in snapshot.decode().splitlines():
        name, _, value = line.partition("=")
        if name not in (*GROQ_POLICY, "GROQ_API_KEY"):
            continue
        if name in values:
            raise ValueError("A Groq profile field appears more than once.")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[name] = value
    for name, required in GROQ_POLICY.items():
        if values.get(name) != required:
            raise ValueError(f"Groq profile requires {name}={required}.")
    if not values.get("GROQ_API_KEY") or any(char.isspace() for char in values["GROQ_API_KEY"]):
        raise ValueError("A Groq key is required in the private profile.")
    return values
