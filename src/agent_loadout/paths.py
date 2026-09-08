from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _xdg_directory(variable: str, fallback: Path) -> Path:
    value = os.environ.get(variable)
    if not value:
        return fallback

    path = Path(value)
    return path.resolve() if path.is_absolute() else fallback


@dataclass(frozen=True, slots=True)
class LoadoutPaths:
    home: Path
    config_home: Path
    state_home: Path
    cache_home: Path

    @classmethod
    def from_environment(cls) -> LoadoutPaths:
        home = Path(os.environ.get("HOME", str(Path.home()))).expanduser().resolve()
        return cls(
            home=home,
            config_home=_xdg_directory("XDG_CONFIG_HOME", home / ".config"),
            state_home=_xdg_directory("XDG_STATE_HOME", home / ".local" / "state"),
            cache_home=_xdg_directory("XDG_CACHE_HOME", home / ".cache"),
        )

    @property
    def agents(self) -> Path:
        return self.home / ".agents"

    @property
    def config(self) -> Path:
        return self.config_home / "agent-loadout"

    @property
    def state(self) -> Path:
        return self.state_home / "agent-loadout"

    @property
    def cache(self) -> Path:
        return self.cache_home / "agent-loadout"

    @property
    def catalog(self) -> Path:
        return self.config / "skill-catalog.json"

    @property
    def evidence(self) -> Path:
        return self.config / "skill-evidence.json"

    @property
    def owned(self) -> Path:
        return self.agents / "skill-sources" / "william" / "skills"

    @property
    def bundles(self) -> Path:
        return self.agents / "skill-bundles"

    @property
    def shared(self) -> Path:
        return self.agents / "skills"

    @property
    def adapters(self) -> Path:
        return self.agents / "skill-adapters"

    @property
    def sources(self) -> Path:
        return self.cache / "sources"

    @property
    def live_catalog(self) -> Path:
        return self.agents / "skill-catalog.json"

    @property
    def live_evidence(self) -> Path:
        return self.agents / "skill-evidence.json"

    @property
    def claude(self) -> Path:
        return self.home / ".claude" / "skills"

    @property
    def omp_config(self) -> Path:
        return self.home / ".omp" / "agent" / "config.yml"

    @property
    def transactions(self) -> Path:
        return self.state / "publications"

    @property
    def lock(self) -> Path:
        return self.state / "catalog.lock"


DEFAULT_PATHS = LoadoutPaths.from_environment()
