"""Lightweight two-lock exclusion and (data_root, state_root) binding verification."""

import errno
import fcntl
import os
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import Address, Field, Record, RecordNode, RecordSpec, ValueNode
from ..core.paths import ResolvedPaths
from ..core.records import (
    check_absolute_path,
    check_fields,
    check_schema_version,
    decode_json,
    encode_canonical_json,
)
from .filesystem import ensure_directory, read_bytes_no_follow, write_bytes_atomic

_INSTALLATION_VERSION: Final = 1
_LOCK_FLAGS = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC

_LOCK_BUSY = "another agent-loadout process holds the lock"
_LOCK_FAILED = "cannot acquire lock: {cause}"
_INSTALLATION_MISMATCH = (
    "state_root is already bound to a different installation "
    "(expected data_root={expected_data!a}, state_root={expected_state!a})"
)
_INSTALLATION_IO_ERROR = "cannot access installation record: {cause}"


class _InstallationRecord(RecordNode):
    schema_version: Final[Field[_InstallationRecord, ValueNode]] = Field("schema_version")
    data_root: Final[Field[_InstallationRecord, ValueNode]] = Field("data_root")
    state_root: Final[Field[_InstallationRecord, ValueNode]] = Field("state_root")


_INSTALLATION_SPEC: Final[RecordSpec[_InstallationRecord]] = RecordSpec(
    required=(
        _InstallationRecord.schema_version,
        _InstallationRecord.data_root,
        _InstallationRecord.state_root,
    ),
)
_INSTALLATION_ROOT: Final[Address[_InstallationRecord]] = Address(context="installation")


@dataclass(frozen=True, slots=True)
class Installation:
    """Recorded pairing of one state_root and one data_root."""

    data_root: str
    state_root: str


@dataclass(frozen=True, slots=True)
class LockGuard:
    """Proof that this process holds exclusive locks on both state_root and data_root."""

    paths: ResolvedPaths


def parse_installation(data: bytes | str) -> Installation | LoadoutError:
    """Decode and validate installation.json."""
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _INSTALLATION_ROOT, spec=_INSTALLATION_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_schema_version(
        record[_InstallationRecord.schema_version],
        _INSTALLATION_ROOT[_InstallationRecord.schema_version],
        expected=_INSTALLATION_VERSION,
    )
    if isinstance(version, LoadoutError):
        return version

    data_root = check_absolute_path(
        record[_InstallationRecord.data_root], _INSTALLATION_ROOT[_InstallationRecord.data_root]
    )
    if isinstance(data_root, LoadoutError):
        return data_root

    state_root = check_absolute_path(
        record[_InstallationRecord.state_root], _INSTALLATION_ROOT[_InstallationRecord.state_root]
    )
    if isinstance(state_root, LoadoutError):
        return state_root

    return Installation(data_root=data_root, state_root=state_root)


def encode_installation(installation: Installation) -> bytes:
    """Encode installation.json in canonical form."""
    record = Record[_InstallationRecord]()
    record[_InstallationRecord.schema_version] = _INSTALLATION_VERSION
    record[_InstallationRecord.data_root] = installation.data_root
    record[_InstallationRecord.state_root] = installation.state_root
    return encode_canonical_json(record.value)


@contextmanager
def hold_locks(paths: ResolvedPaths) -> Generator[LockGuard | LoadoutError]:
    """
    Acquire exclusive locks on state_root and data_root in sorted path order.

    Creates missing state/data roots on first use and records or verifies
    the (data_root, state_root) pairing in installation.json.
    """
    try:
        ensure_directory(paths.state_root, mode=0o700)
        ensure_directory(paths.data_root, mode=0o755)
    except OSError as exc:
        yield LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.state_root), _LOCK_FAILED.format(cause=exc)
        )
        return

    lock_paths = sorted({paths.state_lock_path, paths.data_lock_path})

    with ExitStack() as stack:
        for lock_path in lock_paths:
            error = _acquire_one(stack, lock_path)
            if error is not None:
                yield error
                return

        verified = _verify_or_write_installation(paths)
        if isinstance(verified, LoadoutError):
            yield verified
            return

        yield LockGuard(paths=paths)


def _acquire_one(stack: ExitStack, lock_path: Path) -> LoadoutError | None:
    try:
        fd = os.open(lock_path, _LOCK_FLAGS, 0o600)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(lock_path), _LOCK_FAILED.format(cause=exc))

    stack.callback(os.close, fd)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
            return LoadoutError(ErrorCode.BUSY_LOCK, str(lock_path), _LOCK_BUSY)
        return LoadoutError(ErrorCode.IO_FAILURE, str(lock_path), _LOCK_FAILED.format(cause=exc))

    return None


def _verify_or_write_installation(paths: ResolvedPaths) -> Installation | LoadoutError:
    expected = Installation(data_root=str(paths.data_root), state_root=str(paths.state_root))
    path = paths.installation_path

    try:
        raw = read_bytes_no_follow(path)
    except FileNotFoundError:
        try:
            write_bytes_atomic(path, encode_installation(expected), mode=0o600)
        except OSError as exc:
            return LoadoutError(
                ErrorCode.IO_FAILURE, str(path), _INSTALLATION_IO_ERROR.format(cause=exc)
            )
        return expected
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(path), _INSTALLATION_IO_ERROR.format(cause=exc)
        )

    recorded = parse_installation(raw)
    if isinstance(recorded, LoadoutError):
        return recorded

    if recorded != expected:
        return LoadoutError(
            ErrorCode.INSTALLATION_CONFLICT,
            str(path),
            _INSTALLATION_MISMATCH.format(
                expected_data=recorded.data_root, expected_state=recorded.state_root
            ),
        )

    return recorded
