"""Rebuild the small word table in backend/kosh/agent from the pinned public model.

    curl -L -o DIR/model.safetensors <URL>/model.safetensors
    curl -L -o DIR/vocab.txt         <URL>/vocab.txt
    scripts/word_vectors.py DIR

It keeps plain English pieces and stores each number in one byte, with one scale per piece. The
source is minishlab/potion-base-4M (MIT), checked against the hash below before anything is read.
"""

import hashlib
import json
import re
import struct
import sys
from array import array
from pathlib import Path

URL = (
    "https://huggingface.co/minishlab/potion-base-4M/resolve/"
    "9b3cff412d30be9ae8603fe10224c224f3401869"
)
SHA256 = "8a7140edd17ffab30ddcff1135eda127df57abfae856203dbd7b3d061295c31a"
# Swear words and slurs are left out. They are listed by hash so they are not printed here.
LEFT_OUT = frozenset(
    """
    0f28c4960d96 13a465fc6616 311919fdb1ed 31506a8448a7 553b2e807ba6 594810adcbee
    6ac3c336e409 796e43a5a8cd 85fc17f7069a 867d78976655 886d51e97ad7 8c5c04391361
    986c99004163 9ae315a94e42 a24efab8d957 acf45488978d ad505b0be8a4 b690cdbe59f1
    d75a838dc758 e512a0558344 ebc98c1efce2 ed03e1b3856a f50c51ed2315
    """.split()
)
OUT = Path(__file__).resolve().parents[1] / "backend/kosh/agent"


def main(source: Path) -> None:
    raw = (source / "model.safetensors").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise SystemExit("This is not the pinned model.")
    (length,) = struct.unpack("<Q", raw[:8])
    count, size = json.loads(raw[8 : 8 + length])["embeddings"]["shape"]
    numbers = array("f", raw[8 + length :])
    pieces = (source / "vocab.txt").read_text().splitlines()
    if len(pieces) != count:
        raise SystemExit(f"{len(pieces)} pieces for {count} vectors.")
    kept, scales, small = [], array("f"), bytearray()
    for row, piece in enumerate(pieces):
        if not re.fullmatch(r"(?:##)?[a-z]+", piece):
            continue
        if hashlib.sha256(piece.encode()).hexdigest()[:12] in LEFT_OUT:
            continue
        values = numbers[row * size : (row + 1) * size]
        scale = max(abs(value) for value in values) / 127 or 1.0
        kept.append(piece)
        scales.append(scale)
        small.extend(round(value / scale) & 0xFF for value in values)
    (OUT / "words.txt").write_text("\n".join(kept) + "\n")
    (OUT / "words.bin").write_bytes(scales.tobytes() + bytes(small))
    print(f"{len(kept)} pieces of {size} numbers, {len(scales) * (size + 4) / 1e6:.1f} MB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
