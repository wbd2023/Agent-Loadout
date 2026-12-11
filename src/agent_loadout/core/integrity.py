"""
Tree-hash v3 framing (read-only canonicalised modes) and fresh single-use consumers.
"""

import hashlib
from collections.abc import Iterable
from typing import final

TREE_HASH_VERSION = 3
_HASH = hashlib.sha256  # Tree-hash v3 fixes the algorithm.
_DOMAIN = f"agent-loadout-tree-v{TREE_HASH_VERSION}\0".encode("ascii")


def canonical_mode(mode: int) -> int:
    """
    Strip all write bits so source trees and read-only installed trees share one identity.
    """
    return mode & ~0o222


def file_node_digest(content_sha256: bytes, *, mode: int) -> bytes:
    """
    Frame content SHA-256 and canonical read-only permissions as a v3 file node.
    """
    hasher = _HASH()
    hasher.update(_DOMAIN)
    hasher.update(b"F")
    hasher.update(canonical_mode(mode).to_bytes(4, "big"))
    hasher.update(content_sha256)

    return hasher.digest()


@final
class FileHashConsumer:
    """
    Hash a complete byte stream and frame its checked file permissions at EOF.
    """

    __slots__ = ("_hasher", "_mode")

    def __init__(self, mode: int) -> None:
        self._hasher = _HASH()
        self._mode = mode

    def update(self, chunk: bytes) -> None:
        self._hasher.update(chunk)

    def finish(self) -> bytes:
        return file_node_digest(self._hasher.digest(), mode=self._mode)


def directory_node_digest(children: Iterable[tuple[str, bytes]], *, mode: int) -> bytes:
    """
    Frame named child digests and permissions as a v3 directory node.
    """
    consumer = DirectoryHashConsumer(mode)
    for name, child_digest in children:
        consumer.add(name, child_digest)

    return consumer.finish()


@final
class DirectoryHashConsumer:
    """
    Collect completed child digests and frame a directory after its full traversal.
    """

    __slots__ = ("_children", "_mode")

    def __init__(self, mode: int) -> None:
        self._children: list[tuple[str, bytes]] = []
        self._mode = canonical_mode(mode)

    def add(self, name: str, value: bytes) -> None:
        self._children.append((name, value))

    def finish(self) -> bytes:
        self._children.sort(key=lambda child: child[0])

        hasher = _HASH()
        hasher.update(_DOMAIN)
        hasher.update(b"D")
        hasher.update(self._mode.to_bytes(4, "big"))
        hasher.update(len(self._children).to_bytes(8, "big"))

        for name, child_hash in self._children:
            encoded = name.encode("utf-8", "surrogateescape")
            hasher.update(len(encoded).to_bytes(8, "big"))
            hasher.update(encoded)
            hasher.update(child_hash)

        return hasher.digest()
