"""
Lower pure HarnessBindings into discovery symlinks, check readiness, and apply deltas.
"""

import os
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.errors import ErrorCode, LoadoutError
from ..core.model import HarnessBinding
from ..core.paths import ResolvedPaths
from ..storage.filesystem import replace_symlink_atomic
from .generations import view_relative_path

_CONFLICTING_VIEW = "conflicting Views bound to destination {path!a}"
_NESTED_LINK = "Harness binding {path!a} nests inside another binding"
_OVERLAPS_TOOL_ROOT = "Harness binding {path!a} overlaps an Agent Loadout directory"
_MISSING_PARENT = "parent directory does not exist for Harness binding {path!a}"
_FOREIGN_OCCUPANT = "destination {path!a} is occupied by an unmanaged file or directory"
_FOREIGN_SYMLINK = "destination {path!a} points to an unmanaged symlink target {target!a}"
_LINK_MISSING = "Harness binding {path!a} is missing"
_LINK_WRONG_TARGET = "Harness binding {path!a} points to {actual!a} instead of {expected!a}"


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

        try:
            state = os.lstat(link.path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            return LoadoutError(ErrorCode.IO_FAILURE, str(link.path), str(exc))

        if not stat.S_ISLNK(state.st_mode):
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(link.path),
                _FOREIGN_OCCUPANT.format(path=str(link.path)),
            )

        actual = os.readlink(link.path)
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
        try:
            state = os.lstat(link.path)
        except FileNotFoundError:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(link.path),
                _LINK_MISSING.format(path=str(link.path)),
            )
        except OSError as exc:
            return LoadoutError(ErrorCode.IO_FAILURE, str(link.path), str(exc))

        if not stat.S_ISLNK(state.st_mode):
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(link.path),
                _FOREIGN_OCCUPANT.format(path=str(link.path)),
            )

        actual = os.readlink(link.path)
        if actual != link.target:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(link.path),
                _LINK_WRONG_TARGET.format(path=str(link.path), actual=actual, expected=link.target),
            )

    return None


def _paths_overlap(first: Path, second: Path) -> bool:
    return first == second or first in second.parents or second in first.parents
