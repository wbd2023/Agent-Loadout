"""
Inspect, copy, and atomically update trees and files through no-follow descriptors.

Keep descriptor cleanup in each owning frame: entering another Python context or helper after
acquisition can exhaust recursion before the descriptor is protected or closed.
"""

import errno
import os
import secrets
import stat
import sys
from abc import abstractmethod
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..core.path_syntax import parse_absolute, parse_relative

_READ_CHUNK_BYTES = 1024 * 1024

_PIN_DIRECTORY_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_PIN_ENTRY_FLAGS = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
_READ_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_READ_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_WRITE_NEW_FLAGS = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC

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
_UNREADABLE_COPY_MODE = "copied entry mode is not readable by its owner"
_REGULAR_FILE_REQUIRED = "expected a regular file without following links"
_REAL_DIRECTORY_REQUIRED = "expected a real directory without following links"


class UnsupportedRuntimeError(Exception):
    """
    Native filename handling does not satisfy the supported runtime contract.
    """


class UnsafeTreeError(Exception):
    """
    A link, unsupported entry or mode, or path escape was encountered.
    """


class ChangedTreeError(Exception):
    """
    A filesystem entry changed while it was being inspected.
    """


class FileConsumer[Result](Protocol):
    """
    Consume original file bytes and finish only after successful EOF.
    """

    __slots__ = ()

    @abstractmethod
    def update(self, chunk: bytes, /) -> None: ...

    @abstractmethod
    def finish(self) -> Result: ...


class DirectoryConsumer[Result](Protocol):
    """
    Combine completed child results and finish after every child was inspected.
    """

    __slots__ = ()

    @abstractmethod
    def add(self, name: str, value: Result, /) -> None: ...

    @abstractmethod
    def finish(self) -> Result: ...


@contextmanager
def open_directory_root(root: str) -> Generator[int]:
    """
    Hold a real absolute root reached without following any path component.
    """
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

    Factories receive checked permission modes. File factories also receive the entry name and
    whether it is an immediate child of the selected tree root. The root descriptor is borrowed;
    inspection owns and closes its duplicate. Children complete in native directory order before
    their parent finishes. A finish result is returned only after its checked scope verifies
    stability. Unless the selection is '.', reopen each component without following links from the
    borrowed root and confirm the directory while its original pin is live. Processing exceptions
    propagate without a Skill-specific interpretation. Secondary native close failures become notes
    on the original exception.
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


def copy_tree[Result](
    root_fd: int,
    relative_path: str,
    destination: Path,
    *,
    file_consumer_factory: Callable[[str, int, bool], FileConsumer[Result]],
    directory_consumer_factory: Callable[[int], DirectoryConsumer[Result]],
) -> Result:
    """
    Copy a checked tree into a new destination directory while streaming to consumers.

    Destination must not already exist; its parent must be an existing real directory. File and
    directory permissions are preserved after children are written and synced.
    """
    _require_utf8_runtime()
    path = parse_relative(relative_path)
    if path is None:
        raise UnsafeTreeError(_RELATIVE_SKILL_PATH_REQUIRED)

    components = path.parts
    parent_fd = os.open(destination.parent, _READ_DIR_FLAGS)
    try:
        with _open_pinned_directory_path(root_fd, components) as pinned_fd:
            result = _copy_directory(
                pinned_fd,
                parent_fd,
                destination.name,
                file_consumer_factory=file_consumer_factory,
                directory_consumer_factory=directory_consumer_factory,
                is_root=True,
            )
            if components:
                with _open_pinned_directory_path(root_fd, components) as reopened_fd:
                    if not os.path.samestat(os.fstat(pinned_fd), os.fstat(reopened_fd)):
                        raise ChangedTreeError(_DIRECTORY_SELECTION_CHANGED)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)

    return result


def scan_directory_skills(root_fd: int) -> tuple[str, ...]:
    """
    Discover relative paths of Skill roots (directories containing a regular SKILL.md).

    Stops descending once a Skill root is found so nested files remain payload. Refuses symlinks and
    unsupported entry types along the discovery walk.
    """
    _require_utf8_runtime()
    found: list[str] = []
    with _open_pinned_directory_path(root_fd, ()) as pinned_fd:
        _scan_skills_directory(pinned_fd, (), found)

    found.sort()
    return tuple(found)


def ensure_directory(path: Path, *, mode: int = 0o700) -> None:
    """
    Create missing directories and require the leaf to be a real directory.
    """
    path.mkdir(mode=mode, parents=True, exist_ok=True)
    state = os.lstat(path)
    if not stat.S_ISDIR(state.st_mode):
        raise OSError(errno.ENOTDIR, _REAL_DIRECTORY_REQUIRED, str(path))


def read_bytes_no_follow(path: Path) -> bytes:
    """
    Read a complete regular file without following a symlink at the leaf.
    """
    fd = os.open(path, _READ_FILE_FLAGS)
    try:
        state = os.fstat(fd)
        if not stat.S_ISREG(state.st_mode):
            raise OSError(errno.EINVAL, _REGULAR_FILE_REQUIRED, str(path))

        chunks: list[bytes] = []
        for chunk in _read_chunks(fd):
            chunks.append(chunk)

        return b"".join(chunks)
    finally:
        os.close(fd)


def write_bytes_atomic(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    """
    Write bytes to a sibling temporary file, fsync, atomically replace, and sync parent.
    """
    parent_fd = os.open(path.parent, _READ_DIR_FLAGS)
    temp_name = f".{path.name}.{secrets.token_hex(8)}.tmp"
    created = False

    try:
        fd = os.open(temp_name, _WRITE_NEW_FLAGS, mode, dir_fd=parent_fd)
        created = True
        try:
            _write_all(fd, data)
            os.fchmod(fd, mode)
            os.fsync(fd)
        finally:
            os.close(fd)

        os.replace(temp_name, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        created = False
        os.fsync(parent_fd)
    except BaseException:
        if created:
            with suppress(OSError):
                os.unlink(temp_name, dir_fd=parent_fd)
        raise
    finally:
        os.close(parent_fd)


def replace_symlink_atomic(link_path: Path, target: str) -> None:
    """
    Atomically create or replace a symlink via a sibling temporary link and sync parent.
    """
    parent_fd = os.open(link_path.parent, _READ_DIR_FLAGS)
    temp_name = f".{link_path.name}.{secrets.token_hex(8)}.lnk"
    created = False

    try:
        os.symlink(target, temp_name, dir_fd=parent_fd)
        created = True
        os.replace(temp_name, link_path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        created = False
        os.fsync(parent_fd)
    except BaseException:
        if created:
            with suppress(OSError):
                os.unlink(temp_name, dir_fd=parent_fd)
        raise
    finally:
        os.close(parent_fd)


@dataclass(frozen=True, slots=True)
class ObservedCurrent:
    """
    Live Publication and Generation targeted by data_root/current.
    """

    publication_id: str | None
    generation_id: str


def read_current_target(current_path: Path, publications_dir: Path) -> ObservedCurrent | None:
    """
    Read data_root/current -> publications/<pub> -> ../generations/<gen> (or legacy link).

    Returns None when current_path does not exist. Raises ValueError for an unexpected symlink
    target (with the offending path and target attached) or OSError on read failure.
    """
    try:
        target = os.readlink(current_path)
    except FileNotFoundError:
        return None

    pub_prefix = "publications/"
    if target.startswith(pub_prefix):
        pub_id = target.removeprefix(pub_prefix)
        if not pub_id or "/" in pub_id:
            raise ValueError(str(current_path), target)
        pub_link = publications_dir / pub_id
        gen_target = os.readlink(pub_link)
        gen_prefix = "../generations/"
        gen_id = gen_target.removeprefix(gen_prefix)
        if not gen_target.startswith(gen_prefix) or not gen_id or "/" in gen_id:
            raise ValueError(str(pub_link), gen_target)
        return ObservedCurrent(publication_id=pub_id, generation_id=gen_id)

    legacy_prefix = "generations/"
    if target.startswith(legacy_prefix):
        gen_id = target.removeprefix(legacy_prefix)
        if not gen_id or "/" in gen_id:
            raise ValueError(str(current_path), target)
        return ObservedCurrent(publication_id=None, generation_id=gen_id)

    raise ValueError(str(current_path), target)


def remove_tree_no_follow(path: Path) -> None:
    """
    Remove a real directory tree iteratively without following symlinks.
    """
    parent_fd = os.open(path.parent, _READ_DIR_FLAGS)
    try:
        _remove_directory_at(parent_fd, path.name)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)


def freeze_tree_read_only(root: Path) -> None:
    """
    Strip all write bits bottom-up across a real directory tree without following symlinks.
    """
    with open_directory_root(str(root)) as root_fd:
        _freeze_directory_fd(root_fd)


def _freeze_directory_fd(pinned_fd: int) -> None:
    readable_fd = os.open(f"/proc/self/fd/{pinned_fd}", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        dir_mode = stat.S_IMODE(os.fstat(readable_fd).st_mode)
        for name in os.listdir(readable_fd):
            child_fd = os.open(name, _PIN_ENTRY_FLAGS, dir_fd=readable_fd)
            try:
                child_state = os.fstat(child_fd)
                if stat.S_ISDIR(child_state.st_mode):
                    _freeze_directory_fd(child_fd)
                elif stat.S_ISREG(child_state.st_mode):
                    child_mode = stat.S_IMODE(child_state.st_mode)
                    frozen_mode = child_mode & ~0o222
                    if frozen_mode != child_mode:
                        os.chmod(f"/proc/self/fd/{child_fd}", frozen_mode)
            finally:
                os.close(child_fd)

        frozen_dir_mode = dir_mode & ~0o222
        if frozen_dir_mode != dir_mode:
            os.fchmod(readable_fd, frozen_dir_mode)
    finally:
        os.close(readable_fd)


def _require_utf8_runtime() -> None:
    if (
        sys.getfilesystemencoding() != "utf-8"
        or sys.getfilesystemencodeerrors() != "surrogateescape"
    ):
        raise UnsupportedRuntimeError(_UTF8_FILESYSTEM_REQUIRED)


@contextmanager
def _open_pinned_directory_path(root_fd: int | None, components: tuple[str, ...]) -> Generator[int]:
    """
    Own the traversal pins, starting at '/' or a duplicate of the borrowed root.
    """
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
    """
    Inspect every child independently of the consumer's result aggregation.
    """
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
    """
    Own one entry pin, classify it, and complete its directory or file operation.
    """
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


def _copy_directory[Result](
    pinned_fd: int,
    dest_parent_fd: int,
    dest_name: str,
    *,
    file_consumer_factory: Callable[[str, int, bool], FileConsumer[Result]],
    directory_consumer_factory: Callable[[int], DirectoryConsumer[Result]],
    is_root: bool,
) -> Result:
    with _open_checked_entry(pinned_fd, directory=True) as (readable_fd, mode):
        if mode & 0o500 != 0o500:
            raise UnsafeTreeError(_UNREADABLE_COPY_MODE)

        os.mkdir(dest_name, 0o700, dir_fd=dest_parent_fd)
        dest_fd = os.open(dest_name, _READ_DIR_FLAGS, dir_fd=dest_parent_fd)
        try:
            consumer = directory_consumer_factory(mode)
            for name in os.listdir(readable_fd):
                value = _copy_entry(
                    readable_fd,
                    name,
                    dest_fd,
                    file_consumer_factory=file_consumer_factory,
                    directory_consumer_factory=directory_consumer_factory,
                    is_root_entry=is_root,
                )
                consumer.add(name, value)

            os.fchmod(dest_fd, mode)
            os.fsync(dest_fd)
            return consumer.finish()
        finally:
            os.close(dest_fd)


def _copy_entry[Result](
    parent_fd: int,
    name: str,
    dest_parent_fd: int,
    *,
    file_consumer_factory: Callable[[str, int, bool], FileConsumer[Result]],
    directory_consumer_factory: Callable[[int], DirectoryConsumer[Result]],
    is_root_entry: bool,
) -> Result:
    primary: BaseException | None = None
    pinned_fd = os.open(name, _PIN_ENTRY_FLAGS, dir_fd=parent_fd)

    try:
        state = os.fstat(pinned_fd)
        if stat.S_ISDIR(state.st_mode):
            return _copy_directory(
                pinned_fd,
                dest_parent_fd,
                name,
                file_consumer_factory=file_consumer_factory,
                directory_consumer_factory=directory_consumer_factory,
                is_root=False,
            )

        if not stat.S_ISREG(state.st_mode):
            raise UnsafeTreeError(_UNSUPPORTED_ENTRY.format(name=name))

        with _open_checked_entry(pinned_fd, directory=False) as (readable_fd, mode):
            if mode & 0o400 != 0o400:
                raise UnsafeTreeError(_UNREADABLE_COPY_MODE)

            consumer = file_consumer_factory(name, mode, is_root_entry)
            out_fd = os.open(name, _WRITE_NEW_FLAGS, 0o600, dir_fd=dest_parent_fd)
            try:
                for chunk in _read_chunks(readable_fd):
                    _write_all(out_fd, chunk)
                    consumer.update(chunk)

                os.fchmod(out_fd, mode)
                os.fsync(out_fd)
            finally:
                os.close(out_fd)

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


def _scan_skills_directory(pinned_fd: int, parts: tuple[str, ...], found: list[str]) -> None:
    with _open_checked_entry(pinned_fd, directory=True) as (readable_fd, _mode):
        names = os.listdir(readable_fd)
        if "SKILL.md" in names:
            markdown_fd = os.open("SKILL.md", _PIN_ENTRY_FLAGS, dir_fd=readable_fd)
            try:
                if stat.S_ISREG(os.fstat(markdown_fd).st_mode):
                    found.append("/".join(parts) if parts else ".")
                    return
            finally:
                os.close(markdown_fd)

        for name in names:
            child_fd = os.open(name, _PIN_ENTRY_FLAGS, dir_fd=readable_fd)
            try:
                child_mode = os.fstat(child_fd).st_mode
                if stat.S_ISDIR(child_mode):
                    _scan_skills_directory(child_fd, (*parts, name), found)
                elif not stat.S_ISREG(child_mode):
                    raise UnsafeTreeError(_UNSUPPORTED_ENTRY.format(name=name))
            finally:
                os.close(child_fd)


def _remove_directory_at(root_parent_fd: int, root_name: str) -> None:
    stack: list[tuple[int, str, int, Iterator[str]]] = []

    try:
        _push_removal_directory(stack, root_parent_fd, root_name)
        while stack:
            parent_fd, name, dir_fd, names = stack[-1]
            child = next(names, None)
            if child is None:
                stack.pop()
                os.close(dir_fd)
                os.rmdir(name, dir_fd=parent_fd)
                continue

            child_state = os.lstat(child, dir_fd=dir_fd)
            if stat.S_ISDIR(child_state.st_mode):
                _push_removal_directory(stack, dir_fd, child)
            else:
                os.unlink(child, dir_fd=dir_fd)
    except BaseException:
        for _, _, dir_fd, _ in reversed(stack):
            with suppress(OSError):
                os.close(dir_fd)
        raise


def _push_removal_directory(
    stack: list[tuple[int, str, int, Iterator[str]]], parent_fd: int, name: str
) -> None:
    """
    Own the descriptor until the removal stack takes it.
    """
    dir_fd = _open_removable_directory(parent_fd, name)
    try:
        stack.append((parent_fd, name, dir_fd, iter(os.listdir(dir_fd))))
    except BaseException as primary:
        try:
            os.close(dir_fd)
        except OSError as exc:
            BaseException.add_note(primary, f"Descriptor {dir_fd} close failed: {exc}")
        raise


def _open_removable_directory(parent_fd: int, name: str) -> int:
    pinned_fd = os.open(name, _PIN_DIRECTORY_FLAGS, dir_fd=parent_fd)
    try:
        state = os.fstat(pinned_fd)
        mode = stat.S_IMODE(state.st_mode)
        if mode & 0o700 != 0o700:
            os.chmod(f"/proc/self/fd/{pinned_fd}", mode | 0o700)
        return os.open(f"/proc/self/fd/{pinned_fd}", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    finally:
        os.close(pinned_fd)


def _read_chunks(fd: int) -> Iterator[bytes]:
    """
    Stream the complete original bytes without interpreting them.
    """
    while chunk := os.read(fd, _READ_CHUNK_BYTES):
        yield chunk


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])


@contextmanager
def _open_checked_entry(pinned_fd: int, *, directory: bool) -> Generator[tuple[int, int]]:
    """
    Borrow a readable pinned entry; check its mode and stability, then close it.
    """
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
    """
    Return ordinary permission bits or refuse special mode bits.
    """
    mode = stat.S_IMODE(state.st_mode)
    if mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX):
        raise UnsafeTreeError(_UNSUPPORTED_MODE_BITS)

    return mode


def _check_unchanged(before: os.stat_result, after: os.stat_result) -> None:
    """
    Refuse a file or directory that changed while its bytes were inspected.
    """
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
