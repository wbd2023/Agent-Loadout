from __future__ import annotations

import fcntl
import hashlib
import os
import stat
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from .errors import LoadoutError
from .filesystem import (
    atomic_publish,
    copy_entry,
    copy_tree,
    entry_hash,
    fsync_directory,
    make_directory,
    preserve_displaced,
    read_bytes,
    read_json,
    replace_bytes,
    require_absent,
    require_directory,
    restore_publication,
    tree_hash,
    write_all,
    write_bytes,
)
from .integrity import TREE_HASH_VERSION
from .legacy import legacy_entry_hash, legacy_tree_hash
from .model import canonical_json
from .paths import LoadoutPaths
from .runtime import LiveSnapshot, LoadoutRuntime


class TransactionState(str, Enum):
    IN_PROGRESS = "in-progress"
    FAILED = "failed"
    COMPLETE = "complete"
    ROLLED_BACK = "rolled-back"
    ROLLBACK_FAILED = "rollback-failed"
    RECOVERED = "recovered"
    RECOVERY_FAILED = "recovery-failed"


class RestoreOperation(str, Enum):
    ROLLBACK = "rolled-back"
    RECOVERY = "recovered"

    @property
    def state(self) -> TransactionState:
        return (
            TransactionState.ROLLED_BACK
            if self is RestoreOperation.ROLLBACK
            else TransactionState.RECOVERED
        )

    @property
    def failed_state(self) -> TransactionState:
        return (
            TransactionState.ROLLBACK_FAILED
            if self is RestoreOperation.ROLLBACK
            else TransactionState.RECOVERY_FAILED
        )


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    phase: str
    at: int

    def to_dict(self) -> dict[str, object]:
        return {"phase": self.phase, "at": self.at}


@dataclass(slots=True)
class TransactionManifest:
    transaction: str
    publication_id: str | None
    created_at: int
    created_at_ns: int
    state: TransactionState
    phase: str
    before: LiveSnapshot
    tree_hash_version: int | None = None
    target: LiveSnapshot | None = None
    failed_state: LiveSnapshot | None = None
    error: str | None = None
    retained: tuple[str, ...] = ()
    stage_paths: tuple[str, ...] = ()
    restore_operation: RestoreOperation | None = None
    restore_start: LiveSnapshot | None = None
    restore_target: LiveSnapshot | None = None
    restore_progress: tuple[str, ...] = ()
    history: list[HistoryEntry] = field(default_factory=list)

    @classmethod
    def create(
        cls,
        transaction: str,
        publication_id: str,
        before: LiveSnapshot,
    ) -> TransactionManifest:
        now = int(time.time())
        return cls(
            transaction=transaction,
            publication_id=publication_id,
            created_at=now,
            created_at_ns=time.time_ns(),
            tree_hash_version=TREE_HASH_VERSION,
            state=TransactionState.IN_PROGRESS,
            phase="backup-created",
            before=before,
            history=[HistoryEntry("backup-created", now)],
        )

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> TransactionManifest:
        try:
            transaction = _string(value, "transaction")
            publication_id = value.get("publicationId")
            if publication_id is not None and type(publication_id) is not str:
                raise TypeError("publicationId")
            tree_hash_version = value.get("treeHashVersion")
            if tree_hash_version is not None and type(tree_hash_version) is not int:
                raise TypeError("treeHashVersion")
            history_value = value.get("history", [])
            if type(history_value) is not list:
                raise TypeError("history")
            history = [_history_entry(item) for item in history_value]
            retained = _strings(value, "retained")
            stage_paths = _strings(value, "stagePaths")
            error = value.get("error")
            if error is not None and type(error) is not str:
                raise TypeError("error")
            return cls(
                transaction=transaction,
                publication_id=publication_id,
                created_at=_integer(value, "createdAt"),
                created_at_ns=_integer(value, "createdAtNs"),
                tree_hash_version=tree_hash_version,
                state=_enum(TransactionState, value, "state"),
                phase=_string(value, "phase"),
                before=_snapshot(value, "before"),
                target=_optional_snapshot(value, "target"),
                failed_state=_optional_snapshot(value, "failedState"),
                error=error,
                retained=retained,
                stage_paths=stage_paths,
                restore_operation=_optional_restore_operation(value),
                restore_start=_optional_snapshot(value, "restoreStart"),
                restore_target=_optional_snapshot(value, "restoreTarget"),
                restore_progress=_strings(value, "restoreProgress"),
                history=history,
            )
        except (KeyError, TypeError) as exc:
            raise LoadoutError("transaction manifest is malformed") from exc

    def to_dict(self) -> dict[str, object]:
        value: dict[str, object] = {
            "transaction": self.transaction,
            "createdAt": self.created_at,
            "createdAtNs": self.created_at_ns,
            "state": self.state.value,
            "phase": self.phase,
            "history": [entry.to_dict() for entry in self.history],
            "before": self.before.to_dict(),
        }
        if self.publication_id is not None:
            value["publicationId"] = self.publication_id
        if self.tree_hash_version is not None:
            value["treeHashVersion"] = self.tree_hash_version
        if self.target is not None:
            value["target"] = self.target.to_dict()
        if self.failed_state is not None:
            value["failedState"] = self.failed_state.to_dict()
        if self.error is not None:
            value["error"] = self.error
        if self.retained:
            value["retained"] = list(self.retained)
        if self.stage_paths:
            value["stagePaths"] = list(self.stage_paths)
        if self.restore_operation is not None:
            value["restoreOperation"] = self.restore_operation.value
        if self.restore_start is not None:
            value["restoreStart"] = self.restore_start.to_dict()
        if self.restore_target is not None:
            value["restoreTarget"] = self.restore_target.to_dict()
        if self.restore_progress:
            value["restoreProgress"] = list(self.restore_progress)
        return value

    @property
    def backup_complete(self) -> bool:
        return any(entry.phase == "backup-complete" for entry in self.history)

    def record_phase(self, phase: str) -> None:
        self.phase = phase
        self.history.append(HistoryEntry(phase, int(time.time())))


@dataclass(slots=True)
class PublicationTransaction:
    path: Path
    manifest: TransactionManifest

    @classmethod
    def create(
        cls,
        paths: LoadoutPaths,
        publication_id: str,
        before: LiveSnapshot,
    ) -> PublicationTransaction:
        make_directory(paths.transactions, 0o700, parents=True, exist_ok=True)
        path = paths.transactions / f"{publication_id}-{uuid.uuid4().hex}"
        require_absent(path, "catalog publication transaction")
        make_directory(path, 0o700)
        fsync_directory(paths.transactions)

        transaction = cls(
            path=path,
            manifest=TransactionManifest.create(path.name, publication_id, before),
        )
        transaction.write()
        return transaction

    @classmethod
    def load(cls, path: Path) -> PublicationTransaction:
        _, value = read_json(path / "manifest.json", "transaction manifest")
        return cls(path, TransactionManifest.from_dict(value))

    @property
    def name(self) -> str:
        return self.path.name

    def phase(self, phase: str) -> None:
        self.manifest.record_phase(phase)
        self.write()

    def set_target(self, target: LiveSnapshot) -> None:
        self.manifest.target = target
        self.phase("staged")

    def fail(self, phase: str, error: str, failed_state: LiveSnapshot | None) -> None:
        self.manifest.state = TransactionState.FAILED
        self.manifest.error = error
        self.manifest.failed_state = failed_state
        self.phase(phase)

    def complete(self) -> None:
        self.manifest.state = TransactionState.COMPLETE
        self.phase("complete")

    def record_stages(self, *paths: Path) -> None:
        self.manifest.stage_paths = _append_unique(
            self.manifest.stage_paths, *(str(path) for path in paths)
        )
        self.write()

    def begin_restore(
        self,
        operation: RestoreOperation,
        start: LiveSnapshot,
        target: LiveSnapshot,
        post: Path,
        *stages: Path,
    ) -> None:
        self.manifest.restore_operation = operation
        self.manifest.restore_start = start
        self.manifest.restore_target = target
        self.manifest.restore_progress = ()
        self.manifest.failed_state = None
        self.manifest.error = None
        self.manifest.retained = _append_unique(self.manifest.retained, str(post))
        self.manifest.stage_paths = _append_unique(
            self.manifest.stage_paths, str(post), *(str(path) for path in stages)
        )
        self.phase(f"{operation.value}-restore-started")

    def restore_surface(self, surface: str) -> None:
        self.manifest.restore_progress = (*self.manifest.restore_progress, surface)
        operation = self.manifest.restore_operation
        if operation is None:
            raise AssertionError("restore operation is not recorded")
        self.phase(f"{operation.value}-{surface}-restoring")

    def restored(self, operation: RestoreOperation, retained: tuple[str, ...]) -> None:
        self.manifest.state = operation.state
        self.manifest.retained = _append_unique(self.manifest.retained, *retained)
        self.phase(operation.value)

    def restore_failed(
        self,
        operation: RestoreOperation,
        error: str,
        failed_state: LiveSnapshot | None,
    ) -> None:
        state = operation.failed_state
        self.manifest.state = state
        self.manifest.error = error
        self.manifest.failed_state = failed_state
        self.phase(state.value)

    def write(self) -> None:
        replace_bytes(
            self.path / "manifest.json",
            canonical_json(self.manifest.to_dict()) + b"\n",
        )


class LifecycleLock:
    def __init__(self, paths: LoadoutPaths) -> None:
        self._paths = paths
        self._fd: int | None = None

    def __enter__(self) -> LifecycleLock:
        make_directory(self._paths.state, 0o700, parents=True, exist_ok=True)
        fd = os.open(
            self._paths.lock,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
        )
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            raise LoadoutError(
                f"another catalog lifecycle operation owns {self._paths.lock}"
            ) from exc

        os.ftruncate(fd, 0)
        write_all(fd, f"pid={os.getpid()} started={int(time.time())}\n".encode())
        os.fsync(fd)
        fsync_directory(self._paths.state)
        self._fd = fd
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self._fd is None:
            return
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        os.close(self._fd)
        self._fd = None


def backup_live_state(paths: LoadoutPaths, transaction: PublicationTransaction) -> None:
    copy_tree(paths.bundles, transaction.path / "skill-bundles")
    copy_tree(paths.shared, transaction.path / "skills")
    copy_tree(paths.adapters, transaction.path / "skill-adapters")
    copy_entry(paths.claude, transaction.path / "claude-skills")
    write_bytes(
        transaction.path / "skill-catalog.json",
        read_bytes(paths.live_catalog, "live catalog"),
    )
    if os.path.lexists(paths.live_evidence):
        write_bytes(
            transaction.path / "skill-evidence.json",
            read_bytes(paths.live_evidence, "live evidence"),
        )
    write_bytes(
        transaction.path / "omp-config.yml",
        read_bytes(paths.omp_config, "OMP config"),
        stat.S_IMODE(os.lstat(paths.omp_config).st_mode),
    )
    transaction.phase("backup-complete")


def latest_complete(paths: LoadoutPaths) -> PublicationTransaction:
    require_directory(paths.transactions, "catalog publication backups")
    candidates: list[tuple[int, Path]] = []
    for entry in paths.transactions.iterdir():
        if not entry.is_dir():
            continue
        transaction = PublicationTransaction.load(entry)
        if transaction.manifest.state is TransactionState.COMPLETE:
            candidates.append((transaction.manifest.created_at_ns, entry))
    if not candidates:
        raise LoadoutError("no complete catalog publication is available")
    path = max(candidates, key=lambda item: (item[0], item[1].name))[1]
    return PublicationTransaction.load(path)


_PUBLICATION_SURFACES = (
    "bundles",
    "shared",
    "adapters",
    "claude",
    "catalog",
    "evidence",
)
_RESTORE_SURFACES = (*_PUBLICATION_SURFACES, "omp-config")


def validate_recovery_state(
    runtime: LoadoutRuntime,
    transaction: PublicationTransaction,
) -> LiveSnapshot:
    current = runtime.snapshot()
    manifest = transaction.manifest
    if manifest.failed_state is not None and current != manifest.failed_state:
        raise LoadoutError("recovery refused: live failed state changed")

    if manifest.restore_operation is not None:
        if manifest.restore_start is None or manifest.restore_target is None:
            raise LoadoutError("recovery refused: restore progress is malformed")
        expected = possible_restore_states(
            manifest.restore_start,
            manifest.restore_target,
            manifest.restore_progress,
        )
        if current not in expected:
            raise LoadoutError("recovery refused: live state is not a restore prefix")
        return current

    target = manifest.target
    if target is None:
        if current != manifest.before:
            raise LoadoutError(
                "recovery refused: transaction has no target snapshot and live state changed"
            )
        return current

    progress = _published_surfaces(manifest.history)
    if current not in possible_partial_states(manifest.before, target, progress):
        raise LoadoutError("recovery refused: live state is not a publication prefix")
    return current


def possible_partial_states(
    before: LiveSnapshot,
    target: LiveSnapshot,
    progress: tuple[str, ...] = _PUBLICATION_SURFACES,
) -> frozenset[LiveSnapshot]:
    states = {before}
    current = before
    _require_prefix(progress, _PUBLICATION_SURFACES, "publication")
    for surface in progress:
        current = _replace_surface(current, target, surface)
        states.add(current)
    return frozenset(states)


def possible_restore_states(
    start: LiveSnapshot,
    target: LiveSnapshot,
    progress: tuple[str, ...],
) -> frozenset[LiveSnapshot]:
    _require_prefix(progress, _RESTORE_SURFACES, "restore")
    states = {start}
    current = start
    for surface in progress:
        current = _replace_surface(current, target, surface)
        states.add(current)
    return frozenset(states)


def _published_surfaces(history: list[HistoryEntry]) -> tuple[str, ...]:
    progress: list[str] = []
    for entry in history:
        if not entry.phase.endswith(("-publishing", "-published")):
            continue
        surface = entry.phase.rsplit("-", 1)[0]
        if not progress or progress[-1] != surface:
            progress.append(surface)
    result = tuple(progress)
    _require_prefix(result, _PUBLICATION_SURFACES, "publication")
    return result


def _require_prefix(progress: tuple[str, ...], expected: tuple[str, ...], description: str) -> None:
    if progress != expected[: len(progress)]:
        raise LoadoutError(f"recovery refused: {description} progress is malformed")


def _replace_surface(current: LiveSnapshot, target: LiveSnapshot, surface: str) -> LiveSnapshot:
    match surface:
        case "bundles":
            return replace(current, bundle_tree_sha256=target.bundle_tree_sha256)
        case "shared":
            return replace(current, shared_tree_sha256=target.shared_tree_sha256)
        case "adapters":
            return replace(current, adapter_tree_sha256=target.adapter_tree_sha256)
        case "claude":
            return replace(current, claude_tree_sha256=target.claude_tree_sha256)
        case "catalog":
            return replace(current, catalog_sha256=target.catalog_sha256)
        case "evidence":
            return replace(current, evidence_sha256=target.evidence_sha256)
        case "omp-config":
            return replace(
                current,
                omp_config_sha256=target.omp_config_sha256,
                omp_config=target.omp_config,
            )
    raise AssertionError(f"unsupported recovery surface: {surface}")


def validate_restore_backups(
    paths: LoadoutPaths,
    transaction: PublicationTransaction,
    tree_hash_version: int,
) -> None:
    if tree_hash_version == 1:
        tree = legacy_tree_hash
        entry = legacy_entry_hash
    elif tree_hash_version == TREE_HASH_VERSION:
        tree = tree_hash
        entry = entry_hash
    else:
        raise LoadoutError(f"unsupported transaction tree hash version: {tree_hash_version}")

    try:
        evidence = transaction.path / "skill-evidence.json"
        has_evidence = os.path.lexists(evidence)
        if has_evidence != (transaction.manifest.before.evidence_sha256 is not None):
            raise LoadoutError("backup evidence presence differs from preimage")

        actual = LiveSnapshot(
            bundle_tree_sha256=tree(transaction.path / "skill-bundles"),
            shared_tree_sha256=tree(transaction.path / "skills"),
            adapter_tree_sha256=tree(transaction.path / "skill-adapters"),
            claude_tree_sha256=entry(transaction.path / "claude-skills"),
            catalog_sha256=_sha256(transaction.path / "skill-catalog.json", "backup catalog"),
            evidence_sha256=(_sha256(evidence, "backup evidence") if has_evidence else None),
            omp_config_sha256=_sha256(transaction.path / "omp-config.yml", "backup OMP config"),
            omp_config=transaction.manifest.before.omp_config,
        )
    except (LoadoutError, OSError) as exc:
        raise LoadoutError("restore refused: backups do not match recorded preimage") from exc

    if actual != transaction.manifest.before:
        raise LoadoutError("restore refused: backups do not match recorded preimage")


def restore_preimage(
    paths: LoadoutPaths,
    runtime: LoadoutRuntime,
    transaction: PublicationTransaction,
    operation: RestoreOperation,
    *,
    expected_start: LiveSnapshot,
    snapshot: Callable[[], LiveSnapshot] | None = None,
    tree_hash_version: int = TREE_HASH_VERSION,
) -> dict[str, object]:
    validate_restore_backups(paths, transaction, tree_hash_version)

    token = uuid.uuid4().hex
    post = transaction.path / f"{operation.value}-post-state-{token}"
    config_stage = paths.omp_config.parent / f".config.catalog-{operation.value}-{token}.yml"
    observed = snapshot() if snapshot is not None else runtime.snapshot()
    if observed != expected_start:
        raise LoadoutError("restore refused: live state changed during backup preflight")
    transaction.begin_restore(operation, observed, transaction.manifest.before, post, config_stage)

    try:
        make_directory(post, 0o700)
        fsync_directory(transaction.path)
        restores = (
            (
                "bundles",
                transaction.path / "skill-bundles",
                paths.bundles,
                post / "skill-bundles",
            ),
            ("shared", transaction.path / "skills", paths.shared, post / "skills"),
            (
                "adapters",
                transaction.path / "skill-adapters",
                paths.adapters,
                post / "skill-adapters",
            ),
            (
                "claude",
                transaction.path / "claude-skills",
                paths.claude,
                post / "claude-skills",
            ),
            (
                "catalog",
                transaction.path / "skill-catalog.json",
                paths.live_catalog,
                post / "skill-catalog.json",
            ),
        )
        for surface, backup, live, displaced in restores:
            staged = live.parent / f".{live.name}.restore-{token}-{surface}"
            transaction.record_stages(staged)
            transaction.restore_surface(surface)
            restore_publication(backup, live, displaced, staged)

        evidence = transaction.path / "skill-evidence.json"
        if os.path.lexists(evidence):
            staged = paths.live_evidence.parent / f".skill-evidence.restore-{token}.json"
            transaction.record_stages(staged)
            transaction.restore_surface("evidence")
            restore_publication(evidence, paths.live_evidence, post / "skill-evidence.json", staged)
        elif os.path.lexists(paths.live_evidence):
            transaction.restore_surface("evidence")
            preserve_displaced(paths.live_evidence, post / "skill-evidence.json")
        else:
            transaction.restore_surface("evidence")

        transaction.restore_surface("omp-config")
        write_bytes(
            config_stage,
            read_bytes(transaction.path / "omp-config.yml", "backup OMP config"),
            stat.S_IMODE(os.lstat(paths.omp_config).st_mode),
        )
        atomic_publish(config_stage, paths.omp_config, post / "omp-config.yml")

        observed = snapshot() if snapshot is not None else runtime.snapshot()
        if observed != transaction.manifest.before:
            raise LoadoutError(f"{operation.value} failed to restore the exact preimage")

        retained = (str(transaction.path), str(post))
        transaction.restored(operation, retained)
        return {
            "transaction": transaction.name,
            "state": operation.value,
            "retained": list(transaction.manifest.retained),
        }
    except Exception as exc:
        detail = str(exc)
        try:
            failed_state = snapshot() if snapshot is not None else runtime.snapshot()
            transaction.restore_failed(operation, detail, failed_state)
        except Exception as metadata_error:
            detail = f"{detail}; transaction metadata update failed: {metadata_error}"
        raise LoadoutError(
            f"{operation.value} failed: {detail}; recovery retained in {transaction.path}"
        ) from exc


def _sha256(path: Path, description: str) -> str:
    return hashlib.sha256(read_bytes(path, description)).hexdigest()


def _append_unique(values: tuple[str, ...], *additions: str) -> tuple[str, ...]:
    return (*values, *(value for value in additions if value not in values))


def _strings(value: Mapping[str, object], key: str) -> tuple[str, ...]:
    items = value.get(key, [])
    if type(items) is not list or any(type(item) is not str for item in items):
        raise TypeError(key)
    return tuple(items)


def _optional_restore_operation(
    value: Mapping[str, object],
) -> RestoreOperation | None:
    raw = value.get("restoreOperation")
    if raw is None:
        return None
    if type(raw) is not str:
        raise TypeError("restoreOperation")
    try:
        return RestoreOperation(raw)
    except ValueError as exc:
        raise TypeError("restoreOperation") from exc


def _enum(enum: type[TransactionState], value: Mapping[str, object], key: str) -> TransactionState:
    raw = _string(value, key)
    try:
        return enum(raw)
    except ValueError as exc:
        raise TypeError(key) from exc


def _snapshot(value: Mapping[str, object], key: str) -> LiveSnapshot:
    item = value[key]
    if type(item) is not dict:
        raise TypeError(key)
    return LiveSnapshot.from_dict(item)


def _optional_snapshot(value: Mapping[str, object], key: str) -> LiveSnapshot | None:
    item = value.get(key)
    if item is None:
        return None
    if type(item) is not dict:
        raise TypeError(key)
    return LiveSnapshot.from_dict(item)


def _history_entry(value: object) -> HistoryEntry:
    if type(value) is not dict:
        raise TypeError("history")
    return HistoryEntry(_string(value, "phase"), _integer(value, "at"))


def _string(value: Mapping[str, object], key: str) -> str:
    item = value[key]
    if type(item) is not str:
        raise TypeError(key)
    return item


def _integer(value: Mapping[str, object], key: str) -> int:
    item = value[key]
    if type(item) is not int:
        raise TypeError(key)
    return item
