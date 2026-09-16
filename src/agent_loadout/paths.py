from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


def _xdg_path(environment: Mapping[str, str], variable: str, fallback: Path) -> Path:
    value = environment.get(variable)
    if value is None:
        return fallback

    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else fallback


@dataclass(frozen=True, slots=True)
class LoadoutPaths:
    home: Path
    config_home: Path
    state_home: Path
    cache_home: Path

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> LoadoutPaths:
        values = os.environ if environment is None else environment
        home = Path(values.get("HOME", str(Path.home()))).expanduser().resolve()
        return cls(
            home=home,
            config_home=_xdg_path(values, "XDG_CONFIG_HOME", home / ".config"),
            state_home=_xdg_path(values, "XDG_STATE_HOME", home / ".local" / "state"),
            cache_home=_xdg_path(values, "XDG_CACHE_HOME", home / ".cache"),
        )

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
    def desired(self) -> Path:
        return self.config / "desired.json"

    @property
    def reviews(self) -> Path:
        return self.state / "reviews.json"

    @property
    def observations(self) -> Path:
        return self.state / "observations.json"

    @property
    def preparations(self) -> Path:
        return self.state / "preparations"

    @property
    def plans(self) -> Path:
        return self.state / "plans"

    @property
    def journals(self) -> Path:
        return self.state / "journals"

    @property
    def lock(self) -> Path:
        return self.state / "lifecycle.lock"

    @property
    def source_cache(self) -> Path:
        return self.cache / "sources"

    @property
    def runtime(self) -> Path:
        return self.home / ".agents" / "agent-loadout"

    @property
    def generations(self) -> Path:
        return self.runtime / "generations"

    @property
    def publications(self) -> Path:
        return self.runtime / "publications"

    @property
    def current(self) -> Path:
        return self.runtime / "current"

    @property
    def shared_skills(self) -> Path:
        return self.home / ".agents" / "skills"

    @property
    def claude_skills(self) -> Path:
        return self.home / ".claude" / "skills"

    @property
    def omp_config(self) -> Path:
        return self.home / ".omp" / "agent" / "config.yml"
