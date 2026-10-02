"""Tree-hash v2 framing for regular files and directories."""

import hashlib
import os
from collections.abc import Iterable

TREE_HASH_VERSION = 2
_DOMAIN = f"agent-loadout-tree-v{TREE_HASH_VERSION}\0".encode("ascii")


def file_digest_chunks(mode: int, chunks: Iterable[bytes]) -> bytes:
    content = hashlib.sha256()
    for chunk in chunks:
        content.update(chunk)

    digest = hashlib.sha256()
    digest.update(_DOMAIN)
    digest.update(b"F")
    digest.update(mode.to_bytes(4, "big"))
    digest.update(content.digest())
    return digest.digest()


def directory_digest(mode: int, children: Iterable[tuple[str, bytes]]) -> bytes:
    ordered = sorted(children, key=lambda child: child[0])
    digest = hashlib.sha256()
    digest.update(_DOMAIN)
    digest.update(b"D")
    digest.update(mode.to_bytes(4, "big"))
    digest.update(len(ordered).to_bytes(8, "big"))
    for name, child_hash in ordered:
        encoded = os.fsencode(name)
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        digest.update(child_hash)
    return digest.digest()
