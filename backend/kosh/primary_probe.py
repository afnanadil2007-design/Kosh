"""One opt-in public sentence through the existing shared IQ writer. No book reads."""

import hashlib
import json
from pathlib import Path

from kosh.assistant_runtime import IQTransport
from kosh.common import DomainError
from kosh.iq_quota import SESSION_CAPS, IQQuota
from kosh.provider_config import GROQ_MODEL, offline

PAYLOAD = json.dumps(
    {
        "model": GROQ_MODEL,
        "input": [{"role": "user", "content": "Reply OK."}],
        "reasoning": {"effort": "low"},
        "max_output_tokens": 64,
    },
    separators=(",", ":"),
).encode()


def check_grant(manifest: Path, profile: Path) -> str:
    if offline() or manifest.is_symlink() or profile.is_symlink():
        raise DomainError("A current private grant is required.")
    IQQuota._private_uri(manifest.absolute())
    snapshot = manifest.read_bytes()
    config = json.loads(snapshot)
    IQQuota.check_scopes(config, profile)
    try:
        caps = config["session_caps"]
        margins = config["headroom"]
        if (
            config.get("primary_probe") is not True
            or config["policy"] != "kosh-iq-synthetic-v1"
            or caps.keys() != SESSION_CAPS.keys()
            or any(type(v) is not int or not 0 < v <= SESSION_CAPS[k] for k, v in caps.items())
            or margins["tpm"] < 800
            or margins["rpd"] < caps["calls"]
            or margins["tpd"] < caps["reserved_tokens"]
        ):
            raise ValueError
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise DomainError(
            "Check the two account scopes, remaining margins and probe grant."
        ) from exc
    return hashlib.sha256(snapshot).hexdigest()


async def run_probe(manifest: Path, profile: Path, *, confirm: bool) -> dict[str, int]:
    if not confirm:
        raise DomainError("Explicit approval for one primary probe is required.")
    grant = check_grant(manifest, profile)
    quota = IQQuota(manifest)
    if quota.digest != grant or quota.stopped():
        raise DomainError("The approved probe is no longer available.")
    quota.pin_profile(profile)

    def authorize(payload: bytes) -> str:
        if payload != PAYLOAD or check_grant(manifest, profile) != grant:
            raise DomainError("The approved probe changed.")
        return "primary-probe-v1"

    return await IQTransport(quota, "arena", authorize, probe=True).run_primary_probe(PAYLOAD)
