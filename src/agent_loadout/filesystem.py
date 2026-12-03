"""Inspect trees through pinned, no-follow descriptors with caller-owned processing.

Keep descriptor cleanup in each owning frame: entering another Python context or helper
after acquisition can exhaust recursion before the descriptor is protected or closed.
"""

import errno
import os
import stat
import sys
from abc import abstractmethod
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from typing import Protocol

from .path_syntax import parse_absolute, parse_relative

_READ_CHUNK_BYTES = 1024 * 1024

_PIN_DIRECTORY_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_PIN_ENTRY_FLAGS = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC

_UTF8_FILESYSTEM_REQUIRED = (
    "Filesystem inspection requires UTF-8 filename encoding with surrogateescape; "
    "restart Python with -X utf8 or PYTHONUTF8=1"
)

_ABSOLUTE_ROOT_REQUIRED = "expected a normalised absolute Directory root"
_RELATIVE_SKILL_PATH_REQUIRED = "expected a normalised relative Skill path"
_UNSAFE_DIRECTORY_PATH = "Directory path contains a link or non-directory"
_DIRECTORY_SELECTION_CHANGED = "selected directory path changed during inspection"

_UNSUPPORTED_ENTRY = "Skill tree contains a link or unsupported entry: {name!a}"
_ENTRY_REPLACED = "filesystem entry was replaced during inspection"
_ENTRY_TYPE_CHANGED = "filesystem entry changed type during inspection"
_UNSUPPORTED_MODE_BITS = "Skill tree contains unsupported mode bits"
_ENTRY_CHANGED = "filesystem entry changed during inspection"


class UnsupportedRuntimeError(Exception):
    """Native filename handling does not satisfy the supported runtime contract."""


class UnsafeTreeError(Exception):
    """A link, unsupported entry or mode, or path escape was encountered."""


class ChangedTreeError(Exception):
    """A filesystem entry changed while it was being inspected."""


class FileConsumer[Result](Protocol):
    """Consume original file bytes and finish only after successful EOF."""

    __slots__ = ()

    @abstractmethod
    def update(self, chunk: bytes, /) -> None: ...

    @abstractmethod
    def finish(self) -> Result: ...


class DirectoryConsumer[Result](Protocol):
    """Combine completed child results and finish after every child was inspected."""

    __slots__ = ()

    @abstractmethod
    def add(self, name: str, value: Result, /) -> None: ...

    @abstractmethod
    def finish(self) -> Result: ...


@contextmanager
def open_directory_root(root: str) -> Generator[int]:
    """Hold a real absolute root reached without following any path component."""
    _require_utf8_runtime()
    path = parse_absolute(root)
    if path is None:
        raise UnsafeTreeError(_ABSOLUTE_ROOT_REQUIRED)

    components = path.parts[1:]
    with _open_pinned_directory_path(None, components) as pinned_fd:
        yield pinned_fd


def inspect_tree[Result](
    root_fd: int,
    relative_path: str,
    *,
    file_consumer_factory: Callable[[str, int, bool], FileConsumer[Result]],
    directory_consumer_factory: Callable[[int], DirectoryConsumer[Result]],
) -> Result:
    """
    Inspect a checked tree with fresh, single-use file and directory consumers.

    Factories receive checked permission modes. File factories also receive the
    entry name and whether it is an immediate child of the selected tree root.
    The root descriptor is borrowed; inspection owns and closes its duplicate.
    Children complete in native directory order before their parent finishes.
    A finish result is returned only after its checked scope verifies stability.
    Unless the selection is '.', reopen each component without following links
    from the borrowed root and confirm the directory while its original pin is live.
    Processing exceptions propagate without a Skill-specific interpretation.
    Secondary native close failures become notes on the original exception.
    """
    _require_utf8_runtime()
    path = parse_relative(relative_path)
    if path is None:
        raise UnsafeTreeError(_RELATIVE_SKILL_PATH_REQUIRED)

    components = path.parts
    with _open_pinned_directory_path(root_fd, components) as pinned_fd:
        result = _inspect_directory(
            pinned_fd,
            file_consumer_factory=file_consumer_factory,
            directory_consumer_factory=directory_consumer_factory,
            is_root=True,
        )
        if components:
            with _open_pinned_directory_path(root_fd, components) as reopened_fd:
                if not os.path.samestat(os.fstat(pinned_fd), os.fstat(reopened_fd)):
                    raise ChangedTreeError(_DIRECTORY_SELECTION_CHANGED)

    return result


def _require_utf8_runtime() -> None:
    if (
        sys.getfilesystemencoding() != "utf-8"
        or sys.getfilesystemencodeerrors() != "surrogateescape"
    ):
        raise UnsupportedRuntimeError(_UTF8_FILESYSTEM_REQUIRED)


@contextmanager
def _open_pinned_directory_path(root_fd: int | None, components: tuple[str, ...]) -> Generator[int]:
    """Own the traversal pins, starting at '/' or a duplicate of the borrowed root."""
    pinned_fd = os.open("/", _PIN_DIRECTORY_FLAGS) if root_fd is None else os.dup(root_fd)
    primary: BaseException | None = None

    try:
        for component in components:
            next_fd = _pin_directory(component, pinned_fd)
            previous_fd = pinned_fd
            pinned_fd = next_fd
            os.close(previous_fd)

        yield pinned_fd
    except BaseException as exc:
        primary = exc
        raise
    finally:
        try:
            os.close(pinned_fd)
        except OSError as exc:
            if primary is None:
                raise
            BaseException.add_note(primary, f"Descriptor {pinned_fd} close failed: {exc}")


def _pin_directory(name: str, parent_fd: int) -> int:
    try:
        return os.open(name, _PIN_DIRECTORY_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafeTreeError(_UNSAFE_DIRECTORY_PATH) from exc

        raise


def _inspect_directory[Result](
    pinned_fd: int,
    *,
    file_consumer_factory: Callable[[str, int, bool], FileConsumer[Result]],
    directory_consumer_factory: Callable[[int], DirectoryConsumer[Result]],
    is_root: bool,
) -> Result:
    """Inspect every child independently of the consumer's result aggregation."""
    with _open_checked_entry(pinned_fd, directory=True) as (readable_fd, mode):
        consumer = directory_consumer_factory(mode)
        for name in os.listdir(readable_fd):
            value = _inspect_entry(
                readable_fd,
                name,
                file_consumer_factory=file_consumer_factory,
                directory_consumer_factory=directory_consumer_factory,
                is_root_entry=is_root,
            )
            consumer.add(name, value)

        return consumer.finish()


def _inspect_entry[Result](
    parent_fd: int,
    name: str,
    *,
    file_consumer_factory: Callable[[str, int, bool], FileConsumer[Result]],
    directory_consumer_factory: Callable[[int], DirectoryConsumer[Result]],
    is_root_entry: bool,
) -> Result:
    """Own one entry pin, classify it, and complete its directory or file operation."""
    primary: BaseException | None = None
    pinned_fd = os.open(name, _PIN_ENTRY_FLAGS, dir_fd=parent_fd)

    try:
        state = os.fstat(pinned_fd)
        if stat.S_ISDIR(state.st_mode):
            return _inspect_directory(
                pinned_fd,
                file_consumer_factory=file_consumer_factory,
                directory_consumer_factory=directory_consumer_factory,
                is_root=False,
            )

        if not stat.S_ISREG(state.st_mode):
            raise UnsafeTreeError(_UNSUPPORTED_ENTRY.format(name=name))

        with _open_checked_entry(pinned_fd, directory=False) as (readable_fd, mode):
            consumer = file_consumer_factory(name, mode, is_root_entry)
            for chunk in _read_chunks(readable_fd):
                consumer.update(chunk)

            return consumer.finish()
    except BaseException as exc:
        primary = exc
        raise
    finally:
        try:
            os.close(pinned_fd)
        except OSError as exc:
            if primary is None:
                raise
            BaseException.add_note(primary, f"Descriptor {pinned_fd} close failed: {exc}")


def _read_chunks(fd: int) -> Iterator[bytes]:
    """Stream the complete original bytes without interpreting them."""
    while chunk := os.read(fd, _READ_CHUNK_BYTES):
        yield chunk


@contextmanager
def _open_checked_entry(pinned_fd: int, *, directory: bool) -> Generator[tuple[int, int]]:
    """Borrow a readable pinned entry; check its mode and stability, then close it."""
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK  # Avoid blocking on special entries.
    if directory:
        flags |= os.O_DIRECTORY

    primary: BaseException | None = None
    readable_fd = os.open(f"/proc/self/fd/{pinned_fd}", flags)  # Never reopen the Source path.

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

        mode = _checked_permission_mode(initial_state)

        yield readable_fd, mode

        _check_unchanged(initial_state, os.fstat(readable_fd))
    except BaseException as exc:
        primary = exc
        raise
    finally:
        try:
            os.close(readable_fd)
        except OSError as exc:
            if primary is None:
                raise
            BaseException.add_note(primary, f"Descriptor {readable_fd} close failed: {exc}")


def _checked_permission_mode(state: os.stat_result) -> int:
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
