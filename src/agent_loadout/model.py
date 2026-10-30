"""Immutable values for portable policy and machine-local Directory roots."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True, slots=True)
class DirectorySelection:
    """A Skill path within a Directory Source."""

    path: str


@dataclass(frozen=True, slots=True)
class GitSelection:
    """An exact revision and Skill path within a Git Source."""

    revision: str
    path: str


type SkillSelection = DirectorySelection | GitSelection


@dataclass(frozen=True, slots=True)
class Available:
    """Desired Library state without archival."""


@dataclass(frozen=True, slots=True)
class Archived:
    """Desired Library state with a reason for retaining unexposed content."""

    reason: str


type LibraryState = Available | Archived


@dataclass(frozen=True, slots=True)
class LibraryEntry[Selection: SkillSelection]:
    """One desired Skill, keyed by name within its Provider's entries."""

    selection: Selection
    tree_sha256: str
    state: LibraryState
    former_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DirectoryPolicy:
    """Directory Source policy and its selected Skills."""

    entries: Mapping[str, LibraryEntry[DirectorySelection]]


@dataclass(frozen=True, slots=True)
class GitPolicy:
    """Git Source policy and its selected Skills."""

    repository: str
    skill_roots: tuple[str, ...]
    minimum_soak: timedelta
    entries: Mapping[str, LibraryEntry[GitSelection]]


type ProviderPolicy = DirectoryPolicy | GitPolicy


@dataclass(frozen=True, slots=True)
class Loadout:
    """Shared Skill names plus fixed OMP and Claude additions."""

    shared: tuple[str, ...]
    omp_additions: tuple[str, ...]
    claude_additions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DesiredPolicy:
    """Portable policy grouped by Provider."""

    providers: Mapping[str, ProviderPolicy]
    loadout: Loadout


@dataclass(frozen=True, slots=True)
class DirectoryLocations:
    """Machine-local roots keyed by Directory Provider."""

    directory_roots: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class DirectoryProvenance:
    """The exact resolved Directory origin of observed Skill content."""

    root: str
    path: str


@dataclass(frozen=True, slots=True)
class GitProvenance:
    """The exact repository, commit and path identifying Git Skill content."""

    repository: str
    revision: str
    path: str


type SourceProvenance = DirectoryProvenance | GitProvenance


@dataclass(frozen=True, slots=True)
class SkillInspection:
    """Observed Skill identity and provenance that match the selected policy."""

    provider: str
    name: str
    provenance: SourceProvenance
    tree_hash_version: int
    tree_sha256: str
