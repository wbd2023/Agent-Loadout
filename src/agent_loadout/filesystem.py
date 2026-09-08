from __future__ import annotations

import ctypes
import json
import os
import shutil
import stat
import uuid
from pathlib import Path

from .errors import LoadoutError
from .integrity import directory_digest, file_digest_chunks, hex_digest, symlink_digest
from .model import JsonObject

_CHUNK_SIZE = 1024 * 1024
_RENAME_NOREPLACE = 1
_RENAME_EXCHANGE = 2
_AT_FDCWD = -100


def stat_entry(path: Path, description: str) -> os.stat_result:
    try:
        return os.lstat(path)
    except OSError as exc:
        raise LoadoutError(f"{description} is unavailable: {exc}") from exc


def require_directory(path: Path, description: str) -> None:
    if not stat.S_ISDIR(stat_entry(path, description).st_mode):
        raise LoadoutError(f"{description} must be a real directory")


def require_absent(path: Path, description: str) -> None:
    if os.path.lexists(path):
        raise LoadoutError(f"{description} must be absent: {path}")


def make_directory(path: Path, mode: int, *, parents: bool = False, exist_ok: bool = False) -> None:
    path.mkdir(mode=mode, parents=parents, exist_ok=exist_ok)
    os.chmod(path, mode)


def fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise LoadoutError("short write while recording loadout state")
        view = view[written:]


def write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        mode,
    )
    try:
        os.fchmod(fd, mode)
        write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    fsync_directory(path.parent)


def replace_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    temporary = path.parent / f".{path.name}.stage-{uuid.uuid4().hex}"
    try:
        write_bytes(temporary, data, mode)
        os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def read_bytes(path: Path, description: str) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise LoadoutError(f"{description} is unavailable: {exc}") from exc

    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise LoadoutError(f"{description} must be a regular file")
        chunks: list[bytes] = []
        while chunk := os.read(fd, _CHUNK_SIZE):
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_json(path: Path, description: str) -> tuple[bytes, JsonObject]:
    raw = read_bytes(path, description)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LoadoutError(f"{description} is malformed: {exc}") from exc
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise LoadoutError(f"{description} must be an object")
    return raw, value


def tree_hash(root: Path) -> str:
    root_fd = _open_path(root)
    try:
        state = os.fstat(root_fd)
        if not stat.S_ISDIR(state.st_mode):
            raise LoadoutError(f"{root} must be a real directory")
        return hex_digest(_directory_hash(root_fd, stat.S_IMODE(state.st_mode)))
    finally:
        os.close(root_fd)


def entry_hash(path: Path) -> str:
    fd = _open_path(path)
    try:
        state = os.fstat(fd)
        mode = stat.S_IMODE(state.st_mode)
        if stat.S_ISDIR(state.st_mode):
            digest = _directory_hash(fd, mode)
        elif stat.S_ISREG(state.st_mode):
            digest = _regular_hash(fd, mode)
        elif stat.S_ISLNK(state.st_mode):
            digest = symlink_digest(mode, _readlink_fd(fd))
        else:
            raise LoadoutError(f"unsupported publication entry: {path}")
        return hex_digest(digest)
    finally:
        os.close(fd)


def reject_tree_symlinks(root: Path, description: str) -> None:
    root_fd = _open_path(root)
    try:
        state = os.fstat(root_fd)
        if not stat.S_ISDIR(state.st_mode):
            raise LoadoutError(f"{description} must be a real directory")
        _reject_symlinks(root_fd, Path(description))
    finally:
        os.close(root_fd)


def copy_tree(source: Path, destination: Path) -> None:
    source_fd = _open_path(source)
    try:
        source_state = os.fstat(source_fd)
        if not stat.S_ISDIR(source_state.st_mode):
            raise LoadoutError("copy source must be a real directory")
        require_absent(destination, "copy destination")
        _copy_directory(source_fd, destination, stat.S_IMODE(source_state.st_mode))
    finally:
        os.close(source_fd)


def copy_entry(source: Path, destination: Path) -> None:
    source_fd = _open_path(source)
    try:
        source_state = os.fstat(source_fd)
        mode = stat.S_IMODE(source_state.st_mode)
        if stat.S_ISDIR(source_state.st_mode):
            require_absent(destination, "copy destination")
            _copy_directory(source_fd, destination, mode)
        elif stat.S_ISREG(source_state.st_mode):
            require_absent(destination, "copy destination")
            _copy_regular(source_fd, destination, mode)
        elif stat.S_ISLNK(source_state.st_mode):
            require_absent(destination, "copy destination")
            os.symlink(_readlink_fd(source_fd), destination)
            fsync_directory(destination.parent)
        else:
            raise LoadoutError(f"unsupported copy entry: {source}")
    finally:
        os.close(source_fd)


def remove_owned(path: Path) -> None:
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISDIR(mode):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def relative_link(link: Path, target: Path) -> None:
    value = os.path.relpath(target, link.parent)
    if os.path.isabs(value):
        raise LoadoutError("internal error: absolute runtime link")
    os.symlink(value, link)


def renameat2(first: Path, second: Path, flags: int) -> None:
    if os.lstat(first).st_dev != os.stat(second.parent).st_dev:
        raise LoadoutError(f"refusing cross-filesystem rename: {first} and {second}")

    try:
        operation = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError as exc:
        raise LoadoutError("renameat2 is required for safe publication") from exc

    operation.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    operation.restype = ctypes.c_int
    result = operation(_AT_FDCWD, os.fsencode(first), _AT_FDCWD, os.fsencode(second), flags)
    if result:
        error = ctypes.get_errno()
        raise LoadoutError(f"cannot atomically publish {second}: {os.strerror(error)}")

    fsync_directory(first.parent)
    if second.parent != first.parent:
        fsync_directory(second.parent)


def preserve_displaced(source: Path, destination: Path) -> None:
    require_absent(destination, "displaced publication")
    if os.lstat(source).st_dev == os.stat(destination.parent).st_dev:
        renameat2(source, destination, _RENAME_NOREPLACE)
        return

    copy_entry(source, destination)
    remove_owned(source)
    fsync_directory(source.parent)


def atomic_publish(staged: Path, live: Path, displaced: Path) -> None:
    require_absent(displaced, "displaced publication")
    if os.path.lexists(live):
        renameat2(staged, live, _RENAME_EXCHANGE)
        preserve_displaced(staged, displaced)
    else:
        renameat2(staged, live, _RENAME_NOREPLACE)


def restore_publication(backup: Path, live: Path, displaced: Path, staged: Path) -> None:
    copy_entry(backup, staged)
    atomic_publish(staged, live, displaced)


def _open_path(path: Path) -> int:
    flags = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        return os.open(path, flags)
    except OSError as exc:
        raise LoadoutError(f"cannot inspect {path}: {exc}") from exc


def _readable_fd(path_fd: int, *, directory: bool = False) -> int:
    flags = os.O_RDONLY | os.O_CLOEXEC
    if directory:
        flags |= os.O_DIRECTORY
    try:
        return os.open(f"/proc/self/fd/{path_fd}", flags)
    except OSError as exc:
        raise LoadoutError(f"cannot reopen stable filesystem entry: {exc}") from exc


def _readlink_fd(fd: int) -> str:
    try:
        return os.readlink("", dir_fd=fd)
    except OSError as exc:
        raise LoadoutError(f"cannot inspect symlink target: {exc}") from exc


def _regular_hash(path_fd: int, mode: int) -> bytes:
    fd = _readable_fd(path_fd)
    try:
        return file_digest_chunks(mode, _read_chunks(fd))
    finally:
        os.close(fd)


def _directory_hash(path_fd: int, mode: int) -> bytes:
    fd = _readable_fd(path_fd, directory=True)
    try:
        children: list[tuple[str, bytes]] = []
        for name in sorted(os.listdir(fd)):
            child_fd = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            try:
                state = os.fstat(child_fd)
                child_mode = stat.S_IMODE(state.st_mode)
                if stat.S_ISDIR(state.st_mode):
                    digest = _directory_hash(child_fd, child_mode)
                elif stat.S_ISREG(state.st_mode):
                    digest = _regular_hash(child_fd, child_mode)
                elif stat.S_ISLNK(state.st_mode):
                    digest = symlink_digest(child_mode, _readlink_fd(child_fd))
                else:
                    raise LoadoutError(f"unsupported entry in skill tree: {name}")
                children.append((name, digest))
            finally:
                os.close(child_fd)
        return directory_digest(mode, children)
    finally:
        os.close(fd)


def _reject_symlinks(path_fd: int, path: Path) -> None:
    fd = _readable_fd(path_fd, directory=True)
    try:
        for name in sorted(os.listdir(fd)):
            child_fd = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            try:
                state = os.fstat(child_fd)
                child = path / name
                if stat.S_ISLNK(state.st_mode):
                    raise LoadoutError(f"{path} contains a symlink: {child}")
                if stat.S_ISDIR(state.st_mode):
                    _reject_symlinks(child_fd, child)
                elif not stat.S_ISREG(state.st_mode):
                    raise LoadoutError(f"unsupported entry in skill tree: {child}")
            finally:
                os.close(child_fd)
    finally:
        os.close(fd)


def _copy_directory(source_fd: int, destination: Path, final_mode: int) -> None:
    make_directory(destination, 0o700)
    readable = _readable_fd(source_fd, directory=True)
    try:
        for name in sorted(os.listdir(readable)):
            child_fd = os.open(
                name,
                os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=readable,
            )
            try:
                state = os.fstat(child_fd)
                mode = stat.S_IMODE(state.st_mode)
                target = destination / name
                if stat.S_ISDIR(state.st_mode):
                    _copy_directory(child_fd, target, mode)
                elif stat.S_ISREG(state.st_mode):
                    _copy_regular(child_fd, target, mode)
                elif stat.S_ISLNK(state.st_mode):
                    os.symlink(_readlink_fd(child_fd), target)
                    fsync_directory(destination)
                else:
                    raise LoadoutError(f"unsupported source entry: {target}")
            finally:
                os.close(child_fd)
    finally:
        os.close(readable)

    os.chmod(destination, final_mode)
    fsync_directory(destination)
    fsync_directory(destination.parent)


def _copy_regular(source_fd: int, destination: Path, mode: int) -> None:
    fd_in = _readable_fd(source_fd)
    fd_out = -1
    try:
        fd_out = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            mode,
        )
        os.fchmod(fd_out, mode)
        while chunk := os.read(fd_in, _CHUNK_SIZE):
            write_all(fd_out, chunk)
        os.fsync(fd_out)
    finally:
        if fd_out >= 0:
            os.close(fd_out)
        os.close(fd_in)
    fsync_directory(destination.parent)


def _read_chunks(fd: int):
    while chunk := os.read(fd, _CHUNK_SIZE):
        yield chunk
