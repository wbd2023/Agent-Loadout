"""Tree-hash v2 framing for regular files and directories."""

import hashlib
import os
from collections.abc import Iterable

TREE_HASH_VERSION = 2
_DOMAIN = f"agent-loadout-tree-v{TREE_HASH_VERSION}\0".encode("ascii")


def file_node_digest(content_sha256: bytes, *, mode: int) -> bytes:
    """Frame content SHA-256 and permissions as a v2 file node."""
    hasher = hashlib.sha256()
    hasher.update(_DOMAIN)
    hasher.update(b"F")
    hasher.update(mode.to_bytes(4, "big"))
    hasher.update(content_sha256)

    return hasher.digest()


def directory_node_digest(children: Iterable[tuple[str, bytes]], *, mode: int) -> bytes:
    """Frame named child digests and permissions as a v2 directory node."""
    ordered = sorted(children, key=lambda child: child[0])

    hasher = hashlib.sha256()
    hasher.update(_DOMAIN)
    hasher.update(b"D")
    hasher.update(mode.to_bytes(4, "big"))
    hasher.update(len(ordered).to_bytes(8, "big"))

    for name, child_hash in ordered:
        encoded = os.fsencode(name)
        hasher.update(len(encoded).to_bytes(8, "big"))
        hasher.update(encoded)
        hasher.update(child_hash)

    return hasher.digest()
