"""Read-only inspection of explicitly selected Directory Skills."""

import os

from .errors import ErrorCode, LoadoutError
from .filesystem import ChangedTreeError, UnsafeTreeError, inspect_skill_tree, open_directory_root
from .integrity import TREE_HASH_VERSION
from .model import DesiredPolicy, DirectoryInspection, DirectoryLocations, DirectoryPolicy
from .records import field_path

_DIRECTORY_SOURCE_REQUIRED = "expected a configured Directory Source"
_SKILL_NOT_SELECTED = "Skill is not selected for this Provider"
_MISSING_DIRECTORY_ROOT = "missing Directory Provider root"

_MISSING_SKILL_MARKDOWN = "Skill lacks a regular SKILL.md"
_SKILL_NAME_MISMATCH = "SKILL.md name differs from Library"
_SKILL_TREE_MISMATCH = "Directory Skill tree differs from selected hash"

_SKILL_NOT_UTF8 = "SKILL.md is not UTF-8: {cause}"
_CANNOT_INSPECT_SKILL = "cannot inspect Skill: {cause}"
_DIRECTORY_ROOT_CHANGED = "Directory root changed during inspection"
_CANNOT_INSPECT_DIRECTORY_ROOT = "cannot inspect Directory root: {cause}"

_MISSING_FRONTMATTER = "SKILL.md lacks frontmatter"
_UNTERMINATED_FRONTMATTER = "SKILL.md frontmatter is unterminated"
_SINGLE_FRONTMATTER_NAME_REQUIRED = "SKILL.md must have exactly one name"


def inspect_directory_skill(
    desired: DesiredPolicy, locations: DirectoryLocations, provider: str, name: str
) -> DirectoryInspection | LoadoutError:
    """Check one selected Skill's Source bytes and exact Directory provenance."""
    provider_policy = desired.providers.get(provider)
    if not isinstance(provider_policy, DirectoryPolicy):
        return _policy_error(field_path("sources", provider), _DIRECTORY_SOURCE_REQUIRED)

    entry = provider_policy.entries.get(name)
    if entry is None:
        return _policy_error(field_path("library", name), _SKILL_NOT_SELECTED)

    root = locations.directory_roots.get(provider)
    root_field_path = field_path("directory_roots", provider)
    if root is None:
        return _policy_error(root_field_path, _MISSING_DIRECTORY_ROOT)

    skill_field_path = field_path(field_path("library", name), "path")
    observed = _read_directory_tree(
        root,
        entry.selection.path,
        root_field_path=root_field_path,
        skill_field_path=skill_field_path,
    )
    if isinstance(observed, LoadoutError):
        return observed

    tree_sha256, markdown_prefix = observed

    if markdown_prefix is None:
        return _mismatch_error(skill_field_path, _MISSING_SKILL_MARKDOWN)

    try:
        declared_name = _parse_frontmatter_name(markdown_prefix)
    except ValueError as exc:
        return _mismatch_error(skill_field_path, str(exc))

    if declared_name != name:
        return _mismatch_error(skill_field_path, _SKILL_NAME_MISMATCH)

    if tree_sha256 != entry.tree_sha256:
        return _mismatch_error(
            field_path(field_path("library", name), "tree_sha256"), _SKILL_TREE_MISMATCH
        )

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
    root_field_path: str,
    skill_field_path: str,
) -> tuple[str, str | None] | LoadoutError:
    """Observe the selected tree and root binding, translating failures at their own scope."""
    # Root opening and rechecking belong to the binding; traversal belongs to the Skill.
    try:
        with open_directory_root(root) as root_fd:
            initial_state = os.fstat(root_fd)

            try:
                tree_sha256, markdown_prefix = inspect_skill_tree(root_fd, relative_path)
            except UnsafeTreeError as exc:
                return _unsafe_tree_error(skill_field_path, str(exc))
            except ChangedTreeError as exc:
                return _mismatch_error(skill_field_path, str(exc))
            except UnicodeDecodeError as exc:
                return _mismatch_error(skill_field_path, _SKILL_NOT_UTF8.format(cause=exc))
            except OSError as exc:
                return _io_error(skill_field_path, _CANNOT_INSPECT_SKILL.format(cause=exc))

            with open_directory_root(root) as reopened_fd:
                current_state = os.fstat(reopened_fd)

            if (initial_state.st_dev, initial_state.st_ino) != (
                current_state.st_dev,
                current_state.st_ino,
            ):
                return _mismatch_error(root_field_path, _DIRECTORY_ROOT_CHANGED)
    except UnsafeTreeError as exc:
        return _unsafe_tree_error(root_field_path, str(exc))
    except OSError as exc:
        return _io_error(root_field_path, _CANNOT_INSPECT_DIRECTORY_ROOT.format(cause=exc))

    return tree_sha256, markdown_prefix


def _parse_frontmatter_name(text: str) -> str:
    """Extract one declared Skill name or refuse malformed frontmatter."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError(_MISSING_FRONTMATTER)

    try:
        stop = lines.index("---", 1)
    except ValueError as exc:
        raise ValueError(_UNTERMINATED_FRONTMATTER) from exc

    names = [line[5:].strip() for line in lines[1:stop] if line.startswith("name:")]
    if len(names) != 1:
        raise ValueError(_SINGLE_FRONTMATTER_NAME_REQUIRED)

    return names[0]


def _policy_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.INVALID_POLICY, path, message)


def _mismatch_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.SOURCE_MISMATCH, path, message)


def _unsafe_tree_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.UNSAFE_TREE, path, message)


def _io_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.IO_FAILURE, path, message)
