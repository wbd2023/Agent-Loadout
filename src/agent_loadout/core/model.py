"""
Immutable values for portable policy and machine-local bindings.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta

_NAME_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789-"


def is_clean_name(value: str) -> bool:
    """
    Check the common ASCII name grammar for portable and machine-local keys.
    """
    return (
        bool(value)
        and value[0] != "-"
        and value[-1] != "-"
        and "--" not in value
        and all(char in _NAME_CHARS for char in value)
    )


@dataclass(frozen=True, slots=True)
class DirectorySelection:
    """
    A Skill path within a Directory Source.
    """

    path: str


@dataclass(frozen=True, slots=True)
class GitSelection:
    """
    A Git pin and optional update notes. Only the revision and path select content.
    """

    revision: str
    path: str
    retain_reason: str | None = None
    renamed_to: str | None = None


type SkillSelection = DirectorySelection | GitSelection


@dataclass(frozen=True, slots=True)
class Available:
    """
    Desired Library state without archival.
    """


@dataclass(frozen=True, slots=True)
class Archived:
    """
    Desired Library state with a reason for retaining unexposed content.
    """

    reason: str


type LibraryState = Available | Archived


@dataclass(frozen=True, slots=True)
class LibraryEntry[Selection: SkillSelection]:
    """
    One desired Skill, keyed by name within its Provider's entries.
    """

    selection: Selection
    tree_sha256: str
    state: LibraryState
    former_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DirectoryPolicy:
    """
    Directory Source policy and its selected Skills.
    """

    entries: Mapping[str, LibraryEntry[DirectorySelection]]


@dataclass(frozen=True, slots=True)
class GitPolicy:
    """
    Git Source policy and its selected Skills.
    """

    repository: str
    skill_roots: tuple[str, ...]
    minimum_soak: timedelta
    entries: Mapping[str, LibraryEntry[GitSelection]]


type ProviderPolicy = DirectoryPolicy | GitPolicy


@dataclass(frozen=True, slots=True)
class Loadout:
    """
    The shared Skill set and named portable addition sets.
    """

    shared: tuple[str, ...]
    additions: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class DesiredPolicy:
    """
    Portable policy grouped by Provider.
    """

    providers: Mapping[str, ProviderPolicy]
    loadout: Loadout


@dataclass(frozen=True, slots=True)
class Shared:
    """
    Select the shared Loadout.
    """


@dataclass(frozen=True, slots=True)
class Additions:
    """
    Select only one named addition set.
    """

    addition_set: str


@dataclass(frozen=True, slots=True)
class Effective:
    """
    Select the shared Loadout and one named addition set.
    """

    addition_set: str


type ViewSelection = Shared | Additions | Effective


@dataclass(frozen=True, slots=True)
class HarnessBinding:
    """
    Select a View at an explicit machine-local symlink path.
    """

    path: str
    view: ViewSelection


@dataclass(frozen=True, slots=True)
class MachineBindings:
    """
    Machine-local Directory Source roots and Harness discovery links.
    """

    directory_roots: Mapping[str, str]
    harness_bindings: Mapping[str, HarnessBinding]


@dataclass(frozen=True, slots=True)
class DirectoryProvenance:
    """
    The exact resolved Directory origin of observed Skill content.
    """

    root: str
    path: str


@dataclass(frozen=True, slots=True)
class GitProvenance:
    """
    The exact repository, commit and path identifying Git Skill content.
    """

    repository: str
    revision: str
    path: str


type SourceProvenance = DirectoryProvenance | GitProvenance


@dataclass(frozen=True, slots=True)
class TreeIdentity:
    """
    The identity of Skill content under one tree hash version.
    """

    version: int
    sha256: str


@dataclass(frozen=True, slots=True)
class SkillSubject:
    """
    One exact Skill identity and resolved Source provenance.
    """

    name: str
    provider: str
    provenance: SourceProvenance
    tree: TreeIdentity


@dataclass(frozen=True, slots=True)
class SkillInspection:
    """
    Observed Skill identity and provenance that match the selected policy.
    """

    subject: SkillSubject
