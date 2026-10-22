"""Tree-hash v2 framing and fresh single-use consumers for files and directories."""

import hashlib
import os
from collections.abc import Iterable, Sequence
from typing import final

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

    return _ordered_directory_node_digest(ordered, mode=mode)


@final
class FileHashConsumer:
    """Hash a complete byte stream and frame its checked file permissions at EOF."""

    __slots__ = ("_hasher", "_mode")

    def __init__(self, mode: int) -> None:
        self._hasher = hashlib.sha256()
        self._mode = mode

    def update(self, chunk: bytes) -> None:
        self._hasher.update(chunk)

    def finish(self) -> bytes:
        return file_node_digest(self._hasher.digest(), mode=self._mode)


@final
class DirectoryHashConsumer:
    """Collect completed child digests and frame a directory after its full traversal."""

    __slots__ = ("_children", "_mode")

    def __init__(self, mode: int) -> None:
        self._children: list[tuple[str, bytes]] = []
        self._mode = mode

    def add_child(self, name: str, value: bytes) -> None:
        self._children.append((name, value))

    def finish(self) -> bytes:
        self._children.sort(key=lambda child: child[0])

        return _ordered_directory_node_digest(self._children, mode=self._mode)


def _ordered_directory_node_digest(ordered: Sequence[tuple[str, bytes]], *, mode: int) -> bytes:
    """Frame children that have already been ordered by their names."""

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
