"""
Display-safe file and permission diffs between two checked Skill trees.
"""

import hashlib
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path
from typing import Literal, final
from unicodedata import category

from ..core.integrity import canonical_mode
from ..storage.filesystem import FileConsumer, inspect_tree, open_directory_root

_MAX_DIFF_BYTES = 64 * 1024
_MAX_DIFF_LINES = 1_000
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})

type ChangeKind = Literal["added", "removed", "modified", "mode_only"]


@dataclass(frozen=True, slots=True)
class FileDiff:
    """
    One changed file between an installed Skill tree and a candidate Skill tree.
    """

    path: str
    kind: ChangeKind
    before_mode: int | None
    after_mode: int | None
    text_diff: str | None
    binary_or_unsafe: bool = False


@dataclass(frozen=True, slots=True)
class _FileEntry:
    mode: int
    sha256: str
    preview: bytes | None  # None when file exceeds _MAX_DIFF_BYTES.


@dataclass(frozen=True, slots=True)
class _DirEntry:
    children: tuple[tuple[str, _FileEntry | _DirEntry], ...]


def diff_skill_trees(
    before_dir: Path | None,
    after_dir: Path | None,
) -> tuple[FileDiff, ...]:
    """
    Compare two checked Skill trees in sorted relative path order (canonical modes).
    """
    before = _collect_files(before_dir) if before_dir is not None else {}
    after = _collect_files(after_dir) if after_dir is not None else {}

    changes: list[FileDiff] = []
    for path in sorted(before.keys() | after.keys()):
        old = before.get(path)
        new = after.get(path)
        if (
            old is not None
            and new is not None
            and old.sha256 == new.sha256
            and canonical_mode(old.mode) == canonical_mode(new.mode)
        ):
            continue

        changes.append(_build_file_diff(path, old, new))

    return tuple(changes)


def _collect_files(root: Path) -> dict[str, _FileEntry]:
    with open_directory_root(str(root)) as root_fd:
        tree = inspect_tree(
            root_fd,
            ".",
            file_consumer_factory=_file_consumer,
            directory_consumer_factory=_DirCollector,
        )

    files: dict[str, _FileEntry] = {}
    if isinstance(tree, _DirEntry):
        _flatten(tree, (), files)
    return files


def _file_consumer(_name: str, mode: int, _is_root: bool) -> FileConsumer[_FileEntry | _DirEntry]:
    return _FileCollector(mode)


@final
class _FileCollector:
    __slots__ = ("_mode", "_hasher", "_chunks", "_size")

    def __init__(self, mode: int) -> None:
        self._mode = mode
        self._hasher = hashlib.sha256()
        self._chunks: list[bytes] | None = []
        self._size = 0

    def update(self, chunk: bytes, /) -> None:
        self._hasher.update(chunk)
        self._size += len(chunk)
        if self._chunks is not None:
            if self._size > _MAX_DIFF_BYTES:
                self._chunks = None
            else:
                self._chunks.append(chunk)

    def finish(self) -> _FileEntry:
        preview = b"".join(self._chunks) if self._chunks is not None else None
        return _FileEntry(mode=self._mode, sha256=self._hasher.hexdigest(), preview=preview)


@final
class _DirCollector:
    __slots__ = ("_children",)

    def __init__(self, _mode: int) -> None:
        self._children: list[tuple[str, _FileEntry | _DirEntry]] = []

    def add(self, name: str, value: _FileEntry | _DirEntry, /) -> None:
        self._children.append((name, value))

    def finish(self) -> _DirEntry:
        self._children.sort(key=lambda item: item[0])
        return _DirEntry(tuple(self._children))


def _flatten(node: _DirEntry, prefix: tuple[str, ...], out: dict[str, _FileEntry]) -> None:
    for name, child in node.children:
        parts = (*prefix, name)
        if isinstance(child, _DirEntry):
            _flatten(child, parts, out)
        else:
            out["/".join(parts)] = child


def _build_file_diff(path: str, old: _FileEntry | None, new: _FileEntry | None) -> FileDiff:
    if old is None and new is not None:
        kind: ChangeKind = "added"
    elif old is not None and new is None:
        kind = "removed"
    elif old is not None and new is not None and old.sha256 == new.sha256:
        return FileDiff(
            path=path,
            kind="mode_only",
            before_mode=old.mode,
            after_mode=new.mode,
            text_diff=None,
        )
    else:
        kind = "modified"

    left_text = _decode_safe_lines(old)
    right_text = _decode_safe_lines(new)
    if left_text is None or right_text is None:
        return FileDiff(
            path=path,
            kind=kind,
            before_mode=None if old is None else old.mode,
            after_mode=None if new is None else new.mode,
            text_diff=None,
            binary_or_unsafe=True,
        )

    label = path if path.isprintable() else ascii(path)
    from_label = "/dev/null" if old is None else f"a/{label}"
    to_label = "/dev/null" if new is None else f"b/{label}"
    lines = unified_diff(left_text, right_text, fromfile=from_label, tofile=to_label)
    rendered = "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines
    )
    return FileDiff(
        path=path,
        kind=kind,
        before_mode=None if old is None else old.mode,
        after_mode=None if new is None else new.mode,
        text_diff=rendered or f"--- {from_label}\n+++ {to_label}\n",
    )


def _decode_safe_lines(entry: _FileEntry | None) -> list[str] | None:
    if entry is None:
        return []
    if entry.preview is None:
        return None

    try:
        text = entry.preview.decode("utf-8")
    except UnicodeDecodeError:
        return None

    normalised = text.replace("\r\n", "\n")
    if not all(char in "\t\n" or category(char) not in _UNSAFE_CATEGORIES for char in normalised):
        return None

    lines = text.splitlines(keepends=True)
    if len(lines) > _MAX_DIFF_LINES:
        return None

    return lines
