"""Read-only inspection of explicitly selected Directory Skills."""

import os

from .errors import ErrorCode, LoadoutError
from .filesystem import ChangedTreeError, UnsafeTreeError, directory_root, inspect_skill_tree
from .integrity import TREE_HASH_VERSION
from .model import DesiredPolicy, DirectoryInspection, DirectoryLocations, DirectoryPolicy


def inspect_directory_skill(
    desired: DesiredPolicy, locations: DirectoryLocations, provider: str, name: str
) -> DirectoryInspection | LoadoutError:
    """Check one selected Skill's Source bytes and exact Directory provenance."""
    source = desired.providers.get(provider)
    if not isinstance(source, DirectoryPolicy):
        return LoadoutError(
            ErrorCode.INVALID_POLICY,
            f"sources.{provider}",
            "expected a configured Directory Source",
        )

    entry = source.entries.get(name)
    if entry is None:
        return LoadoutError(
            ErrorCode.INVALID_POLICY, f"library.{name}", "Skill is not selected for this Provider"
        )

    root = locations.directory_roots.get(provider)
    root_path = f"directory_roots.{provider}"
    if root is None:
        return LoadoutError(ErrorCode.INVALID_POLICY, root_path, "missing Directory Provider root")

    skill_path = f"library.{name}.path"
    # Outer errors belong to the Directory root binding, including its final recheck.
    # Inner errors belong to the selected Skill path in the Library.
    try:
        with directory_root(root) as root_fd:
            initial = os.fstat(root_fd)
            try:
                actual_hash, frontmatter = inspect_skill_tree(root_fd, entry.selection.path)
            except UnsafeTreeError as exc:
                return LoadoutError(ErrorCode.UNSAFE_TREE, skill_path, str(exc))
            except ChangedTreeError as exc:
                return LoadoutError(ErrorCode.SOURCE_MISMATCH, skill_path, str(exc))
            except UnicodeDecodeError as exc:
                return LoadoutError(
                    ErrorCode.SOURCE_MISMATCH, skill_path, f"SKILL.md is not UTF-8: {exc}"
                )
            except OSError as exc:
                return LoadoutError(
                    ErrorCode.IO_FAILURE, skill_path, f"cannot inspect Skill: {exc}"
                )

            with directory_root(root) as current_fd:
                current = os.fstat(current_fd)
            if (initial.st_dev, initial.st_ino) != (current.st_dev, current.st_ino):
                return LoadoutError(
                    ErrorCode.SOURCE_MISMATCH, root_path, "Directory root changed during inspection"
                )
    except UnsafeTreeError as exc:
        return LoadoutError(ErrorCode.UNSAFE_TREE, root_path, str(exc))
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, root_path, f"cannot inspect Directory root: {exc}"
        )

    if frontmatter is None:
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, skill_path, "Skill lacks a regular SKILL.md")
    try:
        found_name = _parse_frontmatter_name(frontmatter)
    except ValueError as exc:
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, skill_path, str(exc))
    if found_name != name:
        return LoadoutError(
            ErrorCode.SOURCE_MISMATCH, skill_path, "SKILL.md name differs from Library"
        )

    if actual_hash != entry.tree_sha256:
        return LoadoutError(
            ErrorCode.SOURCE_MISMATCH,
            f"library.{name}.tree_sha256",
            "Directory Skill tree differs from selected hash",
        )

    return DirectoryInspection(
        provider=provider,
        name=name,
        root=root,
        path=entry.selection.path,
        tree_hash_version=TREE_HASH_VERSION,
        tree_sha256=actual_hash,
    )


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
