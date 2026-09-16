"""Strict parsing and canonical serialization of desired configuration version 1."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from .errors import ErrorCode, LoadoutError
from .model import (
    DesiredState,
    DirectorySource,
    GitSource,
    Harness,
    LibraryEntry,
    LibraryState,
    Loadout,
    SourceKind,
)
from .records import (
    JSONValue,
    canonical_json_bytes,
    desired_id,
    normalize_absolute_posix_path,
    normalize_https_repository,
    normalize_relative_posix_path,
    require_array,
    require_clean_name,
    require_git_revision,
    require_integer,
    require_nonnegative_integer,
    require_object,
    require_sha256,
    require_string,
    strict_json_loads,
)

_SCHEMA_VERSION = 1
_SOURCE_KINDS = frozenset({"kind", "root", "repository", "skill_roots", "minimum_soak_seconds"})
_LIBRARY_REQUIRED = frozenset({"provider", "path", "tree_sha256", "state"})
_LIBRARY_OPTIONAL = frozenset({"revision", "archive_reason", "former_names"})


def _invalid(path: str, expected: str, actual: object | None = None) -> None:
    details: dict[str, object] = {"path": path, "expected": expected}
    if actual is not None:
        details["actual"] = actual
    raise LoadoutError(ErrorCode.invalid_value, details)


def _require_map(value: JSONValue, *, path: str) -> dict[str, JSONValue]:
    """Require a JSON object whose dynamic keys are validated by its caller."""
    if not isinstance(value, dict):
        require_object(value, path=path)
    return require_object(value, optional=frozenset(value), path=path)


def _parse_source(value: JSONValue, *, path: str) -> DirectorySource | GitSource:
    source = require_object(
        value,
        required=frozenset({"kind"}),
        optional=_SOURCE_KINDS - {"kind"},
        path=path,
    )
    kind = require_string(source.get("kind"), path=f"{path}.kind")
    if kind == SourceKind.directory:
        source = require_object(
            source,
            required=frozenset({"kind", "root"}),
            path=path,
        )
        return DirectorySource(
            root=normalize_absolute_posix_path(source["root"], path=f"{path}.root")
        )
    if kind == SourceKind.git:
        source = require_object(
            source,
            required=frozenset({"kind", "repository", "skill_roots", "minimum_soak_seconds"}),
            path=path,
        )
        roots = tuple(
            normalize_relative_posix_path(root, path=f"{path}.skill_roots[{index}]")
            for index, root in enumerate(
                require_array(source["skill_roots"], path=f"{path}.skill_roots")
            )
        )
        if not roots:
            _invalid(f"{path}.skill_roots", "a nonempty sorted path set")
        if tuple(sorted(roots)) != roots or len(set(roots)) != len(roots):
            _invalid(f"{path}.skill_roots", "a sorted unique path set")
        for index, root in enumerate(roots):
            if any(root.startswith(f"{other}/") for other in roots[:index]):
                _invalid(f"{path}.skill_roots[{index}]", "a non-overlapping path set", root)
        return GitSource(
            repository=normalize_https_repository(source["repository"], path=f"{path}.repository"),
            skill_roots=roots,
            minimum_soak_seconds=require_nonnegative_integer(
                source["minimum_soak_seconds"], path=f"{path}.minimum_soak_seconds"
            ),
        )
    _invalid(f"{path}.kind", "one of: directory, git", kind)


def _parse_name_array(value: JSONValue, *, path: str, allow_empty: bool) -> tuple[str, ...]:
    names = tuple(
        require_clean_name(item, path=f"{path}[{index}]")
        for index, item in enumerate(require_array(value, path=path))
    )
    if not allow_empty and not names:
        _invalid(path, "a nonempty sorted name set")
    if tuple(sorted(names)) != names or len(set(names)) != len(names):
        _invalid(path, "a sorted unique name set")
    return names


def _parse_library_entry(
    value: JSONValue,
    *,
    path: str,
    sources: Mapping[str, DirectorySource | GitSource],
) -> LibraryEntry:
    entry = require_object(
        value,
        required=_LIBRARY_REQUIRED,
        optional=_LIBRARY_OPTIONAL,
        path=path,
    )
    provider = require_clean_name(entry["provider"], path=f"{path}.provider")
    source = sources.get(provider)
    if source is None:
        _invalid(f"{path}.provider", "a configured source provider", provider)
    skill_path = normalize_relative_posix_path(entry["path"], path=f"{path}.path")
    revision: str | None = None
    if isinstance(source, GitSource):
        if "revision" not in entry:
            _invalid(f"{path}.revision", "a Git revision")
        revision = require_git_revision(entry["revision"], path=f"{path}.revision")
        if not any(
            skill_path == root or skill_path.startswith(f"{root}/") for root in source.skill_roots
        ):
            _invalid(f"{path}.path", "a path beneath one configured Git skill root", skill_path)
    elif "revision" in entry:
        _invalid(f"{path}.revision", "absent for a directory source")

    state_value = require_string(entry["state"], path=f"{path}.state")
    try:
        state = LibraryState(state_value)
    except ValueError:
        _invalid(f"{path}.state", "one of: available, archived", state_value)

    archive_reason: str | None = None
    if state is LibraryState.archived:
        if "archive_reason" not in entry:
            _invalid(f"{path}.archive_reason", "a nonempty archive reason")
        archive_reason = require_string(entry["archive_reason"], path=f"{path}.archive_reason")
        if not archive_reason.strip():
            _invalid(f"{path}.archive_reason", "a nonempty archive reason")
    elif "archive_reason" in entry:
        _invalid(f"{path}.archive_reason", "absent for an available Skill")

    former_names = ()
    if "former_names" in entry:
        former_names = _parse_name_array(
            entry["former_names"], path=f"{path}.former_names", allow_empty=False
        )
    return LibraryEntry(
        provider=provider,
        path=skill_path,
        tree_sha256=require_sha256(entry["tree_sha256"], path=f"{path}.tree_sha256"),
        state=state,
        revision=revision,
        archive_reason=archive_reason,
        former_names=former_names,
    )


def _parse_loadout(value: JSONValue, *, library: Mapping[str, LibraryEntry]) -> Loadout:
    loadout = require_object(value, required=frozenset({"shared", "additions"}), path="$.loadout")
    shared = _parse_name_array(loadout["shared"], path="$.loadout.shared", allow_empty=True)
    additions_value = require_object(
        loadout["additions"],
        required=frozenset({Harness.omp, Harness.claude}),
        path="$.loadout.additions",
    )
    additions = {
        Harness.omp: _parse_name_array(
            additions_value[Harness.omp], path="$.loadout.additions.omp", allow_empty=True
        ),
        Harness.claude: _parse_name_array(
            additions_value[Harness.claude], path="$.loadout.additions.claude", allow_empty=True
        ),
    }
    shared_names = set(shared)
    for harness, names in additions.items():
        overlap = shared_names.intersection(names)
        if overlap:
            _invalid(
                f"$.loadout.additions.{harness}",
                "names disjoint from shared",
                min(overlap),
            )
    for name in (*shared, *additions[Harness.omp], *additions[Harness.claude]):
        entry = library.get(name)
        if entry is None:
            _invalid("$.loadout", "only selected Library names", name)
        if entry.state is not LibraryState.available:
            _invalid("$.loadout", "only available Library names", name)
    return Loadout(shared=shared, additions=MappingProxyType(additions))


def parse_desired_value(value: JSONValue) -> DesiredState:
    """Parse one strict desired configuration JSON value into immutable domain values."""
    document = require_object(
        value,
        required=frozenset({"schema_version", "sources", "library", "loadout"}),
        path="$",
    )
    schema_version = require_integer(document["schema_version"], path="$.schema_version")
    if schema_version != _SCHEMA_VERSION:
        raise LoadoutError(
            ErrorCode.unsupported_version,
            {"path": "$.schema_version", "supported": _SCHEMA_VERSION, "actual": schema_version},
        )

    source_values = _require_map(document["sources"], path="$.sources")
    sources: dict[str, DirectorySource | GitSource] = {}
    for provider, source_value in source_values.items():
        clean_provider = require_clean_name(provider, path="$.sources key")
        sources[clean_provider] = _parse_source(source_value, path=f"$.sources.{clean_provider}")

    library_values = _require_map(document["library"], path="$.library")
    library: dict[str, LibraryEntry] = {}
    former_names: set[str] = set()
    for name, entry_value in library_values.items():
        skill_name = require_clean_name(name, path="$.library key")
        entry = _parse_library_entry(
            entry_value,
            path=f"$.library.{skill_name}",
            sources=sources,
        )
        if skill_name != entry.path.rsplit("/", maxsplit=1)[-1]:
            _invalid(
                f"$.library.{skill_name}.path",
                "a path whose basename matches the Library key",
                entry.path,
            )
        library[skill_name] = entry
        for former_name in entry.former_names:
            if former_name in former_names:
                _invalid(
                    f"$.library.{skill_name}.former_names",
                    "globally unique former names",
                    former_name,
                )
            former_names.add(former_name)
    current_names = set(library)
    conflict = former_names.intersection(current_names)
    if conflict:
        _invalid("$.library", "former names distinct from current Skill names", min(conflict))

    return DesiredState(
        schema_version=schema_version,
        sources=MappingProxyType(sources),
        library=MappingProxyType(library),
        loadout=_parse_loadout(document["loadout"], library=library),
    )


def parse_desired_bytes(data: bytes) -> DesiredState:
    """Decode and parse a desired configuration document from strict JSON bytes."""
    return parse_desired_value(strict_json_loads(data))


def desired_semantic_value(state: DesiredState) -> dict[str, object]:
    """Return the normalized JSON value represented by a desired state."""
    sources: dict[str, object] = {}
    for provider, source in sorted(state.sources.items()):
        if isinstance(source, DirectorySource):
            sources[provider] = {"kind": SourceKind.directory.value, "root": source.root}
        else:
            sources[provider] = {
                "kind": SourceKind.git.value,
                "repository": source.repository,
                "skill_roots": list(source.skill_roots),
                "minimum_soak_seconds": source.minimum_soak_seconds,
            }
    library: dict[str, object] = {}
    for name, entry in sorted(state.library.items()):
        value: dict[str, object] = {
            "provider": entry.provider,
            "path": entry.path,
            "tree_sha256": entry.tree_sha256,
            "state": entry.state.value,
        }
        if entry.revision is not None:
            value["revision"] = entry.revision
        if entry.archive_reason is not None:
            value["archive_reason"] = entry.archive_reason
        if entry.former_names:
            value["former_names"] = list(entry.former_names)
        library[name] = value
    return {
        "schema_version": state.schema_version,
        "sources": sources,
        "library": library,
        "loadout": {
            "shared": list(state.loadout.shared),
            "additions": {
                Harness.omp.value: list(state.loadout.additions[Harness.omp]),
                Harness.claude.value: list(state.loadout.additions[Harness.claude]),
            },
        },
    }


def canonical_desired_bytes(state: DesiredState) -> bytes:
    """Encode normalized desired semantics in canonical JSON with one trailing newline."""
    return canonical_json_bytes(desired_semantic_value(state))


def desired_state_id(state: DesiredState) -> str:
    """Return the domain-separated identity of normalized desired semantics."""
    return desired_id(desired_semantic_value(state))
