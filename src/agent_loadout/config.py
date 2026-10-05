"""Parse portable desired policy and machine-local Directory locations."""

import ipaddress
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from itertools import chain
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import cast
from urllib.parse import urlsplit

from .errors import ErrorCode, LoadoutError
from .model import (
    Archived,
    Available,
    DesiredPolicy,
    DirectoryLocations,
    DirectoryPolicy,
    DirectorySelection,
    GitPolicy,
    GitSelection,
    LibraryEntry,
    LibraryState,
    Loadout,
    ProviderPolicy,
)
from .records import decode_json, encode_canonical_json, field_path, record_id

_NAME_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789-"
_HEX = "0123456789abcdef"
_HOST_LABEL_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789-"
_MAX_DNS_LABEL_LENGTH = 63
_TREE_SHA256_HEX_DIGITS = 64
_GIT_REVISION_HEX_DIGITS = 40
_SECONDS_PER_DAY = 86_400
_DESIRED_SCHEMA_VERSION = 1
_LOCATIONS_SCHEMA_VERSION = 1
_DESIRED_ID_DOMAIN = b"agent-loadout-desired-v1"
_LOCATIONS_ID_DOMAIN = b"agent-loadout-locations-v1"

_INTEGER_VERSION_REQUIRED = "expected integer version"
_UNSUPPORTED_VERSION = "unsupported version"

_MISSING_DIRECTORY_ROOT = "missing Directory Provider root"
_NON_DIRECTORY_ROOT = "root is not for a Directory Provider"

_MISSING_SOURCE_KIND = "missing Source kind"
_SOURCE_KIND_STRING_REQUIRED = "expected Source kind string"
_UNKNOWN_SOURCE_KIND = "unknown Source kind"
_WHOLE_SECOND_SOAK_REQUIRED = "Git minimum soak must be a nonnegative whole-second duration"
_NONNEGATIVE_SOAK_REQUIRED = "expected nonnegative integer"
_SOAK_OUT_OF_RANGE = "duration out of range"

_GIT_REPOSITORY_URL_REQUIRED = "expected HTTPS Git repository URL"
_INVALID_GIT_REPOSITORY_URL = "invalid HTTPS Git repository URL"
_CREDENTIAL_FREE_HTTPS_REQUIRED = "expected credential-free HTTPS URL"
_INVALID_REPOSITORY_HOST = "invalid repository host"
_INVALID_REPOSITORY_PATH = "invalid repository path"
_SKILL_ROOTS_REQUIRED = "expected nonempty skill_roots array"
_UNIQUE_NONOVERLAPPING_ROOTS_REQUIRED = "skill_roots must be unique and nonoverlapping"
_OVERLAPPING_SKILL_ROOTS = "skill_roots must not overlap"

_FORMER_NAME_OWNER_CONFLICT = "former name belongs to another Skill"
_FORMER_NAME_IS_CURRENT = "former name is a current Skill"
_UNKNOWN_PROVIDER = "unknown Provider"
_DIRECTORY_REVISION_FORBIDDEN = "Directory Skill has no revision"
_MISSING_GIT_REVISION = "missing Git revision"
_OUTSIDE_SKILL_ROOTS = "Skill is outside Git skill_roots"
_AVAILABLE_ARCHIVE_REASON_FORBIDDEN = "available Skill has no archive reason"
_UNKNOWN_LIBRARY_STATE = "unknown Library state"
_ARCHIVE_REASON_REQUIRED = "archived Skill requires a reason"

_SHARED_OMP_OVERLAP = "shared and OMP additions overlap"
_SHARED_CLAUDE_OVERLAP = "shared and Claude additions overlap"
_SKILL_ABSENT_FROM_LIBRARY = "Skill {name} is absent from Library"
_SKILL_ARCHIVED = "Skill {name} is archived"
_SORTED_LOADOUT_REQUIRED = "Loadout names must be sorted"

_NAME_ARRAY_REQUIRED = "expected name array"
_UNIQUE_NAMES_REQUIRED = "names must be unique"
_OBJECT_REQUIRED = "expected object"
_MISSING_REQUIRED_FIELD = "missing required field"
_UNKNOWN_FIELD = "unknown field"
_CLEAN_NAME_REQUIRED = "expected clean ASCII name"
_LOWERCASE_HEX_REQUIRED = "expected {width}-character lowercase hex"
_ABSOLUTE_PATH_REQUIRED = "expected normalised absolute POSIX path"
_RELATIVE_PATH_REQUIRED = "expected normalised relative POSIX path"

type _Entry = LibraryEntry[DirectorySelection] | LibraryEntry[GitSelection]


def parse_desired(data: bytes | str) -> DesiredPolicy | LoadoutError:
    """Parse strict desired.json bytes or text; never return a partial policy."""
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = _check_fields(
        decoded, "desired", required=("schema_version", "sources", "library", "loadout")
    )
    if isinstance(record, LoadoutError):
        return record

    version = record["schema_version"]
    if type(version) is not int:
        return _record_error("schema_version", _INTEGER_VERSION_REQUIRED)
    if version != _DESIRED_SCHEMA_VERSION:
        return _unsupported_error("schema_version", _UNSUPPORTED_VERSION)

    sources = _parse_sources(record["sources"])
    if isinstance(sources, LoadoutError):
        return sources

    library = _parse_library(record["library"], sources)
    if isinstance(library, LoadoutError):
        return library
    entries, states = library

    loadout = _parse_loadout(record["loadout"], states)
    if isinstance(loadout, LoadoutError):
        return loadout

    providers: dict[str, ProviderPolicy] = {}
    for provider, source in sources.items():
        selected = MappingProxyType(entries[provider])
        providers[provider] = replace(source, entries=selected)

    return DesiredPolicy(MappingProxyType(providers), loadout)


def encode_desired(policy: DesiredPolicy) -> bytes:
    """Encode parser-validated policy in canonical desired.json form."""
    sources: dict[str, object] = {}
    library: dict[str, object] = {}
    for provider, source in policy.providers.items():
        if isinstance(source, DirectoryPolicy):
            sources[provider] = {"kind": "directory"}
        else:
            soak = source.minimum_soak
            seconds = soak.days * _SECONDS_PER_DAY + soak.seconds
            if seconds < 0 or soak.microseconds:
                raise ValueError(_WHOLE_SECOND_SOAK_REQUIRED)

            sources[provider] = {
                "kind": "git",
                "repository": source.repository,
                "skill_roots": source.skill_roots,
                "minimum_soak_seconds": seconds,
            }

        for name, entry in source.entries.items():
            library[name] = _library_entry_record(provider, entry)

    return encode_canonical_json(
        {
            "schema_version": _DESIRED_SCHEMA_VERSION,
            "sources": sources,
            "library": library,
            "loadout": {
                "shared": policy.loadout.shared,
                "additions": {
                    "omp": policy.loadout.omp_additions,
                    "claude": policy.loadout.claude_additions,
                },
            },
        }
    )


def desired_id(policy: DesiredPolicy) -> str:
    """Identify canonical portable policy independently of machine locations."""
    return record_id(_DESIRED_ID_DOMAIN, encode_desired(policy))


def parse_locations(
    data: bytes | str | None, desired: DesiredPolicy
) -> DirectoryLocations | LoadoutError:
    """Parse locations.json and bind its roots to the desired Directory Providers."""
    if data is None:
        bindings: dict[str, object] | LoadoutError = {}
    else:
        decoded = decode_json(data)
        if isinstance(decoded, LoadoutError):
            return decoded

        record = _check_fields(decoded, "locations", required=("schema_version", "directory_roots"))
        if isinstance(record, LoadoutError):
            return record

        version = record["schema_version"]
        if type(version) is not int:
            return _record_error("schema_version", _INTEGER_VERSION_REQUIRED)
        if version != _LOCATIONS_SCHEMA_VERSION:
            return _unsupported_error("schema_version", _UNSUPPORTED_VERSION)

        bindings = _check_object(record["directory_roots"], "directory_roots")
        if isinstance(bindings, LoadoutError):
            return bindings

    roots: dict[str, str] = {}
    for provider, raw_root in bindings.items():
        binding_path = field_path("directory_roots", provider)
        name = _check_name(provider, binding_path)
        if isinstance(name, LoadoutError):
            return name
        root = _check_absolute_path(raw_root, binding_path)
        if isinstance(root, LoadoutError):
            return root
        roots[name] = root

    required = {
        provider
        for provider, source in desired.providers.items()
        if isinstance(source, DirectoryPolicy)
    }
    missing = required - roots.keys()
    if missing:
        provider = min(missing)
        return _policy_error(f"directory_roots.{provider}", _MISSING_DIRECTORY_ROOT)
    extra = roots.keys() - required
    if extra:
        provider = min(extra)
        return _policy_error(f"directory_roots.{provider}", _NON_DIRECTORY_ROOT)

    return DirectoryLocations(MappingProxyType(roots))


def encode_locations(locations: DirectoryLocations) -> bytes:
    """Encode parser-validated machine-local roots without a trailing newline."""
    return encode_canonical_json(
        {
            "schema_version": _LOCATIONS_SCHEMA_VERSION,
            "directory_roots": dict(locations.directory_roots),
        }
    )


def locations_id(locations: DirectoryLocations) -> str:
    """Identify canonical machine-local Directory bindings."""
    return record_id(_LOCATIONS_ID_DOMAIN, encode_locations(locations))


def _parse_sources(value: object) -> dict[str, ProviderPolicy] | LoadoutError:
    """Validate Source metadata; entries are attached after document validation."""
    records = _check_object(value, "sources")
    if isinstance(records, LoadoutError):
        return records

    sources: dict[str, ProviderPolicy] = {}
    for provider, value in records.items():
        path = field_path("sources", provider)
        name = _check_name(provider, path)
        if isinstance(name, LoadoutError):
            return name

        candidate = _check_object(value, path)
        if isinstance(candidate, LoadoutError):
            return candidate

        if "kind" not in candidate:
            return _record_error(f"{path}.kind", _MISSING_SOURCE_KIND)
        kind = candidate["kind"]
        if not isinstance(kind, str):
            return _record_error(f"{path}.kind", _SOURCE_KIND_STRING_REQUIRED)

        if kind == "directory":
            source = _check_fields(candidate, path, required=("kind",))
            if isinstance(source, LoadoutError):
                return source
            sources[name] = DirectoryPolicy(MappingProxyType({}))
            continue

        if kind != "git":
            return _unsupported_error(f"{path}.kind", _UNKNOWN_SOURCE_KIND)

        source = _check_fields(
            candidate,
            path,
            required=("kind", "repository", "skill_roots", "minimum_soak_seconds"),
        )
        if isinstance(source, LoadoutError):
            return source

        repository = _parse_git_repository(source["repository"], f"{path}.repository")
        if isinstance(repository, LoadoutError):
            return repository

        roots = _parse_skill_roots(source["skill_roots"], f"{path}.skill_roots")
        if isinstance(roots, LoadoutError):
            return roots

        seconds = source["minimum_soak_seconds"]
        if type(seconds) is not int or seconds < 0:
            return _record_error(f"{path}.minimum_soak_seconds", _NONNEGATIVE_SOAK_REQUIRED)
        try:
            soak = timedelta(seconds=seconds)
        except OverflowError:
            return _record_error(f"{path}.minimum_soak_seconds", _SOAK_OUT_OF_RANGE)

        sources[name] = GitPolicy(repository, roots, soak, MappingProxyType({}))

    return sources


def _parse_git_repository(value: object, path: str) -> str | LoadoutError:
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not value.isprintable()
        or " " in value
        or "?" in value
        or "#" in value
    ):
        return _record_error(path, _GIT_REPOSITORY_URL_REQUIRED)
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
    except ValueError:
        return _record_error(path, _INVALID_GIT_REPOSITORY_URL)
    if (
        url.scheme != "https"
        or not host
        or url.username is not None
        or url.password is not None
        or port == 0
    ):
        return _record_error(path, _CREDENTIAL_FREE_HTTPS_REQUIRED)

    if ":" in host:
        try:
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        except ValueError:
            return _record_error(path, _INVALID_REPOSITORY_HOST)
    elif any(
        not label
        or len(label) > _MAX_DNS_LABEL_LENGTH
        or label[0] == "-"
        or label[-1] == "-"
        or any(char not in _HOST_LABEL_CHARS for char in label)
        for label in host.split(".")
    ):
        return _record_error(path, _INVALID_REPOSITORY_HOST)

    url_path = url.path.rstrip("/")
    if not url_path.startswith("/") or "%" in url_path:
        return _record_error(path, _INVALID_REPOSITORY_PATH)
    relative = _check_relative_path(url_path[1:], path)
    if isinstance(relative, LoadoutError) or relative == ".":
        return _record_error(path, _INVALID_REPOSITORY_PATH)

    authority = host if port in (None, 443) else f"{host}:{port}"
    return f"https://{authority}/{relative}"


def _parse_skill_roots(value: object, path: str) -> tuple[str, ...] | LoadoutError:
    if not isinstance(value, list) or not value:
        return _record_error(path, _SKILL_ROOTS_REQUIRED)
    roots: list[str] = []
    for index, raw in enumerate(cast(list[object], value)):
        root = _check_relative_path(raw, f"{path}.{index}")
        if isinstance(root, LoadoutError):
            return root
        roots.append(root)
    if ("." in roots and len(roots) != 1) or len(set(roots)) != len(roots):
        return _policy_error(path, _UNIQUE_NONOVERLAPPING_ROOTS_REQUIRED)
    if any(child.startswith(parent + "/") for parent in roots for child in roots):
        return _policy_error(path, _OVERLAPPING_SKILL_ROOTS)
    return tuple(roots)


def _parse_library(
    value: object, sources: Mapping[str, ProviderPolicy]
) -> tuple[dict[str, dict[str, _Entry]], dict[str, LibraryState]] | LoadoutError:
    records = _check_object(value, "library")
    if isinstance(records, LoadoutError):
        return records

    entries: dict[str, dict[str, _Entry]] = {provider: {} for provider in sources}
    states: dict[str, LibraryState] = {}
    former: dict[str, str] = {}

    for name, value in records.items():
        path = field_path("library", name)
        checked_name = _check_name(name, path)
        if isinstance(checked_name, LoadoutError):
            return checked_name

        parsed = _parse_library_entry(value, path, sources)
        if isinstance(parsed, LoadoutError):
            return parsed
        provider, entry = parsed

        for old_name in entry.former_names:
            if old_name in former:
                return _policy_error(f"{path}.former_names", _FORMER_NAME_OWNER_CONFLICT)
            former[old_name] = path

        entries[provider][name] = entry
        states[name] = entry.state

    for old_name, owner in former.items():
        if old_name in states:
            return _policy_error(f"{owner}.former_names", _FORMER_NAME_IS_CURRENT)

    return entries, states


def _parse_library_entry(
    value: object, path: str, sources: Mapping[str, ProviderPolicy]
) -> tuple[str, _Entry] | LoadoutError:
    record = _check_fields(
        value,
        path,
        required=("provider", "path", "tree_sha256", "state"),
        optional=("revision", "former_names", "archive_reason"),
    )
    if isinstance(record, LoadoutError):
        return record

    provider = _check_name(record["provider"], f"{path}.provider")
    if isinstance(provider, LoadoutError):
        return provider
    source = sources.get(provider)
    if source is None:
        return _policy_error(f"{path}.provider", _UNKNOWN_PROVIDER)

    skill_path = _check_relative_path(record["path"], f"{path}.path")
    if isinstance(skill_path, LoadoutError):
        return skill_path
    tree_sha256 = _check_hex(
        record["tree_sha256"], f"{path}.tree_sha256", width=_TREE_SHA256_HEX_DIGITS
    )
    if isinstance(tree_sha256, LoadoutError):
        return tree_sha256

    state = _parse_library_state(record, path)
    if isinstance(state, LoadoutError):
        return state
    former_names = _parse_names(record.get("former_names", []), f"{path}.former_names")
    if isinstance(former_names, LoadoutError):
        return former_names

    if isinstance(source, DirectoryPolicy):
        if "revision" in record:
            return _record_error(f"{path}.revision", _DIRECTORY_REVISION_FORBIDDEN)
        return provider, LibraryEntry(
            DirectorySelection(skill_path), tree_sha256, state, former_names
        )

    if "revision" not in record:
        return _record_error(f"{path}.revision", _MISSING_GIT_REVISION)
    revision = _check_hex(record["revision"], f"{path}.revision", width=_GIT_REVISION_HEX_DIGITS)
    if isinstance(revision, LoadoutError):
        return revision
    if not any(
        root == "." or skill_path == root or skill_path.startswith(root + "/")
        for root in source.skill_roots
    ):
        return _policy_error(f"{path}.path", _OUTSIDE_SKILL_ROOTS)

    return provider, LibraryEntry(
        GitSelection(revision, skill_path), tree_sha256, state, former_names
    )


def _parse_library_state(record: Mapping[str, object], path: str) -> LibraryState | LoadoutError:
    value = record["state"]
    if value == "available":
        if "archive_reason" in record:
            return _record_error(f"{path}.archive_reason", _AVAILABLE_ARCHIVE_REASON_FORBIDDEN)
        return Available()

    if value != "archived":
        return _record_error(f"{path}.state", _UNKNOWN_LIBRARY_STATE)

    reason = record.get("archive_reason")
    if not isinstance(reason, str) or not reason.strip():
        return _record_error(f"{path}.archive_reason", _ARCHIVE_REASON_REQUIRED)
    return Archived(reason)


def _parse_loadout(value: object, states: Mapping[str, LibraryState]) -> Loadout | LoadoutError:
    record = _check_fields(value, "loadout", required=("shared", "additions"))
    if isinstance(record, LoadoutError):
        return record
    additions = _check_fields(record["additions"], "loadout.additions", required=("omp", "claude"))
    if isinstance(additions, LoadoutError):
        return additions

    shared = _parse_loadout_names(record["shared"], "loadout.shared")
    if isinstance(shared, LoadoutError):
        return shared
    omp = _parse_loadout_names(additions["omp"], "loadout.additions.omp")
    if isinstance(omp, LoadoutError):
        return omp
    claude = _parse_loadout_names(additions["claude"], "loadout.additions.claude")
    if isinstance(claude, LoadoutError):
        return claude

    shared_names = set(shared)
    if not shared_names.isdisjoint(omp):
        return _policy_error("loadout.additions.omp", _SHARED_OMP_OVERLAP)
    if not shared_names.isdisjoint(claude):
        return _policy_error("loadout.additions.claude", _SHARED_CLAUDE_OVERLAP)

    for name in chain(shared, omp, claude):
        state = states.get(name)
        if state is None:
            return _policy_error("loadout", _SKILL_ABSENT_FROM_LIBRARY.format(name=name))
        if isinstance(state, Archived):
            return _policy_error("loadout", _SKILL_ARCHIVED.format(name=name))

    return Loadout(shared, omp, claude)


def _parse_loadout_names(value: object, path: str) -> tuple[str, ...] | LoadoutError:
    names = _parse_names(value, path)
    if isinstance(names, LoadoutError):
        return names
    if names != tuple(sorted(names)):
        return _policy_error(path, _SORTED_LOADOUT_REQUIRED)
    return names


def _parse_names(value: object, path: str) -> tuple[str, ...] | LoadoutError:
    if not isinstance(value, list):
        return _record_error(path, _NAME_ARRAY_REQUIRED)

    names: list[str] = []
    for index, raw in enumerate(cast(list[object], value)):
        name = _check_name(raw, f"{path}.{index}")
        if isinstance(name, LoadoutError):
            return name
        names.append(name)

    if len(set(names)) != len(names):
        return _policy_error(path, _UNIQUE_NAMES_REQUIRED)
    return tuple(names)


def _library_entry_record(provider: str, entry: _Entry) -> dict[str, object]:
    selection = entry.selection
    record: dict[str, object] = {
        "provider": provider,
        "path": selection.path,
        "tree_sha256": entry.tree_sha256,
        "state": "archived" if isinstance(entry.state, Archived) else "available",
    }
    if isinstance(selection, GitSelection):
        record["revision"] = selection.revision
    if isinstance(entry.state, Archived):
        record["archive_reason"] = entry.state.reason
    if entry.former_names:
        record["former_names"] = entry.former_names
    return record


def _check_object(value: object, path: str) -> dict[str, object] | LoadoutError:
    if not isinstance(value, dict):
        return _record_error(path, _OBJECT_REQUIRED)
    return cast(dict[str, object], value)


def _check_fields(
    value: object,
    path: str,
    *,
    required: tuple[str, ...],
    optional: tuple[str, ...] = (),
) -> dict[str, object] | LoadoutError:
    record = _check_object(value, path)
    if isinstance(record, LoadoutError):
        return record

    for key in required:
        if key not in record:
            return _record_error(field_path(path, key), _MISSING_REQUIRED_FIELD)
    extra = record.keys() - set(required) - set(optional)
    if extra:
        key = min(extra)
        return _record_error(field_path(path, key), _UNKNOWN_FIELD)
    return record


def _check_name(value: object, path: str) -> str | LoadoutError:
    if (
        not isinstance(value, str)
        or not value
        or value[0] == "-"
        or value[-1] == "-"
        or "--" in value
        or any(char not in _NAME_CHARS for char in value)
    ):
        return _record_error(path, _CLEAN_NAME_REQUIRED)
    return value


def _check_hex(value: object, path: str, *, width: int) -> str | LoadoutError:
    if not isinstance(value, str) or len(value) != width or any(char not in _HEX for char in value):
        return _record_error(path, _LOWERCASE_HEX_REQUIRED.format(width=width))
    return value


def _check_absolute_path(value: object, field_path: str) -> str | LoadoutError:
    if not isinstance(value, str) or "\x00" in value:
        return _record_error(field_path, _ABSOLUTE_PATH_REQUIRED)
    posix_path = PurePosixPath(value)
    if (
        not posix_path.is_absolute()
        or value.startswith("//")
        or ".." in posix_path.parts
        or str(posix_path) != value
    ):
        return _record_error(field_path, _ABSOLUTE_PATH_REQUIRED)
    return value


def _check_relative_path(value: object, field_path: str) -> str | LoadoutError:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        return _record_error(field_path, _RELATIVE_PATH_REQUIRED)
    posix_path = PurePosixPath(value)
    if posix_path.is_absolute() or ".." in posix_path.parts or str(posix_path) != value:
        return _record_error(field_path, _RELATIVE_PATH_REQUIRED)
    return value


def _record_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.INVALID_RECORD, path, message)


def _policy_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.INVALID_POLICY, path, message)


def _unsupported_error(path: str, message: str) -> LoadoutError:
    return LoadoutError(ErrorCode.UNSUPPORTED_RECORD, path, message)
