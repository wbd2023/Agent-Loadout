"""Authoritative wire fields, structural groups, and addresses for v1 configuration."""

from typing import Final

from .fields import Address, Field, MapNode, RecordNode, RecordSpec, SequenceNode, ValueNode


class Additions(RecordNode):
    """Agent-specific additions to the shared Loadout."""

    omp: Final[Field[Additions, SequenceNode[ValueNode]]] = Field("omp")
    claude: Final[Field[Additions, SequenceNode[ValueNode]]] = Field("claude")


class Loadout(RecordNode):
    """The shared Loadout and per-agent additions."""

    shared: Final[Field[Loadout, SequenceNode[ValueNode]]] = Field("shared")
    additions: Final[Field[Loadout, Additions]] = Field("additions")


class LibraryEntry(RecordNode):
    """One flat Library entry before domain validation and Provider grouping."""

    provider: Final[Field[LibraryEntry, ValueNode]] = Field("provider")
    path: Final[Field[LibraryEntry, ValueNode]] = Field("path")
    tree_sha256: Final[Field[LibraryEntry, ValueNode]] = Field("tree_sha256")
    state: Final[Field[LibraryEntry, ValueNode]] = Field("state")
    revision: Final[Field[LibraryEntry, ValueNode]] = Field("revision")
    former_names: Final[Field[LibraryEntry, SequenceNode[ValueNode]]] = Field("former_names")
    archive_reason: Final[Field[LibraryEntry, ValueNode]] = Field("archive_reason")


class Source(RecordNode):
    """The shared field vocabulary for Directory and Git Source variants."""

    kind: Final[Field[Source, ValueNode]] = Field("kind")
    repository: Final[Field[Source, ValueNode]] = Field("repository")
    skill_roots: Final[Field[Source, SequenceNode[ValueNode]]] = Field("skill_roots")
    minimum_soak_seconds: Final[Field[Source, ValueNode]] = Field("minimum_soak_seconds")


class Desired(RecordNode):
    """The portable desired document."""

    schema_version: Final[Field[Desired, ValueNode]] = Field("schema_version")
    sources: Final[Field[Desired, MapNode[Source]]] = Field("sources")
    library: Final[Field[Desired, MapNode[LibraryEntry]]] = Field("library")
    loadout: Final[Field[Desired, Loadout]] = Field("loadout")


class Locations(RecordNode):
    """The machine-local Directory Source bindings."""

    schema_version: Final[Field[Locations, ValueNode]] = Field("schema_version")
    directory_roots: Final[Field[Locations, MapNode[ValueNode]]] = Field("directory_roots")


DESIRED_SPEC: Final[RecordSpec[Desired]] = RecordSpec(
    required=(
        Desired.schema_version,
        Desired.sources,
        Desired.library,
        Desired.loadout,
    ),
)
LOCATIONS_SPEC: Final[RecordSpec[Locations]] = RecordSpec(
    required=(Locations.schema_version, Locations.directory_roots),
)
DIRECTORY_SOURCE_SPEC: Final[RecordSpec[Source]] = RecordSpec(required=(Source.kind,))
GIT_SOURCE_SPEC: Final[RecordSpec[Source]] = RecordSpec(
    required=(
        Source.kind,
        Source.repository,
        Source.skill_roots,
        Source.minimum_soak_seconds,
    ),
)
LIBRARY_ENTRY_SPEC: Final[RecordSpec[LibraryEntry]] = RecordSpec(
    required=(
        LibraryEntry.provider,
        LibraryEntry.path,
        LibraryEntry.tree_sha256,
        LibraryEntry.state,
    ),
    optional=(LibraryEntry.revision, LibraryEntry.former_names, LibraryEntry.archive_reason),
)
LOADOUT_SPEC: Final[RecordSpec[Loadout]] = RecordSpec(
    required=(Loadout.shared, Loadout.additions),
)
ADDITIONS_SPEC: Final[RecordSpec[Additions]] = RecordSpec(
    required=(Additions.omp, Additions.claude),
)

DESIRED_VERSION: Final = 1
LOCATIONS_VERSION: Final = 1
DIRECTORY_KIND: Final = "directory"
GIT_KIND: Final = "git"
AVAILABLE_STATE: Final = "available"
ARCHIVED_STATE: Final = "archived"

DESIRED_ROOT: Final[Address[Desired]] = Address()
LOCATIONS_ROOT: Final[Address[Locations]] = Address()
DESIRED_CONTEXT: Final[Address[Desired]] = Address(context="desired")
LOCATIONS_CONTEXT: Final[Address[Locations]] = Address(context="locations")

SOURCES: Final = DESIRED_ROOT.field(Desired.sources)
LIBRARY: Final = DESIRED_ROOT.field(Desired.library)
LOADOUT: Final = DESIRED_ROOT.field(Desired.loadout)
ADDITIONS: Final = LOADOUT.field(Loadout.additions)
DIRECTORY_ROOTS: Final = LOCATIONS_ROOT.field(Locations.directory_roots)
