"""The owner's lasting permission to use one provider key, in a private file beside that key.

It is given once in Settings and holds until it is withdrawn, so a restart, another port or a reset
book doesn't lose it. It names the exact key file it was given for. A changed key, or a file others
can read, means there is no permission. A formal evaluation never reads this. It needs its own
approval every time.
"""

import hashlib
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, ConfigDict, ValidationError

from kosh.api_types import Contract
from kosh.common import DomainError

NAME = "permission.json"
Provider = Literal["groq", "marketaux"]
KEYS: dict[Provider, str] = {"groq": "free.env", "marketaux": "token"}
PRIVATE = "Check the private profile and its file permissions."


class Permission(Contract):
    model_config = ConfigDict(strict=True)

    version: Literal[1] = 1
    provider: Provider
    agreed: list[str]
    given_at: AwareDatetime
    key_digest: str


def private(path: Path, *, directory: bool = False) -> None:
    info = path.lstat()
    if (
        info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
        or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
        or (not directory and info.st_nlink != 1)
    ):
        raise DomainError(PRIVATE)


def write_private(path: Path, text: str) -> None:
    """Replace a private file in one step, so a crash leaves the old one or the new one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.{uuid4().hex}")
    try:
        with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        draft.replace(path)
    finally:
        draft.unlink(missing_ok=True)


def key_digest(folder: Path, provider: Provider) -> str:
    key = folder / KEYS[provider]
    private(folder, directory=True)
    private(key)
    return hashlib.sha256(key.read_bytes()).hexdigest()


def read(folder: Path, provider: Provider) -> Permission | None:
    try:
        private(folder / NAME)
        given = Permission.model_validate_json((folder / NAME).read_bytes())
        same = given.provider == provider and given.key_digest == key_digest(folder, provider)
        return given if same and given.given_at <= datetime.now(UTC) else None
    except (OSError, ValidationError, DomainError):
        return None


def give(folder: Path, provider: Provider, agreed: list[str]) -> None:
    try:
        digest = key_digest(folder, provider)
    except OSError:
        raise DomainError(PRIVATE) from None
    given = Permission(
        provider=provider, agreed=agreed, given_at=datetime.now(UTC), key_digest=digest
    )
    write_private(folder / NAME, given.model_dump_json(indent=1) + "\n")


def withdraw(folder: Path) -> None:
    (folder / NAME).unlink(missing_ok=True)
