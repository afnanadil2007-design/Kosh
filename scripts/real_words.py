"""List real English words that typo correction would otherwise change.

Run this after editing the assistant's vocabulary. It needs a system word list, so the result is
committed and the application never reads the system file.
"""

import hashlib
import re
import sys
from pathlib import Path
from string import ascii_lowercase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
TARGET = ROOT / "backend/kosh/agent/real_words.txt"
DICTIONARY = Path("/usr/share/dict/words")
# A system word list includes slurs. They are left out by hash, so none is written down here.
OFFENSIVE = frozenset(
    "120f6e5b4ea3 6ac3c336e409 cc02032349c8 bd331fb1d242 1b8304489575 df736257aa81 2582739e6bb4 "
    "59cc3cb8a429".split()
)
TARGET.touch()

from kosh.agent import language, registry  # noqa: E402

language.REAL_WORDS = frozenset()
vocabulary = registry.WORDS.union(*language.GROUPS.values())


def one_edit(word: str) -> set[str]:
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    return (
        {a + b[1:] for a, b in splits if b}
        | {a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1}
        | {a + c + b[1:] for a, b in splits if b for c in ascii_lowercase}
        | {a + c + b for a, b in splits for c in ascii_lowercase}
    )


real = {w for w in DICTIONARY.read_text().split("\n") if re.fullmatch(r"[a-z]{3,14}", w)}
near = {n for word in vocabulary for n in one_edit(word)} & real
long_words = [w for w in vocabulary if len(w) >= 8]
near |= {
    w
    for w in real
    if len(w) >= 8
    and any(v[0] == w[0] and abs(len(v) - len(w)) <= 2 for v in long_words)
    and any(v[0] == w[0] and language.edits(v, w) <= 2 for v in long_words)
}
changed = sorted(
    w
    for w in near
    if language.correct(w, vocabulary) != w
    and hashlib.sha256(w.encode()).hexdigest()[:12] not in OFFENSIVE
)
lines, line = [], ""
for word in changed:
    if len(line) + len(word) + 1 > 98:
        lines.append(line)
        line = ""
    line = f"{line} {word}".strip()
TARGET.write_text("\n".join([*lines, line]) + "\n")
print(f"{len(changed)} real words protected.")
