"""Inspect selected Skill content through bound Source readers."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, final

from .errors import ErrorCode, LoadoutError
from .fields import JSON_ROOT, Address, ValueNode
from .filesystem import (
    ChangedTreeError,
    FileConsumer,
    UnsafeTreeError,
    UnsupportedRuntimeError,
    inspect_tree,
    open_directory_root,
)
from .integrity import TREE_HASH_VERSION, DirectoryHashConsumer, FileHashConsumer
from .metadata import SkillMetadataConsumer
from .model import (
    DesiredPolicy,
    DirectoryLocations,
    DirectoryPolicy,
    DirectoryProvenance,
    DirectorySelection,
    SkillInspection,
    SourceProvenance,
)
from .schema import DIRECTORY_ROOTS, LIBRARY, SOURCES, LibraryEntry

_DIRECTORY_SOURCE_REQUIRED = "expected a configured Directory Source"
_SKILL_NOT_SELECTED = "Skill is not selected for this Provider"
_MISSING_DIRECTORY_ROOT = "missing Directory Provider root"

_SKILL_NAME_MISMATCH = "SKILL.md name differs from Library"
_SKILL_TREE_MISMATCH = "Directory Skill tree differs from selected hash"

_SKILL_NOT_UTF8 = "SKILL.md is not UTF-8: {cause}"
_TREE_TOO_DEEP = "Skill tree exceeds supported nesting depth"
_CANNOT_INSPECT_SKILL = "cannot inspect Skill: {cause}"
_DIRECTORY_ROOT_CHANGED = "Directory root changed during inspection"
_CANNOT_INSPECT_DIRECTORY_ROOT = "cannot inspect Directory root: {cause}"


@dataclass(frozen=True, slots=True)
class _Observation:
    provenance: SourceProvenance
    declared_name: str
    tree_hash_version: int
    tree_sha256: str


class _Tree(Protocol):
    """Observe one bound tree without granting trust or retaining its bytes."""

    __slots__ = ()

    def observe(self) -> _Observation | LoadoutError: ...


def inspect_skill(
    desired: DesiredPolicy, locations: DirectoryLocations, provider: str, name: str
) -> SkillInspection | LoadoutError:
    """Check one selected Skill's content and provenance; currently supports Directory Sources."""
    resolved = _selected_tree(desired, locations, provider, name)
    if isinstance(resolved, LoadoutError):
        return resolved

    tree, expected_hash = resolved
    observed = tree.observe()
    if isinstance(observed, LoadoutError):
        return observed

    if observed.declared_name != name:
        return _mismatch_error(LIBRARY[name][LibraryEntry.path], _SKILL_NAME_MISMATCH)

    if observed.tree_sha256 != expected_hash:
        return _mismatch_error(LIBRARY[name][LibraryEntry.tree_sha256], _SKILL_TREE_MISMATCH)

    return SkillInspection(
        provider=provider,
        name=name,
        provenance=observed.provenance,
        tree_hash_version=observed.tree_hash_version,
        tree_sha256=observed.tree_sha256,
    )


def _selected_tree(
    desired: DesiredPolicy, locations: DirectoryLocations, provider: str, name: str
) -> tuple[_Tree, str] | LoadoutError:
    """Bind a typed selection after preserving Provider, entry and root refusal order."""
    provider_policy = desired.providers.get(provider)
    if not isinstance(provider_policy, DirectoryPolicy):
        return _policy_error(SOURCES[provider], _DIRECTORY_SOURCE_REQUIRED)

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

    def _read(self, metadata: FileConsumer[None]) -> bytes | LoadoutError:
        try:
            with open_directory_root(self.root) as root_fd:
                initial_state = os.fstat(root_fd)
                digest = _inspect_skill_tree(
                    root_fd, self.selection.path, metadata, error_address=self.skill_address
                )
                if isinstance(digest, LoadoutError):
                    return digest

                with open_directory_root(self.root) as reopened_fd:
                    current_state = os.fstat(reopened_fd)

                if not os.path.samestat(initial_state, current_state):
                    return _mismatch_error(self.root_address, _DIRECTORY_ROOT_CHANGED)
        except UnsupportedRuntimeError as exc:
            return LoadoutError.at(ErrorCode.UNSUPPORTED_RUNTIME, JSON_ROOT, str(exc))
        except UnsafeTreeError as exc:
            return _unsafe_tree_error(self.root_address, str(exc))
        except OSError as exc:
            return _io_error(self.root_address, _CANNOT_INSPECT_DIRECTORY_ROOT.format(cause=exc))

        return digest


def _observe_tree(
    read: Callable[[FileConsumer[None]], bytes | LoadoutError],
    provenance: SourceProvenance,
    error_address: Address[ValueNode],
) -> _Observation | LoadoutError:
    """Share processing and defer name parsing until acquisition and binding checks finish."""
    metadata = SkillMetadataConsumer()
    digest = read(metadata)
    if isinstance(digest, LoadoutError):
        return digest

    # Keep tree and root-binding refusals ahead of frontmatter errors.
    try:
        declared_name = metadata.parse_name()
    except ValueError as exc:
        return _mismatch_error(error_address, str(exc))

    return _Observation(provenance, declared_name, TREE_HASH_VERSION, digest.hex())


def _inspect_skill_tree(
    root_fd: int,
    relative_path: str,
    metadata: FileConsumer[None],
    *,
    error_address: Address[ValueNode],
) -> bytes | LoadoutError:
    """Return the checked tree digest, collecting metadata and attributing Skill failures."""

    def file_consumer_factory(name: str, mode: int, is_root_entry: bool) -> FileConsumer[bytes]:
        primary = FileHashConsumer(mode)
        if is_root_entry and name == "SKILL.md":
            return _ObservedFileConsumer(primary, observers=(metadata,))

        return primary

    try:
        return inspect_tree(
            root_fd,
            relative_path,
            file_consumer_factory=file_consumer_factory,
            directory_consumer_factory=DirectoryHashConsumer,
        )
    except UnsafeTreeError as exc:
        return _unsafe_tree_error(error_address, str(exc))
    except RecursionError:  # Only traversal recurses; these consumers do not.
        return _unsafe_tree_error(error_address, _TREE_TOO_DEEP)
    except ChangedTreeError as exc:
        return _mismatch_error(error_address, str(exc))
    except UnicodeDecodeError as exc:
        return _mismatch_error(error_address, _SKILL_NOT_UTF8.format(cause=exc))
    except OSError as exc:
        return _io_error(error_address, _CANNOT_INSPECT_SKILL.format(cause=exc))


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
