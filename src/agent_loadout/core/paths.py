"""
Resolve standard XDG placement for configuration, state, cache, and installed data.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from .errors import ErrorCode, LoadoutError
from .fields import Address, ValueNode
from .path_syntax import parse_absolute

_APP_DIR = "agent-loadout"

_HOME_REQUIRED = "HOME must be a normalised absolute POSIX path"
_XDG_PATH_INVALID = "{var} must be a normalised absolute POSIX path"
_OVERLAPPING_ROOTS = "Agent Loadout directory overlaps {other!a}"


@dataclass(frozen=True, slots=True)
class ResolvedPaths:
    """
    Authoritative XDG directory roots for one Agent Loadout installation.
    """

    config_root: Path
    state_root: Path
    cache_root: Path
    data_root: Path

    @property
    def desired_path(self) -> Path:
        return self.config_root / "desired.json"

    @property
    def locations_path(self) -> Path:
        return self.config_root / "locations.json"

    @property
    def state_lock_path(self) -> Path:
        return self.state_root / "catalog.lock"

    @property
    def data_lock_path(self) -> Path:
        return self.data_root / ".lock"

    @property
    def installation_path(self) -> Path:
        return self.state_root / "installation.json"

    @property
    def data_installation_path(self) -> Path:
        return self.data_root / "installation.json"

    @property
    def reviews_path(self) -> Path:
        return self.state_root / "reviews.json"

    @property
    def observations_path(self) -> Path:
        return self.state_root / "observations.json"

    @property
    def publications_path(self) -> Path:
        return self.state_root / "publications.json"

    @property
    def journals_dir(self) -> Path:
        return self.state_root / "journals"

    @property
    def plans_dir(self) -> Path:
        return self.state_root / "plans"

    @property
    def preparations_dir(self) -> Path:
        return self.state_root / "preparations"

    @property
    def git_cache_dir(self) -> Path:
        return self.cache_root / "sources"

    @property
    def generations_dir(self) -> Path:
        return self.data_root / "generations"

    @property
    def publications_dir(self) -> Path:
        return self.data_root / "publications"

    @property
    def staging_dir(self) -> Path:
        return self.data_root / ".staging"

    @property
    def current_path(self) -> Path:
        return self.data_root / "current"


def resolve_paths(env: Mapping[str, str] | None = None) -> ResolvedPaths | LoadoutError:
    """
    Resolve XDG config, state, cache, and data roots without touching the filesystem.
    """
    source = os.environ if env is None else env
    raw_home = source.get("HOME")
    if not raw_home or parse_absolute(raw_home) is None:
        return LoadoutError.at(
            ErrorCode.INVALID_POLICY, Address[ValueNode](context="HOME"), _HOME_REQUIRED
        )

    home = Path(raw_home)
    config_base = _resolve_xdg(source, "XDG_CONFIG_HOME", home / ".config")
    if isinstance(config_base, LoadoutError):
        return config_base

    state_base = _resolve_xdg(source, "XDG_STATE_HOME", home / ".local" / "state")
    if isinstance(state_base, LoadoutError):
        return state_base

    cache_base = _resolve_xdg(source, "XDG_CACHE_HOME", home / ".cache")
    if isinstance(cache_base, LoadoutError):
        return cache_base

    data_base = _resolve_xdg(source, "XDG_DATA_HOME", home / ".local" / "share")
    if isinstance(data_base, LoadoutError):
        return data_base

    paths = ResolvedPaths(
        config_root=config_base / _APP_DIR,
        state_root=state_base / _APP_DIR,
        cache_root=cache_base / _APP_DIR,
        data_root=data_base / _APP_DIR,
    )
    roots = paths.config_root, paths.state_root, paths.cache_root, paths.data_root
    for first, second in combinations(roots, 2):
        if first.is_relative_to(second) or second.is_relative_to(first):
            return LoadoutError(
                ErrorCode.INVALID_POLICY, str(first), _OVERLAPPING_ROOTS.format(other=str(second))
            )

    return paths


def _resolve_xdg(env: Mapping[str, str], var: str, default: Path) -> Path | LoadoutError:
    value = env.get(var)
    if not value:
        return default

    if parse_absolute(value) is None:
        return LoadoutError.at(
            ErrorCode.INVALID_POLICY,
            Address[ValueNode](context=var),
            _XDG_PATH_INVALID.format(var=var),
        )

    return Path(value)
