"""
Authoritative wire fields, structural groups, and addresses for schema 2.
"""

from typing import Final

from .fields import Address, Field, MapNode, RecordNode, RecordSpec, SequenceNode, ValueNode


class Loadout(RecordNode):
    """
    The shared Loadout and named portable addition sets.
    """

    shared: Final[Field[Loadout, SequenceNode[ValueNode]]] = Field("shared")
    additions: Final[Field[Loadout, MapNode[SequenceNode[ValueNode]]]] = Field("additions")


class LibraryEntry(RecordNode):
    """
    One desired Skill selection in the flat wire Library.
    """

    provider: Final[Field[LibraryEntry, ValueNode]] = Field("provider")
    path: Final[Field[LibraryEntry, ValueNode]] = Field("path")
    tree_sha256: Final[Field[LibraryEntry, ValueNode]] = Field("tree_sha256")
    state: Final[Field[LibraryEntry, ValueNode]] = Field("state")
    revision: Final[Field[LibraryEntry, ValueNode]] = Field("revision")
    retain_reason: Final[Field[LibraryEntry, ValueNode]] = Field("retain_reason")
    renamed_to: Final[Field[LibraryEntry, ValueNode]] = Field("renamed_to")
    archive_reason: Final[Field[LibraryEntry, ValueNode]] = Field("archive_reason")
    former_names: Final[Field[LibraryEntry, SequenceNode[ValueNode]]] = Field("former_names")


class Source(RecordNode):
    """
    The shared field vocabulary for Directory and Git Source definitions.
    """

    kind: Final[Field[Source, ValueNode]] = Field("kind")
    repository: Final[Field[Source, ValueNode]] = Field("repository")
    skill_roots: Final[Field[Source, SequenceNode[ValueNode]]] = Field("skill_roots")
    minimum_soak_seconds: Final[Field[Source, ValueNode]] = Field("minimum_soak_seconds")


class Desired(RecordNode):
    """
    The portable desired.json document.
    """

    schema_version: Final[Field[Desired, ValueNode]] = Field("schema_version")
    sources: Final[Field[Desired, MapNode[Source]]] = Field("sources")
    library: Final[Field[Desired, MapNode[LibraryEntry]]] = Field("library")
    loadout: Final[Field[Desired, Loadout]] = Field("loadout")


class View(RecordNode):
    """
    The field vocabulary for View selection variants.
    """

    kind: Final[Field[View, ValueNode]] = Field("kind")
    addition_set: Final[Field[View, ValueNode]] = Field("addition_set")


class Binding(RecordNode):
    """
    One machine-local Harness symlink binding.
    """

    path: Final[Field[Binding, ValueNode]] = Field("path")
    view: Final[Field[Binding, View]] = Field("view")


class Locations(RecordNode):
    """
    Machine-local Directory roots and Harness bindings.
    """

    schema_version: Final[Field[Locations, ValueNode]] = Field("schema_version")
    directory_roots: Final[Field[Locations, MapNode[ValueNode]]] = Field("directory_roots")
    harness_bindings: Final[Field[Locations, MapNode[Binding]]] = Field("harness_bindings")


DESIRED_SPEC: Final[RecordSpec[Desired]] = RecordSpec(
    required=(
        Desired.schema_version,
        Desired.sources,
        Desired.library,
        Desired.loadout,
    ),
)
LOCATIONS_SPEC: Final[RecordSpec[Locations]] = RecordSpec(
    required=(Locations.schema_version, Locations.directory_roots, Locations.harness_bindings),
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
    optional=(
        LibraryEntry.revision,
        LibraryEntry.retain_reason,
        LibraryEntry.renamed_to,
        LibraryEntry.archive_reason,
        LibraryEntry.former_names,
    ),
)
LOADOUT_SPEC: Final[RecordSpec[Loadout]] = RecordSpec(
    required=(Loadout.shared, Loadout.additions),
)
BINDING_SPEC: Final[RecordSpec[Binding]] = RecordSpec(
    required=(Binding.path, Binding.view),
)
SHARED_VIEW_SPEC: Final[RecordSpec[View]] = RecordSpec(required=(View.kind,))
ADDITION_SET_VIEW_SPEC: Final[RecordSpec[View]] = RecordSpec(
    required=(View.kind, View.addition_set),
)

DESIRED_VERSION: Final = 2
LOCATIONS_VERSION: Final = 2
DIRECTORY_KIND: Final = "directory"
GIT_KIND: Final = "git"
AVAILABLE_STATE: Final = "available"
ARCHIVED_STATE: Final = "archived"
SHARED_VIEW_KIND: Final = "shared"
ADDITIONS_VIEW_KIND: Final = "additions"
EFFECTIVE_VIEW_KIND: Final = "effective"

DESIRED_ROOT: Final[Address[Desired]] = Address()
LOCATIONS_ROOT: Final[Address[Locations]] = Address()
DESIRED_CONTEXT: Final[Address[Desired]] = Address(context="desired")
LOCATIONS_CONTEXT: Final[Address[Locations]] = Address(context="locations")
VIEW_CONTEXT: Final[Address[View]] = Address(context="view")

SOURCES: Final = DESIRED_ROOT[Desired.sources]
LIBRARY: Final = DESIRED_ROOT[Desired.library]
LOADOUT: Final = DESIRED_ROOT[Desired.loadout]
ADDITIONS: Final = LOADOUT[Loadout.additions]
DIRECTORY_ROOTS: Final = LOCATIONS_ROOT[Locations.directory_roots]
HARNESS_BINDINGS: Final = LOCATIONS_ROOT[Locations.harness_bindings]
