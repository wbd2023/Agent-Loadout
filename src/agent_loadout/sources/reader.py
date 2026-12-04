"""Inspect selected Skill content through bound Source readers."""

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, final

from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import JSON_ROOT, Address, ValueNode
from ..core.integrity import (
    TREE_HASH_VERSION,
    DirectoryHashConsumer,
    FileHashConsumer,
    file_node_digest,
)
from ..core.metadata import SkillMetadataConsumer
from ..core.model import (
    DesiredPolicy,
    DirectoryPolicy,
    DirectoryProvenance,
    DirectorySelection,
    GitPolicy,
    GitProvenance,
    GitSelection,
    MachineBindings,
    SkillInspection,
    SkillSubject,
    SourceProvenance,
    TreeIdentity,
)
from ..core.paths import ResolvedPaths
from ..core.schema import DIRECTORY_ROOTS, LIBRARY, SOURCES, LibraryEntry, Source
from ..storage.filesystem import (
    ChangedTreeError,
    DirectoryConsumer,
    FileConsumer,
    UnsafeTreeError,
    UnsupportedRuntimeError,
    copy_tree,
    inspect_tree,
    open_directory_root,
)
from .git import ensure_commit, observe_git_skill_trees, path_within_skill_roots

_UNKNOWN_PROVIDER = "Provider is not configured in sources"
_GIT_CACHE_REQUIRED = "Git Source inspection requires resolved cache paths"
_SKILL_NOT_SELECTED = "Skill is not selected for this Provider"
_MISSING_DIRECTORY_ROOT = "missing Directory Provider root"
_OUTSIDE_SKILL_ROOTS = "Git Skill path is outside configured skill_roots"

_SKILL_NAME_MISMATCH = "SKILL.md name differs from Library"
_SKILL_TREE_MISMATCH = "Skill tree differs from selected hash"

_SKILL_NOT_UTF8 = "SKILL.md is not UTF-8: {cause}"
_TREE_TOO_DEEP = "Skill tree exceeds supported nesting depth"
_WRITABLE_INSTALLED_ENTRY = "installed Skill tree contains a writable file or directory"
_CANNOT_INSPECT_SKILL = "cannot inspect Skill: {cause}"
_DIRECTORY_ROOT_CHANGED = "Directory root changed during inspection"
_CANNOT_INSPECT_DIRECTORY_ROOT = "cannot inspect Directory root: {cause}"


@dataclass(frozen=True, slots=True)
class _Observation:
    provenance: SourceProvenance
    declared_name: str
    tree: TreeIdentity
    installed_tree: TreeIdentity


class _Tree(Protocol):
    """Observe one bound tree without granting trust or retaining its bytes."""

    __slots__ = ()

    def observe(self) -> _Observation | LoadoutError: ...


def inspect_skill(
    desired: DesiredPolicy,
    locations: MachineBindings,
    provider: str,
    name: str,
    *,
    paths: ResolvedPaths | None = None,
) -> SkillInspection | LoadoutError:
    """Check one selected Skill's content and provenance across Directory or Git Sources."""
    resolved = _selected_tree(desired, locations, provider, name, paths=paths)
    if isinstance(resolved, LoadoutError):
        return resolved

    tree, expected_hash = resolved
    observed = tree.observe()
    if isinstance(observed, LoadoutError):
        return observed

    if observed.declared_name != name:
        return _mismatch_error(LIBRARY[name][LibraryEntry.path], _SKILL_NAME_MISMATCH)

    if observed.tree.sha256 != expected_hash:
        return _mismatch_error(LIBRARY[name][LibraryEntry.tree_sha256], _SKILL_TREE_MISMATCH)

    return SkillInspection(
        SkillSubject(
            name=name,
            provider=provider,
            provenance=observed.provenance,
            tree=observed.tree,
        ),
        installed_tree=observed.installed_tree,
    )


def observe_directory_skill(
    root_fd: int,
    relative_path: str,
    *,
    diagnostic_path: str,
    require_read_only: bool = False,
) -> tuple[str, TreeIdentity] | LoadoutError:
    """Hash a checked Skill directory and extract its declared SKILL.md name."""
    metadata = SkillMetadataConsumer()
    try:
        digest = _inspect_single_tree(
            root_fd, relative_path, metadata, require_read_only=require_read_only
        )
    except (
        UnsupportedRuntimeError,
        UnsafeTreeError,
        ChangedTreeError,
        RecursionError,
        UnicodeDecodeError,
        OSError,
    ) as exc:
        return _map_skill_io_error(exc, diagnostic_path)

    try:
        declared_name = metadata.parse_name()
    except ValueError as exc:
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, diagnostic_path, str(exc))

    return declared_name, TreeIdentity(TREE_HASH_VERSION, digest.hex())


def copy_directory_skill(
    root_fd: int, relative_path: str, destination: Path, *, diagnostic_path: str
) -> tuple[str, TreeIdentity] | LoadoutError:
    """Copy a checked Skill directory while computing its v2 hash and declared name."""
    metadata = SkillMetadataConsumer()

    def file_consumer_factory(name: str, mode: int, is_root_entry: bool) -> FileConsumer[bytes]:
        primary = FileHashConsumer(mode)
        if is_root_entry and name == "SKILL.md":
            return _ObservedFileConsumer(primary, observers=(metadata,))
        return primary

    try:
        digest = copy_tree(
            root_fd,
            relative_path,
            destination,
            file_consumer_factory=file_consumer_factory,
            directory_consumer_factory=DirectoryHashConsumer,
        )
    except (
        UnsupportedRuntimeError,
        UnsafeTreeError,
        ChangedTreeError,
        RecursionError,
        UnicodeDecodeError,
        OSError,
    ) as exc:
        return _map_skill_io_error(exc, diagnostic_path)

    try:
        declared_name = metadata.parse_name()
    except ValueError as exc:
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, diagnostic_path, str(exc))

    return declared_name, TreeIdentity(TREE_HASH_VERSION, digest.hex())


def _selected_tree(
    desired: DesiredPolicy,
    locations: MachineBindings,
    provider: str,
    name: str,
    *,
    paths: ResolvedPaths | None = None,
) -> tuple[_Tree, str] | LoadoutError:
    """Bind a typed selection after preserving Provider, entry and root refusal order."""
    provider_policy = desired.providers.get(provider)
    if provider_policy is None:
        return _policy_error(SOURCES[provider], _UNKNOWN_PROVIDER)

    if isinstance(provider_policy, DirectoryPolicy):
        entry = provider_policy.entries.get(name)
        if entry is None:
            return _policy_error(LIBRARY[name], _SKILL_NOT_SELECTED)

        root = locations.directory_roots.get(provider)
        if root is None:
            return _policy_error(DIRECTORY_ROOTS[provider], _MISSING_DIRECTORY_ROOT)

        return (
            _DirectoryTree(
                root=root,
                selection=entry.selection,
                root_address=DIRECTORY_ROOTS[provider],
                skill_address=LIBRARY[name][LibraryEntry.path],
            ),
            entry.tree_sha256,
        )

    assert isinstance(provider_policy, GitPolicy)
    if paths is None:
        return _policy_error(SOURCES[provider], _GIT_CACHE_REQUIRED)

    git_entry = provider_policy.entries.get(name)
    if git_entry is None:
        return _policy_error(LIBRARY[name], _SKILL_NOT_SELECTED)

    if not path_within_skill_roots(git_entry.selection.path, provider_policy.skill_roots):
        return _policy_error(LIBRARY[name][LibraryEntry.path], _OUTSIDE_SKILL_ROOTS)

    return (
        _GitTree(
            paths=paths,
            repository=provider_policy.repository,
            selection=git_entry.selection,
            source_address=SOURCES[provider],
            skill_address=LIBRARY[name][LibraryEntry.path],
        ),
        git_entry.tree_sha256,
    )


@dataclass(frozen=True, slots=True)
class _GitTree:
    paths: ResolvedPaths
    repository: str
    selection: GitSelection
    source_address: Address[Source]
    skill_address: Address[ValueNode]

    def observe(self) -> _Observation | LoadoutError:
        cache_dir = ensure_commit(
            self.paths,
            self.repository,
            self.selection.revision,
            diagnostic_path=self.source_address.render(),
        )
        if isinstance(cache_dir, LoadoutError):
            return cache_dir

        observed = observe_git_skill_trees(
            cache_dir,
            self.selection.revision,
            self.selection.path,
            diagnostic_path=self.skill_address.render(),
        )
        if isinstance(observed, LoadoutError):
            return observed
        declared_name, tree, installed_tree = observed

        return _Observation(
            provenance=GitProvenance(
                repository=self.repository,
                revision=self.selection.revision,
                path=self.selection.path,
            ),
            declared_name=declared_name,
            tree=tree,
            installed_tree=installed_tree,
        )


@dataclass(frozen=True, slots=True)
class _DirectoryTree:
    root: str
    selection: DirectorySelection
    root_address: Address[ValueNode]
    skill_address: Address[ValueNode]

    def observe(self) -> _Observation | LoadoutError:
        return _observe_tree(
            self._read,
            DirectoryProvenance(self.root, self.selection.path),
            self.skill_address,
        )

    def _read(self, metadata: FileConsumer[None]) -> tuple[bytes, bytes] | LoadoutError:
        inspecting_skill = False
        try:
            with open_directory_root(self.root) as root_fd:
                initial_state = os.fstat(root_fd)
                # Preserve the primary exception and its attribution through root cleanup.
                inspecting_skill = True
                digests = _inspect_dual_skill_tree(root_fd, self.selection.path, metadata)
                inspecting_skill = False

                with open_directory_root(self.root) as reopened_fd:
                    if not os.path.samestat(initial_state, os.fstat(reopened_fd)):
                        raise ChangedTreeError(_DIRECTORY_ROOT_CHANGED)
        except UnsupportedRuntimeError as exc:
            return LoadoutError.at(ErrorCode.UNSUPPORTED_RUNTIME, JSON_ROOT, str(exc))
        except (UnsafeTreeError, ChangedTreeError, OSError) as exc:
            address = self.skill_address if inspecting_skill else self.root_address
            if isinstance(exc, UnsafeTreeError):
                return _unsafe_tree_error(address, str(exc))
            if isinstance(exc, ChangedTreeError):
                return _mismatch_error(address, str(exc))

            message = _CANNOT_INSPECT_SKILL if inspecting_skill else _CANNOT_INSPECT_DIRECTORY_ROOT
            return _io_error(address, message.format(cause=exc))
        except RecursionError:  # Only traversal recurses; these consumers do not.
            if not inspecting_skill:
                raise
            return _unsafe_tree_error(self.skill_address, _TREE_TOO_DEEP)
        except UnicodeDecodeError as exc:
            if not inspecting_skill:
                raise
            return _mismatch_error(self.skill_address, _SKILL_NOT_UTF8.format(cause=exc))

        return digests


def _observe_tree(
    read: Callable[[FileConsumer[None]], tuple[bytes, bytes] | LoadoutError],
    provenance: SourceProvenance,
    error_address: Address[ValueNode],
) -> _Observation | LoadoutError:
    """Share processing and defer name parsing until acquisition and binding checks finish."""
    metadata = SkillMetadataConsumer()
    digests = read(metadata)
    if isinstance(digests, LoadoutError):
        return digests
    source_digest, frozen_digest = digests

    # Keep tree and binding refusals ahead of frontmatter errors.
    try:
        declared_name = metadata.parse_name()
    except ValueError as exc:
        return _mismatch_error(error_address, str(exc))

    return _Observation(
        provenance,
        declared_name,
        TreeIdentity(TREE_HASH_VERSION, source_digest.hex()),
        TreeIdentity(TREE_HASH_VERSION, frozen_digest.hex()),
    )


def _inspect_single_tree(
    root_fd: int,
    relative_path: str,
    metadata: FileConsumer[None],
    *,
    require_read_only: bool,
) -> bytes:
    """Return one checked tree digest, optionally refusing any writable file or directory."""

    def file_consumer_factory(name: str, mode: int, is_root_entry: bool) -> FileConsumer[bytes]:
        if require_read_only and mode & 0o222:
            raise UnsafeTreeError(_WRITABLE_INSTALLED_ENTRY)
        primary = FileHashConsumer(mode)
        if is_root_entry and name == "SKILL.md":
            return _ObservedFileConsumer(primary, observers=(metadata,))
        return primary

    def directory_consumer_factory(mode: int) -> DirectoryConsumer[bytes]:
        if require_read_only and mode & 0o222:
            raise UnsafeTreeError(_WRITABLE_INSTALLED_ENTRY)
        return DirectoryHashConsumer(mode)

    return inspect_tree(
        root_fd,
        relative_path,
        file_consumer_factory=file_consumer_factory,
        directory_consumer_factory=directory_consumer_factory,
    )


def _inspect_dual_skill_tree(
    root_fd: int,
    relative_path: str,
    metadata: FileConsumer[None],
) -> tuple[bytes, bytes]:
    """Return (source_digest, read_only_digest) in a single pinned traversal pass."""

    def file_consumer_factory(
        name: str, mode: int, is_root_entry: bool
    ) -> FileConsumer[tuple[bytes, bytes]]:
        primary = _DualFileHashConsumer(mode)
        if is_root_entry and name == "SKILL.md":
            return _ObservedFileConsumer(primary, observers=(metadata,))
        return primary

    return inspect_tree(
        root_fd,
        relative_path,
        file_consumer_factory=file_consumer_factory,
        directory_consumer_factory=_DualDirectoryHashConsumer,
    )


@final
class _DualFileHashConsumer:
    """Hash file bytes once and frame both source-mode and read-only-mode v2 digests."""

    __slots__ = ("_hasher", "_mode")

    def __init__(self, mode: int) -> None:
        self._hasher = hashlib.sha256()
        self._mode = mode

    def update(self, chunk: bytes) -> None:
        self._hasher.update(chunk)

    def finish(self) -> tuple[bytes, bytes]:
        content_sha = self._hasher.digest()
        return (
            file_node_digest(content_sha, mode=self._mode),
            file_node_digest(content_sha, mode=self._mode & ~0o222),
        )


@final
class _DualDirectoryHashConsumer:
    """Frame both source-mode and read-only-mode v2 directory digests in one pass."""

    __slots__ = ("_source", "_frozen")

    def __init__(self, mode: int) -> None:
        self._source = DirectoryHashConsumer(mode)
        self._frozen = DirectoryHashConsumer(mode & ~0o222)

    def add(self, name: str, value: tuple[bytes, bytes]) -> None:
        self._source.add(name, value[0])
        self._frozen.add(name, value[1])

    def finish(self) -> tuple[bytes, bytes]:
        return self._source.finish(), self._frozen.finish()


@final
class _ObservedFileConsumer[Result]:
    """
    Forward file bytes to a primary consumer and synchronous observers.

    Update the primary first; finish observers in order before the primary.
    Return only the primary result. Any consumer failure aborts processing.
    """

    __slots__ = ("_primary", "_observers")

    def __init__(
        self,
        primary: FileConsumer[Result],
        *,
        observers: tuple[FileConsumer[None], ...],
    ) -> None:
        self._primary = primary
        self._observers = observers

    def update(self, chunk: bytes) -> None:
        self._primary.update(chunk)
        for observer in self._observers:
            observer.update(chunk)

    def finish(self) -> Result:
        for observer in self._observers:
            observer.finish()

        return self._primary.finish()


def _policy_error[Node](path: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.INVALID_POLICY, path, message)


def _mismatch_error[Node](path: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.SOURCE_MISMATCH, path, message)


def _unsafe_tree_error[Node](path: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.UNSAFE_TREE, path, message)


def _io_error[Node](path: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.IO_FAILURE, path, message)


def _map_skill_io_error(exc: Exception, diagnostic_path: str) -> LoadoutError:
    if isinstance(exc, UnsupportedRuntimeError):
        return LoadoutError(ErrorCode.UNSUPPORTED_RUNTIME, "$", str(exc))
    if isinstance(exc, UnsafeTreeError):
        return LoadoutError(ErrorCode.UNSAFE_TREE, diagnostic_path, str(exc))
    if isinstance(exc, RecursionError):
        return LoadoutError(ErrorCode.UNSAFE_TREE, diagnostic_path, _TREE_TOO_DEEP)
    if isinstance(exc, ChangedTreeError):
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, diagnostic_path, str(exc))
    if isinstance(exc, UnicodeDecodeError):
        return LoadoutError(
            ErrorCode.SOURCE_MISMATCH, diagnostic_path, _SKILL_NOT_UTF8.format(cause=exc)
        )
    return LoadoutError(
        ErrorCode.IO_FAILURE, diagnostic_path, _CANNOT_INSPECT_SKILL.format(cause=exc)
    )
