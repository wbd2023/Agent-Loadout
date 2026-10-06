"""Read selected Directory trees through pinned, no-follow descriptors."""

import codecs
import errno
import hashlib
import os
import stat
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from pathlib import PurePosixPath
from typing import final

from .integrity import directory_node_digest, file_node_digest

_READ_CHUNK_BYTES = 1024 * 1024
_MARKDOWN_PREFIX_CHARS = 65_536
# Single-character boundaries recognised by str.splitlines().
_LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"

_PIN_DIRECTORY_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_PIN_ENTRY_FLAGS = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC

_ABSOLUTE_ROOT_REQUIRED = "expected a normalised absolute Directory root"
_RELATIVE_SKILL_PATH_REQUIRED = "expected a normalised relative Skill path"
_TREE_TOO_DEEP = "Skill tree exceeds supported nesting depth"
_UNSAFE_DIRECTORY_PATH = "Directory path contains a link or non-directory"

_UNSUPPORTED_ENTRY = "Skill tree contains a link or unsupported entry: {name!a}"
_ENTRY_REPLACED = "filesystem entry was replaced during inspection"
_ENTRY_TYPE_CHANGED = "filesystem entry changed type during inspection"
_UNSUPPORTED_MODE_BITS = "Skill tree contains unsupported mode bits"
_ENTRY_CHANGED = "filesystem entry changed during inspection"


class UnsafeTreeError(Exception):
    """A link, unsupported entry or mode, or path escape was encountered."""


class ChangedTreeError(Exception):
    """A filesystem entry changed while it was being inspected."""


@contextmanager
def open_directory_root(root: str) -> Generator[int]:
    """Hold a real absolute root reached without following any path component."""
    path = PurePosixPath(root)
    if (
        not path.is_absolute()
        or root.startswith("//")
        or ".." in path.parts
        or "\x00" in root
        or str(path) != root
    ):
        raise UnsafeTreeError(_ABSOLUTE_ROOT_REQUIRED)

    components = path.parts[1:]
    with _pinned_directory_path(os.open("/", _PIN_DIRECTORY_FLAGS), components) as pinned_fd:
        yield pinned_fd


def inspect_skill_tree(root_fd: int, relative_path: str) -> tuple[str, str | None]:
    """Hash a Skill and capture its root SKILL.md prefix in the same walk."""
    path = PurePosixPath(relative_path)
    if (
        not relative_path
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in relative_path
        or "\x00" in relative_path
        or str(path) != relative_path
    ):
        raise UnsafeTreeError(_RELATIVE_SKILL_PATH_REQUIRED)

    try:
        with _pinned_directory_path(os.dup(root_fd), path.parts) as pinned_fd:
            digest, markdown_prefix = _inspect_skill_root(pinned_fd)
    except RecursionError as exc:
        raise UnsafeTreeError(_TREE_TOO_DEEP) from exc

    return digest.hex(), markdown_prefix


@contextmanager
def _pinned_directory_path(owned_fd: int, components: tuple[str, ...]) -> Generator[int]:
    """Consume an owned descriptor, pin each component, and close the final descriptor."""
    pinned_fd = owned_fd

    try:
        for component in components:
            next_fd = _pin_directory(component, pinned_fd)
            os.close(pinned_fd)
            pinned_fd = next_fd

        yield pinned_fd
    finally:
        os.close(pinned_fd)


def _pin_directory(name: str, parent_fd: int) -> int:
    try:
        return os.open(name, _PIN_DIRECTORY_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafeTreeError(_UNSAFE_DIRECTORY_PATH) from exc

        raise


@final
class _Utf8PrefixCollector:
    """Validate a complete UTF-8 stream and retain the selected Skill's text prefix."""

    __slots__ = ("_decoder", "_parts", "_remaining_chars", "_following_char", "_prefix")

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._parts: list[str] = []
        self._remaining_chars = _MARKDOWN_PREFIX_CHARS
        self._following_char: str | None = None
        self._prefix: str | None = None

    def update(self, chunk: bytes) -> None:
        # Retaining no more text must not skip UTF-8 validation.
        text = self._decoder.decode(chunk)

        if not self._remaining_chars:
            if self._following_char is None and text:
                self._following_char = text[0]

            return

        prefix = text[: self._remaining_chars]
        self._parts.append(prefix)
        self._remaining_chars -= len(prefix)

        if len(prefix) < len(text):
            self._following_char = text[len(prefix)]

    def finish(self) -> None:
        """Validate EOF and publish only complete retained lines or a true EOF line."""
        _ = self._decoder.decode(b"", final=True)

        prefix = "".join(self._parts)
        if (
            self._following_char is not None
            and self._following_char not in _LINE_BREAKS
            and prefix[-1] not in _LINE_BREAKS
        ):
            # The retention cap is not EOF: omit a line that continues beyond it.
            last_line = prefix.splitlines(keepends=True)[-1]
            prefix = prefix[: -len(last_line)]

        self._prefix = prefix
        self._parts.clear()

    @property
    def prefix(self) -> str | None:
        """Return None until successful EOF, including when no regular file was selected."""
        return self._prefix


def _inspect_skill_root(pinned_fd: int) -> tuple[bytes, str | None]:
    """Select root-only metadata while using the shared directory fold."""
    prefix_collector = _Utf8PrefixCollector()

    def inspect_child(parent_fd: int, name: str) -> bytes:
        selected = prefix_collector if name == "SKILL.md" else None
        return _inspect_entry(parent_fd, name, prefix_collector=selected)

    return _inspect_directory(pinned_fd, inspect_child), prefix_collector.prefix


def _inspect_directory(pinned_fd: int, inspect_child: Callable[[int, str], bytes]) -> bytes:
    """Process every child synchronously and combine its completed node digest."""
    with _open_checked_entry(pinned_fd, directory=True) as (readable_fd, mode):
        children = ((name, inspect_child(readable_fd, name)) for name in os.listdir(readable_fd))

        return directory_node_digest(children, mode=mode)


def _inspect_entry(
    parent_fd: int, name: str, *, prefix_collector: _Utf8PrefixCollector | None = None
) -> bytes:
    """Own one entry pin, classify it, and complete its directory or file operation."""
    pinned_fd = os.open(name, _PIN_ENTRY_FLAGS, dir_fd=parent_fd)

    try:
        state = os.fstat(pinned_fd)
        if stat.S_ISDIR(state.st_mode):
            return _inspect_directory(pinned_fd, _inspect_entry)

        if not stat.S_ISREG(state.st_mode):
            raise UnsafeTreeError(_UNSUPPORTED_ENTRY.format(name=name))

        with _open_checked_entry(pinned_fd, directory=False) as (readable_fd, mode):
            hasher = hashlib.sha256()
            consumers = (
                (hasher.update,)
                if prefix_collector is None
                else (hasher.update, prefix_collector.update)
            )

            _process_chunks(_read_chunks(readable_fd), *consumers)

            if prefix_collector is not None:
                prefix_collector.finish()

            return file_node_digest(hasher.digest(), mode=mode)
    finally:
        os.close(pinned_fd)


def _process_chunks(chunks: Iterable[bytes], *consumers: Callable[[bytes], None]) -> None:
    """Deliver every original chunk to all consumers synchronously through EOF."""
    for chunk in chunks:
        for consume in consumers:
            consume(chunk)


def _read_chunks(fd: int) -> Iterator[bytes]:
    """Stream the complete original bytes without interpreting them."""
    while chunk := os.read(fd, _READ_CHUNK_BYTES):
        yield chunk


@contextmanager
def _open_checked_entry(pinned_fd: int, *, directory: bool) -> Generator[tuple[int, int]]:
    """Borrow a readable pinned entry; check its mode and stability, then close it."""
    # Reopen the held inode, not its Source pathname. Nonblocking protects special types.
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY

    readable_fd = os.open(f"/proc/self/fd/{pinned_fd}", flags)

    try:
        initial_state = os.fstat(readable_fd)
        pinned_state = os.fstat(pinned_fd)
        if (initial_state.st_dev, initial_state.st_ino) != (
            pinned_state.st_dev,
            pinned_state.st_ino,
        ):
            raise ChangedTreeError(_ENTRY_REPLACED)

        if not directory and not stat.S_ISREG(initial_state.st_mode):
            raise ChangedTreeError(_ENTRY_TYPE_CHANGED)

        mode = _permission_mode(initial_state)

        yield readable_fd, mode

        _check_unchanged(initial_state, os.fstat(readable_fd))
    finally:
        os.close(readable_fd)


def _permission_mode(state: os.stat_result) -> int:
    """Return ordinary permission bits or refuse special mode bits."""
    mode = stat.S_IMODE(state.st_mode)
    if mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX):
        raise UnsafeTreeError(_UNSUPPORTED_MODE_BITS)

    return mode


def _check_unchanged(before: os.stat_result, after: os.stat_result) -> None:
    """Refuse a file or directory that changed while its bytes were inspected."""
    if (
        before.st_dev,
        before.st_ino,
        before.st_mode,
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    ) != (
        after.st_dev,
        after.st_ino,
        after.st_mode,
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ):
        raise ChangedTreeError(_ENTRY_CHANGED)
