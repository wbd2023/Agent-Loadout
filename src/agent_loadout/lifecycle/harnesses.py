"""
Lower pure HarnessBindings into discovery symlinks, check readiness, and apply deltas.
"""

import errno
import os
import stat
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..core.errors import ErrorCode, LoadoutError
from ..core.model import HarnessBinding
from ..core.path_syntax import parse_relative
from ..core.paths import ResolvedPaths
from ..core.records import is_clean_name
from ..storage.filesystem import read_bytes_no_follow, replace_symlink_atomic, write_bytes_atomic
from ..storage.locks import check_installation_pairing
from .generations import view_relative_path

_CONFLICTING_VIEW = "conflicting Views bound to destination {path!a}"
_NESTED_LINK = "Harness binding {path!a} nests inside another binding"
_OVERLAPS_TOOL_ROOT = "Harness binding {path!a} overlaps an Agent Loadout directory"
_MISSING_PARENT = "parent directory does not exist for Harness binding {path!a}"
_FOREIGN_OCCUPANT = "destination {path!a} is occupied by an unmanaged file or directory"
_FOREIGN_SYMLINK = "destination {path!a} points to an unmanaged symlink target {target!a}"
_LINK_MISSING = "Harness binding {path!a} is missing"
_LINK_WRONG_TARGET = "Harness binding {path!a} points to {actual!a} instead of {expected!a}"
_INVALID_GROUP_NAME = "addition group must be a clean ASCII kebab-case identifier"
_INVALID_ATTACH_TARGET = "target must be a normalised relative POSIX path below the project root"
_NO_ACTIVE_PUBLICATION = "no active Publication exists; run `agent-loadout apply` first"
_UNKNOWN_ADDITION_GROUP = "addition group {group!a} is not in the active Publication"
_AVAILABLE_ADDITION_GROUPS = (
    "addition group {group!a} is not in the active Publication (available: {available})"
)
_PROJECT_DIR_MISSING = "project directory {path!a} does not exist or is not a directory"
_UNSAFE_PARENT_COMPONENT = "project path component {path!a} is a link or non-directory"
_DIFFERENT_GROUP_ATTACHED = (
    "destination {path!a} is already attached to addition group {group!a}; run `detach` first"
)
_OCCUPANT_HINT = "{message}; use --target .omp/skills or harness-native configuration"
_GIT_EXCLUDE_TIMEOUT_SECONDS = 10


@dataclass(frozen=True, slots=True)
class AttachResult:
    """
    Outcome of attaching an active Addition set view to a project directory.
    """

    group: str
    path: Path
    target: str
    changed: bool
    git_exclude_path: Path | None
    git_exclude_updated: bool


@dataclass(frozen=True, slots=True)
class DetachResult:
    """
    Outcome of detaching an active Addition set view from a project directory.
    """

    group: str | None
    path: Path
    removed: bool
    git_exclude_path: Path | None
    git_exclude_updated: bool


@dataclass(frozen=True, slots=True)
class ResolvedLink:
    """
    One physical Harness discovery symlink derived from HarnessBindings.
    """

    path: Path
    target: str
    owners: tuple[str, ...]


def lower_bindings(
    bindings: Mapping[str, HarnessBinding], paths: ResolvedPaths
) -> tuple[ResolvedLink, ...] | LoadoutError:
    """
    Lower HarnessBindings to sorted physical symlinks, rejecting conflicts and overlaps.
    """
    protected = (paths.config_root, paths.state_root, paths.cache_root, paths.data_root)
    by_path: dict[Path, tuple[str, list[str]]] = {}

    for name in sorted(bindings):
        binding = bindings[name]
        dest = Path(binding.path)
        target = str(paths.current_path / view_relative_path(binding.view))

        if any(_paths_overlap(dest, root) for root in protected):
            return LoadoutError(
                ErrorCode.TOPOLOGY_CONFLICT,
                f"harness_bindings.{name}",
                _OVERLAPS_TOOL_ROOT.format(path=binding.path),
            )

        existing = by_path.get(dest)
        if existing is None:
            by_path[dest] = (target, [name])
        else:
            if existing[0] != target:
                return LoadoutError(
                    ErrorCode.TOPOLOGY_CONFLICT,
                    f"harness_bindings.{name}",
                    _CONFLICTING_VIEW.format(path=binding.path),
                )
            existing[1].append(name)

    ordered = sorted(by_path)
    for index, first in enumerate(ordered):
        for second in ordered[index + 1 :]:
            if _paths_overlap(first, second):
                return LoadoutError(
                    ErrorCode.TOPOLOGY_CONFLICT,
                    "harness_bindings",
                    _NESTED_LINK.format(path=str(second)),
                )

    return tuple(
        ResolvedLink(path=dest, target=by_path[dest][0], owners=tuple(by_path[dest][1]))
        for dest in ordered
    )


def check_link_readiness(
    target_links: Sequence[ResolvedLink],
    *,
    owned_links: Sequence[ResolvedLink] = (),
) -> LoadoutError | None:
    """
    Require existing real parent dirs and refuse unmanaged occupants at target paths.
    """
    drift = verify_links(owned_links)
    if drift is not None:
        return drift

    owned_by_path = {link.path: link.target for link in owned_links}

    for link in target_links:
        parent = link.path.parent
        try:
            parent_state = os.stat(parent)
        except OSError:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(parent),
                _MISSING_PARENT.format(path=str(link.path)),
            )
        if not stat.S_ISDIR(parent_state.st_mode):
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(parent),
                _MISSING_PARENT.format(path=str(link.path)),
            )

        actual = _read_link(link.path)
        if isinstance(actual, LoadoutError):
            return actual
        if actual is None:
            continue

        allowed = {link.target}
        if link.path in owned_by_path:
            allowed.add(owned_by_path[link.path])
        if actual not in allowed:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(link.path),
                _FOREIGN_SYMLINK.format(path=str(link.path), target=actual),
            )

    return None


def apply_link_delta(
    before_links: Sequence[ResolvedLink], after_links: Sequence[ResolvedLink]
) -> None:
    """
    Create/retarget active symlinks and remove retired symlinks that still match before.
    """
    after_by_path = {link.path: link.target for link in after_links}

    for link in after_links:
        try:
            if os.readlink(link.path) == link.target:
                continue
        except OSError:
            pass
        replace_symlink_atomic(link.path, link.target)

    for old in before_links:
        if old.path in after_by_path:
            continue
        try:
            if os.readlink(old.path) == old.target:
                os.unlink(old.path)
        except FileNotFoundError:
            continue


def verify_links(expected_links: Sequence[ResolvedLink]) -> LoadoutError | None:
    """
    Verify every expected Harness symlink exists and points at its exact target.
    """
    for link in expected_links:
        actual = _read_link(link.path)
        if isinstance(actual, LoadoutError):
            return actual
        if actual is None:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(link.path),
                _LINK_MISSING.format(path=str(link.path)),
            )

        if actual != link.target:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(link.path),
                _LINK_WRONG_TARGET.format(path=str(link.path), actual=actual, expected=link.target),
            )

    return None


def attach_project_group(
    paths: ResolvedPaths,
    group: str,
    project_dir: Path,
    *,
    target_rel: str = ".agents/skills",
    update_git_exclude: bool = True,
) -> AttachResult | LoadoutError:
    """
    Attach an active Addition set view to a project directory via an untracked symlink.
    """
    pairing_error = check_installation_pairing(paths)
    if pairing_error is not None:
        return pairing_error

    if not is_clean_name(group):
        return LoadoutError(ErrorCode.INVALID_POLICY, "group", _INVALID_GROUP_NAME)

    rel = _check_attach_target(target_rel)
    if isinstance(rel, LoadoutError):
        return rel

    resolved_project = _resolve_project_dir(project_dir)
    if isinstance(resolved_project, LoadoutError):
        return resolved_project

    additions_root = _require_additions_root(paths)
    if isinstance(additions_root, LoadoutError):
        return additions_root

    view_dir = additions_root / group
    if not view_dir.is_dir():
        available = sorted(p.name for p in additions_root.iterdir() if p.is_dir())
        message = (
            _AVAILABLE_ADDITION_GROUPS.format(group=group, available=", ".join(available))
            if available
            else _UNKNOWN_ADDITION_GROUP.format(group=group)
        )
        return LoadoutError(ErrorCode.NOT_FOUND, f"additions.{group}", message)

    link_path = resolved_project / rel
    overlap_error = _check_tool_root_overlap(link_path, paths)
    if overlap_error is not None:
        return overlap_error

    parent_check = _check_existing_parent_dirs(resolved_project, rel.parts[:-1])
    if parent_check is not None:
        return parent_check

    expected_target = str(view_dir)
    additions_prefix = f"{additions_root}/"
    actual = _read_link(link_path)
    if isinstance(actual, LoadoutError):
        if target_rel == ".agents/skills" and actual.code == ErrorCode.UNMANAGED_STATE:
            return LoadoutError(
                actual.code, actual.path, _OCCUPANT_HINT.format(message=actual.message)
            )
        return actual

    if actual is None:
        parent_error = _ensure_safe_parent_dirs(resolved_project, rel.parts[:-1])
        if parent_error is not None:
            return parent_error
        replace_symlink_atomic(link_path, expected_target)
        changed = True
    elif actual == expected_target:
        changed = False
    elif actual.startswith(additions_prefix):
        other = actual.removeprefix(additions_prefix)
        return LoadoutError(
            ErrorCode.TOPOLOGY_CONFLICT,
            str(link_path),
            _DIFFERENT_GROUP_ATTACHED.format(path=str(link_path), group=other),
        )
    else:
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(link_path),
            _FOREIGN_SYMLINK.format(path=str(link_path), target=actual),
        )

    git_exclude_path: Path | None = None
    git_exclude_updated = False
    if update_git_exclude:
        exclude_result = _ensure_git_exclude(resolved_project, link_path)
        if isinstance(exclude_result, LoadoutError):
            return exclude_result
        git_exclude_path, git_exclude_updated = exclude_result

    return AttachResult(
        group=group,
        path=link_path,
        target=expected_target,
        changed=changed,
        git_exclude_path=git_exclude_path,
        git_exclude_updated=git_exclude_updated,
    )


def detach_project_group(
    paths: ResolvedPaths,
    project_dir: Path,
    *,
    target_rel: str = ".agents/skills",
    update_git_exclude: bool = True,
) -> DetachResult | LoadoutError:
    """
    Detach an Addition set symlink from a project directory without touching foreign entries.
    """
    pairing_error = check_installation_pairing(paths)
    if pairing_error is not None:
        return pairing_error

    rel = _check_attach_target(target_rel)
    if isinstance(rel, LoadoutError):
        return rel

    resolved_project = _resolve_project_dir(project_dir)
    if isinstance(resolved_project, LoadoutError):
        return resolved_project

    link_path = resolved_project / rel
    parent_check = _check_existing_parent_dirs(resolved_project, rel.parts[:-1])
    if parent_check is not None:
        return parent_check

    actual = _read_link(link_path)
    if isinstance(actual, LoadoutError):
        return actual
    if actual is None:
        return DetachResult(
            group=None,
            path=link_path,
            removed=False,
            git_exclude_path=None,
            git_exclude_updated=False,
        )

    additions_prefix = f"{paths.current_path / 'views' / 'additions'}/"
    if not actual.startswith(additions_prefix):
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(link_path),
            _FOREIGN_SYMLINK.format(path=str(link_path), target=actual),
        )
    group = actual.removeprefix(additions_prefix)
    if not group or "/" in group:
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(link_path),
            _FOREIGN_SYMLINK.format(path=str(link_path), target=actual),
        )

    os.unlink(link_path)

    git_exclude_path: Path | None = None
    git_exclude_updated = False
    if update_git_exclude:
        exclude_result = _remove_git_exclude(resolved_project, link_path)
        if isinstance(exclude_result, LoadoutError):
            return exclude_result
        git_exclude_path, git_exclude_updated = exclude_result

    return DetachResult(
        group=group,
        path=link_path,
        removed=True,
        git_exclude_path=git_exclude_path,
        git_exclude_updated=git_exclude_updated,
    )


def _check_attach_target(target_rel: str) -> PurePosixPath | LoadoutError:
    rel = parse_relative(target_rel)
    if rel is None or rel == PurePosixPath("."):
        return LoadoutError(ErrorCode.INVALID_POLICY, "target", _INVALID_ATTACH_TARGET)
    return rel


def _resolve_project_dir(project_dir: Path) -> Path | LoadoutError:
    try:
        resolved = project_dir.resolve(strict=True)
    except OSError:
        return LoadoutError(
            ErrorCode.NOT_FOUND,
            str(project_dir),
            _PROJECT_DIR_MISSING.format(path=str(project_dir)),
        )
    if not resolved.is_dir():
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(resolved),
            _PROJECT_DIR_MISSING.format(path=str(resolved)),
        )
    return resolved


def _require_additions_root(paths: ResolvedPaths) -> Path | LoadoutError:
    if not paths.current_path.is_dir():
        return LoadoutError(ErrorCode.NOT_FOUND, str(paths.current_path), _NO_ACTIVE_PUBLICATION)

    additions_root = paths.current_path / "views" / "additions"
    if not additions_root.is_dir():
        return LoadoutError(ErrorCode.NOT_FOUND, str(additions_root), _NO_ACTIVE_PUBLICATION)

    return additions_root


def _check_tool_root_overlap(link_path: Path, paths: ResolvedPaths) -> LoadoutError | None:
    protected = (paths.config_root, paths.state_root, paths.cache_root, paths.data_root)
    for root in protected:
        candidates = (root, root.resolve()) if root.exists() else (root,)
        if any(_paths_overlap(link_path, candidate) for candidate in candidates):
            return LoadoutError(
                ErrorCode.TOPOLOGY_CONFLICT,
                str(link_path),
                _OVERLAPS_TOOL_ROOT.format(path=str(link_path)),
            )
    return None


def _check_existing_parent_dirs(project_root: Path, parts: tuple[str, ...]) -> LoadoutError | None:
    cursor = project_root
    for part in parts:
        cursor = cursor / part
        try:
            st = os.lstat(cursor)
        except FileNotFoundError:
            return None
        except OSError as exc:
            return LoadoutError(ErrorCode.IO_FAILURE, str(cursor), str(exc))

        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(cursor),
                _UNSAFE_PARENT_COMPONENT.format(path=str(cursor)),
            )
    return None


def _ensure_safe_parent_dirs(project_root: Path, parts: tuple[str, ...]) -> LoadoutError | None:
    cursor = project_root
    for part in parts:
        cursor = cursor / part
        try:
            st = os.lstat(cursor)
        except FileNotFoundError:
            try:
                os.mkdir(cursor, 0o755)
            except OSError as exc:
                return LoadoutError(ErrorCode.IO_FAILURE, str(cursor), str(exc))
            continue
        except OSError as exc:
            return LoadoutError(ErrorCode.IO_FAILURE, str(cursor), str(exc))

        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(cursor),
                _UNSAFE_PARENT_COMPONENT.format(path=str(cursor)),
            )
    return None


@dataclass(frozen=True, slots=True)
class _GitExcludeTarget:
    exclude_path: Path
    entry: str
    is_primary_worktree: bool


def _inspect_git_exclude(project_root: Path, link_path: Path) -> _GitExcludeTarget | None:
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(project_root),
                "rev-parse",
                "--show-toplevel",
                "--git-dir",
                "--git-common-dir",
                "--git-path",
                "info/exclude",
            ],
            capture_output=True,
            text=True,
            timeout=_GIT_EXCLUDE_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError, subprocess.TimeoutExpired:
        return None

    if proc.returncode != 0:
        return None

    lines = proc.stdout.splitlines()
    if len(lines) != 4:
        return None

    repo_root = Path(lines[0]).resolve()
    if not link_path.is_relative_to(repo_root):
        return None

    git_dir = _resolve_git_path(project_root, lines[1]).resolve()
    git_common = _resolve_git_path(project_root, lines[2]).resolve()
    raw_exclude = _resolve_git_path(project_root, lines[3])
    exclude_path = raw_exclude.parent.resolve() / raw_exclude.name
    entry = "/" + link_path.relative_to(repo_root).as_posix()
    return _GitExcludeTarget(
        exclude_path=exclude_path,
        entry=entry,
        is_primary_worktree=(git_dir == git_common),
    )


def _resolve_git_path(project_root: Path, raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else (project_root / path)


def _ensure_git_exclude(
    project_root: Path, link_path: Path
) -> tuple[Path | None, bool] | LoadoutError:
    target = _inspect_git_exclude(project_root, link_path)
    if target is None:
        return None, False

    exclude_path = target.exclude_path
    existing_text = ""
    mode = 0o644
    try:
        st = os.lstat(exclude_path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(exclude_path), str(exc))
    else:
        mode = stat.S_IMODE(st.st_mode)
        try:
            existing_text = read_bytes_no_follow(exclude_path).decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return LoadoutError(ErrorCode.IO_FAILURE, str(exclude_path), str(exc))

    bare_entry = target.entry.lstrip("/")
    existing_lines = existing_text.splitlines()
    if target.entry in existing_lines or bare_entry in existing_lines:
        return exclude_path, False

    try:
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(exclude_path.parent), str(exc))

    prefix = existing_text
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    new_bytes = (prefix + target.entry + "\n").encode("utf-8")
    try:
        write_bytes_atomic(exclude_path, new_bytes, mode=mode)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(exclude_path), str(exc))

    return exclude_path, True


def _remove_git_exclude(
    project_root: Path, link_path: Path
) -> tuple[Path | None, bool] | LoadoutError:
    target = _inspect_git_exclude(project_root, link_path)
    if target is None:
        return None, False

    exclude_path = target.exclude_path
    if not target.is_primary_worktree:
        return exclude_path, False

    try:
        st = os.lstat(exclude_path)
    except FileNotFoundError:
        return exclude_path, False
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(exclude_path), str(exc))

    mode = stat.S_IMODE(st.st_mode)
    try:
        existing_text = read_bytes_no_follow(exclude_path).decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(exclude_path), str(exc))

    lines = existing_text.splitlines()
    filtered = [line for line in lines if line != target.entry]
    if len(filtered) == len(lines):
        return exclude_path, False

    new_text = "\n".join(filtered) + ("\n" if filtered else "")
    try:
        write_bytes_atomic(exclude_path, new_text.encode("utf-8"), mode=mode)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(exclude_path), str(exc))

    return exclude_path, True


def _read_link(path: Path) -> str | None | LoadoutError:
    try:
        return os.readlink(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.EINVAL:  # The destination exists but is not a symlink.
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE, str(path), _FOREIGN_OCCUPANT.format(path=str(path))
            )
        return LoadoutError(ErrorCode.IO_FAILURE, str(path), str(exc))


def _paths_overlap(first: Path, second: Path) -> bool:
    return first == second or first in second.parents or second in first.parents
