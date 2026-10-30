"""Read-only inspection of explicitly selected Directory Skills."""

import os
from typing import final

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
from .model import DesiredPolicy, DirectoryInspection, DirectoryLocations, DirectoryPolicy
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


def inspect_directory_skill(
    desired: DesiredPolicy, locations: DirectoryLocations, provider: str, name: str
) -> DirectoryInspection | LoadoutError:
    """Check one selected Skill's Source bytes and exact Directory provenance."""
    provider_policy = desired.providers.get(provider)
    if not isinstance(provider_policy, DirectoryPolicy):
        return _policy_error(SOURCES[provider], _DIRECTORY_SOURCE_REQUIRED)

    entry = provider_policy.entries.get(name)
    if entry is None:
        return _policy_error(LIBRARY[name], _SKILL_NOT_SELECTED)

    root = locations.directory_roots.get(provider)
    if root is None:
        return _policy_error(DIRECTORY_ROOTS[provider], _MISSING_DIRECTORY_ROOT)

    observed = _read_directory_tree(
        root,
        entry.selection.path,
        root_address=DIRECTORY_ROOTS[provider],
        skill_address=LIBRARY[name][LibraryEntry.path],
    )
    if isinstance(observed, LoadoutError):
        return observed

    tree_sha256, declared_name = observed

    if declared_name != name:
        return _mismatch_error(LIBRARY[name][LibraryEntry.path], _SKILL_NAME_MISMATCH)

    if tree_sha256 != entry.tree_sha256:
        return _mismatch_error(LIBRARY[name][LibraryEntry.tree_sha256], _SKILL_TREE_MISMATCH)

    return DirectoryInspection(
        provider=provider,
        name=name,
        root=root,
        path=entry.selection.path,
        tree_hash_version=TREE_HASH_VERSION,
        tree_sha256=tree_sha256,
    )


def _read_directory_tree(
    root: str,
    relative_path: str,
    *,
    root_address: Address[ValueNode],
    skill_address: Address[ValueNode],
) -> tuple[str, str] | LoadoutError:
    """Read the tree digest and declared name, checking the Directory root for replacement."""
    try:
        with open_directory_root(root) as root_fd:
            initial_state = os.fstat(root_fd)
            metadata = SkillMetadataConsumer()
            digest = _inspect_skill_tree(
                root_fd, relative_path, metadata, error_address=skill_address
            )
            if isinstance(digest, LoadoutError):
                return digest

            with open_directory_root(root) as reopened_fd:
                current_state = os.fstat(reopened_fd)

            if not os.path.samestat(initial_state, current_state):
                return _mismatch_error(root_address, _DIRECTORY_ROOT_CHANGED)
    except UnsupportedRuntimeError as exc:
        return LoadoutError.at(ErrorCode.UNSUPPORTED_RUNTIME, JSON_ROOT, str(exc))
    except UnsafeTreeError as exc:
        return _unsafe_tree_error(root_address, str(exc))
    except OSError as exc:
        return _io_error(root_address, _CANNOT_INSPECT_DIRECTORY_ROOT.format(cause=exc))

    # Keep tree and root-binding refusals ahead of frontmatter errors.
    try:
        declared_name = metadata.parse_name()
    except ValueError as exc:
        return _mismatch_error(skill_address, str(exc))

    return digest.hex(), declared_name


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
