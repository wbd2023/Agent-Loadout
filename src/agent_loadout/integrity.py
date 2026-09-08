from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable

TREE_HASH_VERSION = 2
_DOMAIN = f"agent-loadout-tree-v{TREE_HASH_VERSION}\0".encode()


def _mode_bytes(mode: int) -> bytes:
    return mode.to_bytes(4, "big", signed=False)


def _length_bytes(length: int) -> bytes:
    return length.to_bytes(8, "big", signed=False)


def _content_digest(chunks: Iterable[bytes]) -> bytes:
    hasher = hashlib.sha256()
    for chunk in chunks:
        hasher.update(chunk)
    return hasher.digest()


def file_digest(mode: int, data: bytes) -> bytes:
    return file_digest_chunks(mode, (data,))


def file_digest_chunks(mode: int, chunks: Iterable[bytes]) -> bytes:
    hasher = hashlib.sha256()
    hasher.update(_DOMAIN)
    hasher.update(b"F")
    hasher.update(_mode_bytes(mode))
    hasher.update(_content_digest(chunks))
    return hasher.digest()


def directory_digest(mode: int, children: Iterable[tuple[str, bytes]]) -> bytes:
    ordered = sorted(children, key=lambda child: child[0])
    hasher = hashlib.sha256()
    hasher.update(_DOMAIN)
    hasher.update(b"D")
    hasher.update(_mode_bytes(mode))
    hasher.update(_length_bytes(len(ordered)))

    for name, digest in ordered:
        encoded = os.fsencode(name)
        hasher.update(_length_bytes(len(encoded)))
        hasher.update(encoded)
        hasher.update(digest)

    return hasher.digest()


def symlink_digest(mode: int, target: str) -> bytes:
    encoded = os.fsencode(target)
    hasher = hashlib.sha256()
    hasher.update(_DOMAIN)
    hasher.update(b"L")
    hasher.update(_mode_bytes(mode))
    hasher.update(_length_bytes(len(encoded)))
    hasher.update(encoded)
    return hasher.digest()


def hex_digest(digest: bytes) -> str:
    return digest.hex()
