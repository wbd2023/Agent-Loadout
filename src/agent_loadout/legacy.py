from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import TYPE_CHECKING

from .errors import LoadoutError
from .filesystem import read_bytes, require_directory
from .model import canonical_json
from .paths import LoadoutPaths

if TYPE_CHECKING:
    from .runtime import LiveSnapshot, LoadoutRuntime


def legacy_tree_hash(root: Path) -> str:
    require_directory(root, str(root))
    hasher = hashlib.sha256()

    def visit(path: Path, relative: str) -> None:
        mode = os.lstat(path).st_mode
        permissions = stat.S_IMODE(mode).to_bytes(4, "big")
        if stat.S_ISDIR(mode):
            hasher.update(b"D\0" + relative.encode() + b"\0" + permissions)
            with os.scandir(path) as entries:
                for entry in sorted(entries, key=lambda item: item.name):
                    child = f"{relative}/{entry.name}" if relative else entry.name
                    visit(Path(entry.path), child)
        elif stat.S_ISREG(mode):
            hasher.update(b"F\0" + relative.encode() + b"\0" + permissions + b"\0")
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    hasher.update(chunk)
        elif stat.S_ISLNK(mode):
            hasher.update(
                b"L\0"
                + relative.encode()
                + b"\0"
                + permissions
                + b"\0"
                + os.readlink(path).encode()
            )
        else:
            raise LoadoutError(f"unsupported entry in legacy skill tree: {path}")

    visit(root, "")
    return hasher.hexdigest()


def legacy_entry_hash(path: Path) -> str:
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode):
        value = {
            "kind": "symlink",
            "mode": stat.S_IMODE(mode),
            "target": os.readlink(path),
        }
        return hashlib.sha256(canonical_json(value)).hexdigest()
    return legacy_tree_hash(path)


def legacy_snapshot(paths: LoadoutPaths, runtime: LoadoutRuntime) -> LiveSnapshot:
    from .runtime import LiveSnapshot

    runtime.claude_root()
    config_raw, configured = runtime.omp.read()
    evidence_sha256 = None
    if os.path.lexists(paths.live_evidence):
        evidence_sha256 = hashlib.sha256(
            read_bytes(paths.live_evidence, "live evidence")
        ).hexdigest()

    return LiveSnapshot(
        bundle_tree_sha256=legacy_tree_hash(paths.bundles),
        shared_tree_sha256=legacy_tree_hash(paths.shared),
        adapter_tree_sha256=legacy_tree_hash(paths.adapters),
        claude_tree_sha256=legacy_entry_hash(paths.claude),
        catalog_sha256=hashlib.sha256(read_bytes(paths.live_catalog, "live catalog")).hexdigest(),
        evidence_sha256=evidence_sha256,
        omp_config_sha256=hashlib.sha256(config_raw).hexdigest(),
        omp_config=configured,
    )
