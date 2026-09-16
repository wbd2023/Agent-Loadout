"""Pure, immutable domain values for Agent Loadout."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

type ProviderId = str
type SkillName = str
type TreeSha256 = str
type GitRevision = str
type DerivedId = str


class SourceKind(StrEnum):
    directory = "directory"
    git = "git"


@dataclass(frozen=True, slots=True)
class DirectorySource:
    """A Provider's directly inspected local Skill root."""

    root: str
    kind: SourceKind = field(default=SourceKind.directory, init=False)


@dataclass(frozen=True, slots=True)
class GitSource:
    """A Provider's HTTPS Git Source and its current observation policy."""

    repository: str
    skill_roots: tuple[str, ...]
    minimum_soak_seconds: int
    kind: SourceKind = field(default=SourceKind.git, init=False)


type Source = DirectorySource | GitSource


class LibraryState(StrEnum):
    available = "available"
    archived = "archived"


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    """The one selected Provider's reviewed contents for a clean Skill name."""

    provider: ProviderId
    path: str
    tree_sha256: TreeSha256
    state: LibraryState
    revision: GitRevision | None = None
    archive_reason: str | None = None
    former_names: tuple[SkillName, ...] = ()


class Harness(StrEnum):
    omp = "omp"
    claude = "claude"


@dataclass(frozen=True, slots=True)
class Loadout:
    """The exact cross-Harness exposure selection for the Library."""

    shared: tuple[SkillName, ...]
    additions: Mapping[Harness, tuple[SkillName, ...]]


@dataclass(frozen=True, slots=True)
class DesiredState:
    """The complete human-owned desired configuration document."""

    schema_version: int
    sources: Mapping[ProviderId, Source]
    library: Mapping[SkillName, LibraryEntry]
    loadout: Loadout


@dataclass(frozen=True, slots=True)
class VersionedTreeIdentity:
    """The versioned, content-and-mode identity of one Skill tree."""

    tree_hash_version: int
    tree_sha256: TreeSha256


@dataclass(frozen=True, slots=True)
class ResolvedDirectoryProvenance:
    """Immutable directory provenance retained independently of current Source policy."""

    root: str
    path: str


@dataclass(frozen=True, slots=True)
class ResolvedGitProvenance:
    """Immutable Git provenance retained independently of current Source policy."""

    repository: str
    revision: GitRevision
    path: str


type ResolvedProvenance = ResolvedDirectoryProvenance | ResolvedGitProvenance


class ApprovalBasis(StrEnum):
    assisted_review = "assisted_review"
    owned_review = "owned_review"
    baseline_import = "baseline_import"


@dataclass(frozen=True, slots=True)
class Approval:
    """A Review fact authorizing one exact named and sourced Skill tree."""

    name: SkillName
    provider: ProviderId
    tree: VersionedTreeIdentity
    provenance: ResolvedProvenance
    basis: ApprovalBasis
    recorded_at: datetime
    preparation_id: DerivedId | None = None
    baseline_import_id: DerivedId | None = None


@dataclass(frozen=True, slots=True)
class Revocation:
    """A sticky Review fact prohibiting one exact versioned Skill tree."""

    tree: VersionedTreeIdentity
    reason: str
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class ReviewAuthority:
    """The complete append-only set of current approvals and revocations."""

    schema_version: int
    approvals: tuple[Approval, ...]
    revocations: tuple[Revocation, ...]


@dataclass(frozen=True, slots=True)
class Observation:
    """The first successful local observation of a normalized Git commit."""

    repository: str
    revision: GitRevision
    first_observed_at: datetime


@dataclass(frozen=True, slots=True)
class ObservationState:
    """The durable clock floor and all first-observed Git revisions."""

    schema_version: int
    clock_floor: datetime
    observations: tuple[Observation, ...]


class ManagedState(StrEnum):
    absent = "absent"
    managed = "managed"
    interrupted = "interrupted"
