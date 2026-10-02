"""Read selected Directory trees through pinned, no-follow descriptors."""

import codecs
import errno
import os
import stat
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import PurePosixPath

from .integrity import directory_digest, file_digest_chunks

_CHUNK_SIZE = 1024 * 1024
_FRONTMATTER_CHARS = 65_536
_DIRECTORY_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_ENTRY_FLAGS = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC


class UnsafeTreeError(Exception):
    """A link, unsupported entry or mode, or path escape was encountered."""


class ChangedTreeError(Exception):
    """A filesystem entry changed while it was being inspected."""


@contextmanager
def directory_root(root: str) -> Generator[int]:
    """Hold a real absolute root reached without following any path component."""
    path = PurePosixPath(root)
    if (
        not path.is_absolute()
        or root.startswith("//")
        or ".." in path.parts
        or "\\" in root
        or "\x00" in root
        or str(path) != root
    ):
        raise UnsafeTreeError("expected a normalised absolute Directory root")

    fd = os.open("/", _DIRECTORY_FLAGS)
    try:
        for component in path.parts[1:]:
            next_fd = _open_directory(component, fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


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
        raise UnsafeTreeError("expected a normalised relative Skill path")

    fd = os.dup(root_fd)
    try:
        for component in path.parts:
            next_fd = _open_directory(component, fd)
            os.close(fd)
            fd = next_fd

        digest, frontmatter = _inspect_skill_root(fd)
    except RecursionError as exc:
        raise UnsafeTreeError("Skill tree exceeds supported nesting depth") from exc
    finally:
        os.close(fd)

    return digest.hex(), frontmatter


def _inspect_skill_root(path_fd: int) -> tuple[bytes, str | None]:
    """Inspect root SKILL.md and combine all immediate child digests."""
    with _open_checked_entry(path_fd, directory=True) as (fd, mode):
        children: list[tuple[str, bytes]] = []
        frontmatter: str | None = None

        for name in os.listdir(fd):
            if name == "SKILL.md":
                child_hash, frontmatter = _inspect_skill_markdown_entry(fd)
            else:
                child_hash = _hash_directory_entry(fd, name)
            children.append((name, child_hash))

        return directory_digest(mode, children), frontmatter


def _inspect_skill_markdown_entry(parent_fd: int) -> tuple[bytes, str | None]:
    """Pin root SKILL.md; inspect a regular file or safely hash another type."""
    child_fd = os.open("SKILL.md", _ENTRY_FLAGS, dir_fd=parent_fd)
    try:
        if stat.S_ISREG(os.fstat(child_fd).st_mode):
            return _read_and_hash_skill_markdown(child_fd)
        return _hash_pinned_entry(child_fd, "SKILL.md"), None
    finally:
        os.close(child_fd)


def _read_and_hash_skill_markdown(path_fd: int) -> tuple[bytes, str]:
    """Hash all SKILL.md bytes and retain a bounded prefix from that same read."""
    with _open_checked_entry(path_fd, directory=False) as (fd, mode):
        prefix_parts: list[str] = []

        def markdown_chunks() -> Iterator[bytes]:
            decoder = codecs.getincrementaldecoder("utf-8")()
            remaining = _FRONTMATTER_CHARS
            for chunk in _read_chunks(fd):
                text = decoder.decode(chunk)
                if remaining:
                    prefix = text[:remaining]
                    prefix_parts.append(prefix)
                    remaining -= len(prefix)
                yield chunk
            _ = decoder.decode(b"", final=True)

        digest = file_digest_chunks(mode, markdown_chunks())
        return digest, "".join(prefix_parts)


def _hash_directory(path_fd: int) -> bytes:
    """Hash a directory subtree without interpreting any file contents."""
    with _open_checked_entry(path_fd, directory=True) as (fd, mode):
        children: list[tuple[str, bytes]] = []

        for name in os.listdir(fd):
            children.append((name, _hash_directory_entry(fd, name)))

        return directory_digest(mode, children)


def _hash_directory_entry(parent_fd: int, name: str) -> bytes:
    """Pin a directory entry, hash its file or subtree, and close its descriptor."""
    child_fd = os.open(name, _ENTRY_FLAGS, dir_fd=parent_fd)
    try:
        return _hash_pinned_entry(child_fd, name)
    finally:
        os.close(child_fd)


def _hash_pinned_entry(path_fd: int, name: str) -> bytes:
    """Dispatch hashing by the type of an already pinned entry."""
    state = os.fstat(path_fd)
    if stat.S_ISDIR(state.st_mode):
        return _hash_directory(path_fd)
    if stat.S_ISREG(state.st_mode):
        return _hash_regular_file(path_fd)
    raise UnsafeTreeError(f"Skill tree contains a link or unsupported entry: {name!a}")


def _hash_regular_file(path_fd: int) -> bytes:
    """Hash the complete contents and mode of a pinned regular file."""
    with _open_checked_entry(path_fd, directory=False) as (fd, mode):
        return file_digest_chunks(mode, _read_chunks(fd))


def _read_chunks(fd: int) -> Iterator[bytes]:
    """Stream the complete original bytes without interpreting them."""
    while chunk := os.read(fd, _CHUNK_SIZE):
        yield chunk


def _open_directory(name: str, parent_fd: int) -> int:
    try:
        return os.open(name, _DIRECTORY_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafeTreeError("Directory path contains a link or non-directory") from exc
        raise


@contextmanager
def _open_checked_entry(path_fd: int, *, directory: bool) -> Generator[tuple[int, int]]:
    """Borrow a readable pinned entry; check its mode and stability, then close it."""
    # Reopen the held inode, not its Source pathname. Nonblocking protects special types.
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY
    fd = os.open(f"/proc/self/fd/{path_fd}", flags)
    try:
        before = os.fstat(fd)
        pinned = os.fstat(path_fd)
        if (before.st_dev, before.st_ino) != (pinned.st_dev, pinned.st_ino):
            raise ChangedTreeError("filesystem entry was replaced during inspection")
        if not directory and not stat.S_ISREG(before.st_mode):
            raise ChangedTreeError("filesystem entry changed type during inspection")
        mode = _check_mode(before)
        yield fd, mode
        _check_unchanged(before, os.fstat(fd))
    finally:
        os.close(fd)


def _check_mode(state: os.stat_result) -> int:
    """Return ordinary permission bits or refuse special mode bits."""
    mode = stat.S_IMODE(state.st_mode)
    if mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX):
        raise UnsafeTreeError("Skill tree contains unsupported mode bits")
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
        raise ChangedTreeError("filesystem entry changed during inspection")
