"""Read-only inspection of explicitly selected Directory Skills."""

import os

from .errors import ErrorCode, LoadoutError
from .filesystem import ChangedTreeError, UnsafeTreeError, inspect_skill_tree, open_directory_root
from .integrity import TREE_HASH_VERSION
from .model import DesiredPolicy, DirectoryInspection, DirectoryLocations, DirectoryPolicy
from .records import field_path


def inspect_directory_skill(
    desired: DesiredPolicy, locations: DirectoryLocations, provider: str, name: str
) -> DirectoryInspection | LoadoutError:
    """Check one selected Skill's Source bytes and exact Directory provenance."""
    provider_policy = desired.providers.get(provider)
    if not isinstance(provider_policy, DirectoryPolicy):
        return _policy_error(
            field_path("sources", provider), "expected a configured Directory Source"
        )

    entry = provider_policy.entries.get(name)
    if entry is None:
        return _policy_error(field_path("library", name), "Skill is not selected for this Provider")

    root = locations.directory_roots.get(provider)
    root_field_path = field_path("directory_roots", provider)
    if root is None:
        return _policy_error(root_field_path, "missing Directory Provider root")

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
        return _mismatch_error(skill_field_path, "Skill lacks a regular SKILL.md")

    try:
        declared_name = _parse_frontmatter_name(markdown_prefix)
    except ValueError as exc:
        return _mismatch_error(skill_field_path, str(exc))

    if declared_name != name:
        return _mismatch_error(skill_field_path, "SKILL.md name differs from Library")

    if tree_sha256 != entry.tree_sha256:
        return _mismatch_error(
            field_path(field_path("library", name), "tree_sha256"),
            "Directory Skill tree differs from selected hash",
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
                return _mismatch_error(skill_field_path, f"SKILL.md is not UTF-8: {exc}")
            except OSError as exc:
                return _io_error(skill_field_path, f"cannot inspect Skill: {exc}")

            with open_directory_root(root) as reopened_fd:
                current_state = os.fstat(reopened_fd)
            if (initial_state.st_dev, initial_state.st_ino) != (
                current_state.st_dev,
                current_state.st_ino,
            ):
                return _mismatch_error(root_field_path, "Directory root changed during inspection")
    except UnsafeTreeError as exc:
        return _unsafe_tree_error(root_field_path, str(exc))
    except OSError as exc:
        return _io_error(root_field_path, f"cannot inspect Directory root: {exc}")

    return tree_sha256, markdown_prefix


def _parse_frontmatter_name(text: str) -> str:
    """Extract one declared Skill name or refuse malformed frontmatter."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("SKILL.md lacks frontmatter")
    try:
        stop = lines.index("---", 1)
    except ValueError as exc:
        raise ValueError("SKILL.md frontmatter is unterminated") from exc
    names = [line[5:].strip() for line in lines[1:stop] if line.startswith("name:")]
    if len(names) != 1:
        raise ValueError("SKILL.md must have exactly one name")
    return names[0]


def _policy_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.INVALID_POLICY, path, message)


def _mismatch_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.SOURCE_MISMATCH, path, message)


def _unsafe_tree_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.UNSAFE_TREE, path, message)


def _io_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.IO_FAILURE, path, message)
