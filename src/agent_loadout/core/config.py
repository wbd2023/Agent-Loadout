"""
Parse and encode portable desired policy and machine-local bindings.
"""

import ipaddress
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from itertools import chain
from types import MappingProxyType
from typing import Protocol, assert_never, cast
from urllib.parse import urlsplit

from . import model, schema
from .errors import ErrorCode, LoadoutError
from .fields import Address, Record, SequenceNode, ValueNode
from .model import (
    Additions,
    Archived,
    Available,
    DesiredPolicy,
    DirectoryPolicy,
    DirectorySelection,
    Effective,
    GitPolicy,
    GitSelection,
    HarnessBinding,
    LibraryState,
    MachineBindings,
    ProviderPolicy,
    Shared,
    ViewSelection,
)
from .records import (
    check_absolute_path as _check_absolute_path,
)
from .records import (
    check_fields as _check_fields,
)
from .records import (
    check_hex as _check_hex,
)
from .records import (
    check_name as _check_name,
)
from .records import (
    check_object as _check_object,
)
from .records import (
    check_record as _check_record,
)
from .records import (
    check_relative_path as _check_relative_path,
)
from .records import (
    check_string,
    decode_json,
    encode_canonical_json,
    record_id,
)
from .schema import Binding, Desired, LibraryEntry, Loadout, Locations, Source, View

_DESIRED_ID_DOMAIN = b"agent-loadout-desired-v2"
_LOCATIONS_ID_DOMAIN = b"agent-loadout-locations-v2"

_HOST_LABEL_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789-"
_MAX_DNS_LABEL_LENGTH = 63

_TREE_SHA256_HEX_DIGITS = 64
_GIT_REVISION_HEX_DIGITS = 40

_SECONDS_PER_DAY = 86_400

_INTEGER_VERSION_REQUIRED = "expected integer version"
_UNSUPPORTED_VERSION = "unsupported version"

_MISSING_DIRECTORY_ROOT = "missing Directory Provider root"
_NON_DIRECTORY_ROOT = "root is not for a Directory Provider"

_VIEW_KIND_STRING_REQUIRED = "expected View kind string"
_UNKNOWN_VIEW_KIND = "unknown View kind"
_UNKNOWN_ADDITION_SET = "unknown addition set"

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
_GIT_ONLY_NOTE = "update notes apply only to Git Skills"
_SELF_RENAME = "a successor must have a different name"
_MISSING_GIT_REVISION = "missing Git revision"
_OUTSIDE_SKILL_ROOTS = "Skill is outside Git skill_roots"
_AVAILABLE_ARCHIVE_REASON_FORBIDDEN = "available Skill has no archive reason"
_UNKNOWN_LIBRARY_STATE = "unknown Library state"
_ARCHIVE_REASON_REQUIRED = "archived Skill requires a reason"

_SHARED_ADDITION_SET_OVERLAP = "shared and addition set overlap"
_SKILL_ABSENT_FROM_LIBRARY = "Skill {name} is absent from Library"
_SKILL_ARCHIVED = "Skill {name} is archived"
_SORTED_LOADOUT_REQUIRED = "Loadout names must be sorted"

_NAME_ARRAY_REQUIRED = "expected name array"
_UNIQUE_NAMES_REQUIRED = "names must be unique"
_MISSING_REQUIRED_FIELD = "missing required field"


@dataclass(frozen=True, slots=True)
class _LibraryFields:
    """
    Validated common fields awaiting a Source-specific selection.
    """

    path: str
    tree_sha256: str
    state: LibraryState
    former_names: tuple[str, ...]

    def entry[Selection: model.SkillSelection](
        self, selection: Selection
    ) -> model.LibraryEntry[Selection]:
        return model.LibraryEntry(selection, self.tree_sha256, self.state, self.former_names)


class _ProviderDraft(Protocol):
    """
    Own typed entries during parsing and finish only after global validation.
    """

    __slots__ = ()

    def add_entry(
        self,
        name: str,
        fields: _LibraryFields,
        record: Record[LibraryEntry],
        address: Address[LibraryEntry],
    ) -> LoadoutError | None: ...

    def finish(self) -> ProviderPolicy: ...


def parse_desired(data: bytes | str) -> DesiredPolicy | LoadoutError:
    """
    Parse strict desired.json bytes or text; never return a partial policy.
    """
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = _check_fields(decoded, schema.DESIRED_CONTEXT, spec=schema.DESIRED_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = record[Desired.schema_version]
    if type(version) is not int:
        return _record_error(schema.DESIRED_ROOT[Desired.schema_version], _INTEGER_VERSION_REQUIRED)
    if version != schema.DESIRED_VERSION:
        return _unsupported_error(schema.DESIRED_ROOT[Desired.schema_version], _UNSUPPORTED_VERSION)

    drafts = _parse_sources(record[Desired.sources])
    if isinstance(drafts, LoadoutError):
        return drafts

    states = _populate_library(record[Desired.library], drafts)
    if isinstance(states, LoadoutError):
        return states

    loadout = parse_loadout(record[Desired.loadout], states)
    if isinstance(loadout, LoadoutError):
        return loadout

    providers = {provider: draft.finish() for provider, draft in drafts.items()}

    return DesiredPolicy(MappingProxyType(providers), loadout)


def desired_document(policy: DesiredPolicy) -> dict[str, object]:
    """
    Project parser-validated policy into a human-ordered desired.json mapping.
    """
    sources: dict[str, object] = {}
    library: dict[str, object] = {}

    for provider, source in sorted(policy.providers.items()):
        _add_provider_records(provider, source, sources, library)

    record = Record[Desired]()
    record[Desired.schema_version] = schema.DESIRED_VERSION
    record[Desired.sources] = sources
    record[Desired.loadout] = encode_loadout(policy.loadout)
    record[Desired.library] = dict(sorted(library.items()))
    return record.value


def encode_desired(policy: DesiredPolicy) -> bytes:
    """
    Encode parser-validated policy in canonical desired.json form.
    """
    return encode_canonical_json(desired_document(policy))


def encode_desired_pretty(policy: DesiredPolicy) -> bytes:
    """
    Encode parser-validated policy as indented, human-ordered desired.json bytes.
    """
    formatted = json.dumps(
        desired_document(policy),
        indent=2,
        sort_keys=False,
        ensure_ascii=False,
        allow_nan=False,
    )
    return (formatted + "\n").encode("utf-8")


def encode_loadout(loadout: model.Loadout) -> dict[str, object]:
    """
    Project a validated Loadout into its canonical wire record.
    """
    record = Record[Loadout]()
    record[Loadout.shared] = list(loadout.shared)
    record[Loadout.additions] = {
        group: list(names) for group, names in sorted(loadout.additions.items())
    }
    return record.value


def desired_id(policy: DesiredPolicy) -> str:
    """
    Identify canonical portable policy independently of machine locations.
    """
    return record_id(_DESIRED_ID_DOMAIN, encode_desired(policy))


def check_former_names(
    current: Mapping[str, object], former: Mapping[str, str]
) -> LoadoutError | None:
    """
    A Library name cannot be both a current selection and another Skill's former name.
    """
    for old_name, owner in former.items():
        if old_name in current:
            return _policy_error(
                schema.LIBRARY[owner][LibraryEntry.former_names], _FORMER_NAME_IS_CURRENT
            )

    return None


def parse_locations(
    data: bytes | str | None, desired: DesiredPolicy
) -> MachineBindings | LoadoutError:
    """
    Parse locations.json and bind roots and Harness links to desired policy.
    """
    raw_roots: dict[str, object] | LoadoutError = {}
    raw_bindings: dict[str, object] | LoadoutError = {}

    if data is not None:
        decoded = decode_json(data)
        if isinstance(decoded, LoadoutError):
            return decoded

        record = _check_fields(decoded, schema.LOCATIONS_CONTEXT, spec=schema.LOCATIONS_SPEC)
        if isinstance(record, LoadoutError):
            return record

        version = record[Locations.schema_version]
        if type(version) is not int:
            return _record_error(
                schema.LOCATIONS_ROOT[Locations.schema_version], _INTEGER_VERSION_REQUIRED
            )
        if version != schema.LOCATIONS_VERSION:
            return _unsupported_error(
                schema.LOCATIONS_ROOT[Locations.schema_version], _UNSUPPORTED_VERSION
            )

        raw_roots = _check_object(record[Locations.directory_roots], schema.DIRECTORY_ROOTS)
        if isinstance(raw_roots, LoadoutError):
            return raw_roots

        raw_bindings = _check_object(record[Locations.harness_bindings], schema.HARNESS_BINDINGS)
        if isinstance(raw_bindings, LoadoutError):
            return raw_bindings

    roots: dict[str, str] = {}
    for provider, raw_root in raw_roots.items():
        address = schema.DIRECTORY_ROOTS[provider]
        name = _check_name(provider, address)
        if isinstance(name, LoadoutError):
            return name

        root = _check_absolute_path(raw_root, address)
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
        return _policy_error(schema.DIRECTORY_ROOTS[provider], _MISSING_DIRECTORY_ROOT)

    extra = roots.keys() - required
    if extra:
        provider = min(extra)
        return _policy_error(schema.DIRECTORY_ROOTS[provider], _NON_DIRECTORY_ROOT)

    bindings: dict[str, HarnessBinding] = {}
    for binding_name, raw_binding in raw_bindings.items():
        address = schema.HARNESS_BINDINGS[binding_name]
        name = _check_name(binding_name, address)
        if isinstance(name, LoadoutError):
            return name

        binding = _parse_harness_binding(raw_binding, address, desired.loadout)
        if isinstance(binding, LoadoutError):
            return binding

        bindings[name] = binding

    return MachineBindings(MappingProxyType(roots), MappingProxyType(bindings))


def encode_locations(locations: MachineBindings) -> bytes:
    """
    Encode parser-validated machine-local bindings without a trailing newline.
    """
    bindings = {
        name: _binding_record(binding).value for name, binding in locations.harness_bindings.items()
    }

    record = Record[Locations]()
    record[Locations.schema_version] = schema.LOCATIONS_VERSION
    record[Locations.directory_roots] = dict(locations.directory_roots)
    record[Locations.harness_bindings] = bindings
    return encode_canonical_json(record.value)


def locations_id(locations: MachineBindings) -> str:
    """
    Identify canonical machine-local bindings.
    """
    return record_id(_LOCATIONS_ID_DOMAIN, encode_locations(locations))


def parse_view(
    value: object,
    loadout: model.Loadout | None,
    *,
    address: Address[View] = schema.VIEW_CONTEXT,
) -> ViewSelection | LoadoutError:
    """
    Validate a View selector, checking addition_set membership when loadout is given.
    """
    fields = _check_object(value, address)
    if isinstance(fields, LoadoutError):
        return fields

    candidate = Record[View](fields)
    if not candidate.has(View.kind):
        return _record_error(address[View.kind], _MISSING_REQUIRED_FIELD)

    kind = candidate[View.kind]
    if not isinstance(kind, str):
        return _record_error(address[View.kind], _VIEW_KIND_STRING_REQUIRED)

    if kind == schema.SHARED_VIEW_KIND:
        record = _check_record(candidate, address, spec=schema.SHARED_VIEW_SPEC)
        if isinstance(record, LoadoutError):
            return record

        return Shared()

    if kind not in (schema.ADDITIONS_VIEW_KIND, schema.EFFECTIVE_VIEW_KIND):
        return _unsupported_error(address[View.kind], _UNKNOWN_VIEW_KIND)

    record = _check_record(candidate, address, spec=schema.ADDITION_SET_VIEW_SPEC)
    if isinstance(record, LoadoutError):
        return record

    group = (
        _check_addition_set(record[View.addition_set], address[View.addition_set], loadout)
        if loadout is not None
        else _check_name(record[View.addition_set], address[View.addition_set])
    )
    if isinstance(group, LoadoutError):
        return group

    if kind == schema.ADDITIONS_VIEW_KIND:
        return Additions(group)

    return Effective(group)


def encode_view(selection: ViewSelection) -> dict[str, object]:
    """
    Project a validated View selector into its canonical wire record.
    """
    record = Record[View]()
    match selection:
        case Shared():
            record[View.kind] = schema.SHARED_VIEW_KIND
        case Additions(addition_set=group):
            record[View.kind] = schema.ADDITIONS_VIEW_KIND
            record[View.addition_set] = group
        case Effective(addition_set=group):
            record[View.kind] = schema.EFFECTIVE_VIEW_KIND
            record[View.addition_set] = group
        case _:
            assert_never(selection)

    return record.value


def _parse_harness_binding(
    value: object, address: Address[Binding], loadout: model.Loadout
) -> HarnessBinding | LoadoutError:
    record = _check_fields(value, address, spec=schema.BINDING_SPEC)
    if isinstance(record, LoadoutError):
        return record

    path = _check_absolute_path(record[Binding.path], address[Binding.path])
    if isinstance(path, LoadoutError):
        return path

    view = parse_view(record[Binding.view], loadout, address=address[Binding.view])
    if isinstance(view, LoadoutError):
        return view

    return HarnessBinding(path, view)


def _binding_record(binding: HarnessBinding) -> Record[Binding]:
    record = Record[Binding]()
    record[Binding.path] = binding.path
    record[Binding.view] = encode_view(binding.view)
    return record


def _check_addition_set(
    value: object, address: Address[ValueNode], loadout: model.Loadout
) -> str | LoadoutError:
    name = _check_name(value, address)
    if isinstance(name, LoadoutError):
        return name

    if name not in loadout.additions:
        return _policy_error(address, _UNKNOWN_ADDITION_SET)

    return name


def _parse_sources(value: object) -> dict[str, _ProviderDraft] | LoadoutError:
    """
    Validate Provider identities and construct private Source-specific drafts.
    """
    records = _check_object(value, schema.SOURCES)
    if isinstance(records, LoadoutError):
        return records

    drafts: dict[str, _ProviderDraft] = {}
    for provider, value in records.items():
        address = schema.SOURCES[provider]
        name = _check_name(provider, address)
        if isinstance(name, LoadoutError):
            return name

        draft = _parse_source(value, address)
        if isinstance(draft, LoadoutError):
            return draft

        drafts[name] = draft

    return drafts


def _parse_source(value: object, address: Address[Source]) -> _ProviderDraft | LoadoutError:
    """
    Choose a Source draft after validating its kind and metadata.
    """
    candidate_value = _check_object(value, address)
    if isinstance(candidate_value, LoadoutError):
        return candidate_value

    candidate = Record[Source](candidate_value)
    if not candidate.has(Source.kind):
        return _record_error(address[Source.kind], _MISSING_SOURCE_KIND)

    kind = candidate[Source.kind]
    if not isinstance(kind, str):
        return _record_error(address[Source.kind], _SOURCE_KIND_STRING_REQUIRED)

    if kind == schema.DIRECTORY_KIND:
        source = _check_fields(candidate.value, address, spec=schema.DIRECTORY_SOURCE_SPEC)
        if isinstance(source, LoadoutError):
            return source

        return _DirectoryDraft(entries={})

    if kind != schema.GIT_KIND:
        return _unsupported_error(address[Source.kind], _UNKNOWN_SOURCE_KIND)

    source = _check_fields(candidate.value, address, spec=schema.GIT_SOURCE_SPEC)
    if isinstance(source, LoadoutError):
        return source

    repository = _parse_git_repository(source[Source.repository], address[Source.repository])
    if isinstance(repository, LoadoutError):
        return repository

    roots = _parse_skill_roots(source[Source.skill_roots], address[Source.skill_roots])
    if isinstance(roots, LoadoutError):
        return roots

    seconds = source[Source.minimum_soak_seconds]
    if type(seconds) is not int or seconds < 0:
        return _record_error(address[Source.minimum_soak_seconds], _NONNEGATIVE_SOAK_REQUIRED)

    try:
        soak = timedelta(seconds=seconds)
    except OverflowError:
        return _record_error(address[Source.minimum_soak_seconds], _SOAK_OUT_OF_RANGE)

    return _GitDraft(repository, roots, soak, entries={})


@dataclass(slots=True)
class _DirectoryDraft:
    entries: dict[str, model.LibraryEntry[DirectorySelection]]

    def add_entry(
        self,
        name: str,
        fields: _LibraryFields,
        record: Record[LibraryEntry],
        address: Address[LibraryEntry],
    ) -> LoadoutError | None:
        if record.has(LibraryEntry.revision):
            return _record_error(address[LibraryEntry.revision], _DIRECTORY_REVISION_FORBIDDEN)

        for note in (LibraryEntry.retain_reason, LibraryEntry.renamed_to):
            if record.has(note):
                return _record_error(address[note], _GIT_ONLY_NOTE)

        self.entries[name] = fields.entry(DirectorySelection(fields.path))
        return None

    def finish(self) -> DirectoryPolicy:
        return DirectoryPolicy(entries=MappingProxyType(self.entries))


@dataclass(slots=True)
class _GitDraft:
    repository: str
    skill_roots: tuple[str, ...]
    minimum_soak: timedelta
    entries: dict[str, model.LibraryEntry[GitSelection]]

    def add_entry(
        self,
        name: str,
        fields: _LibraryFields,
        record: Record[LibraryEntry],
        address: Address[LibraryEntry],
    ) -> LoadoutError | None:
        if not record.has(LibraryEntry.revision):
            return _record_error(address[LibraryEntry.revision], _MISSING_GIT_REVISION)

        revision = _check_hex(
            record[LibraryEntry.revision],
            address[LibraryEntry.revision],
            width=_GIT_REVISION_HEX_DIGITS,
        )
        if isinstance(revision, LoadoutError):
            return revision

        if not any(
            root == "." or fields.path == root or fields.path.startswith(root + "/")
            for root in self.skill_roots
        ):
            return _policy_error(address[LibraryEntry.path], _OUTSIDE_SKILL_ROOTS)

        reason = None
        if record.has(LibraryEntry.retain_reason):
            reason = check_string(
                record[LibraryEntry.retain_reason],
                address[LibraryEntry.retain_reason],
                nonempty=True,
            )
            if isinstance(reason, LoadoutError):
                return reason

        successor = None
        if record.has(LibraryEntry.renamed_to):
            successor = _check_name(
                record[LibraryEntry.renamed_to], address[LibraryEntry.renamed_to]
            )
            if isinstance(successor, LoadoutError):
                return successor
            if successor == name:
                return _policy_error(address[LibraryEntry.renamed_to], _SELF_RENAME)

        self.entries[name] = fields.entry(
            GitSelection(revision, fields.path, retain_reason=reason, renamed_to=successor)
        )
        return None

    def finish(self) -> GitPolicy:
        return GitPolicy(
            repository=self.repository,
            skill_roots=self.skill_roots,
            minimum_soak=self.minimum_soak,
            entries=MappingProxyType(self.entries),
        )


def _parse_git_repository(value: object, address: Address[ValueNode]) -> str | LoadoutError:
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not value.isprintable()
        or " " in value
        or "?" in value
        or "#" in value
    ):
        return _record_error(address, _GIT_REPOSITORY_URL_REQUIRED)

    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
    except ValueError:
        return _record_error(address, _INVALID_GIT_REPOSITORY_URL)

    if (
        url.scheme != "https"
        or not host
        or url.username is not None
        or url.password is not None
        or port == 0
    ):
        return _record_error(address, _CREDENTIAL_FREE_HTTPS_REQUIRED)

    if url.netloc.startswith("["):
        try:
            literal = ipaddress.IPv6Address(host)
        except ValueError:
            return _record_error(address, _INVALID_REPOSITORY_HOST)

        if literal.scope_id is not None:
            return _record_error(address, _INVALID_REPOSITORY_HOST)

        host = f"[{literal.compressed}]"

    elif any(
        not label
        or len(label) > _MAX_DNS_LABEL_LENGTH
        or label[0] == "-"
        or label[-1] == "-"
        or any(char not in _HOST_LABEL_CHARS for char in label)
        for label in host.split(".")
    ):
        return _record_error(address, _INVALID_REPOSITORY_HOST)

    url_path = url.path.rstrip("/")
    if not url_path.startswith("/") or "%" in url_path:
        return _record_error(address, _INVALID_REPOSITORY_PATH)
    relative = _check_relative_path(url_path[1:], address)
    if isinstance(relative, LoadoutError) or relative == ".":
        return _record_error(address, _INVALID_REPOSITORY_PATH)

    authority = host if port in (None, 443) else f"{host}:{port}"
    return f"https://{authority}/{relative}"


def _parse_skill_roots(
    value: object, address: Address[SequenceNode[ValueNode]]
) -> tuple[str, ...] | LoadoutError:
    if not isinstance(value, list) or not value:
        return _record_error(address, _SKILL_ROOTS_REQUIRED)

    roots: list[str] = []
    for index, raw in enumerate(cast(list[object], value)):
        root = _check_relative_path(raw, address[index])
        if isinstance(root, LoadoutError):
            return root

        roots.append(root)

    if ("." in roots and len(roots) != 1) or len(set(roots)) != len(roots):
        return _policy_error(address, _UNIQUE_NONOVERLAPPING_ROOTS_REQUIRED)

    if any(child.startswith(parent + "/") for parent in roots for child in roots):
        return _policy_error(address, _OVERLAPPING_SKILL_ROOTS)

    return tuple(roots)


def _populate_library(
    value: object, drafts: Mapping[str, _ProviderDraft]
) -> dict[str, LibraryState] | LoadoutError:
    """
    Populate Provider drafts and return Library states after global name checks.
    """
    records = _check_object(value, schema.LIBRARY)
    if isinstance(records, LoadoutError):
        return records

    states: dict[str, LibraryState] = {}
    former: dict[str, str] = {}

    for name, value in records.items():
        address = schema.LIBRARY[name]
        checked_name = _check_name(name, address)
        if isinstance(checked_name, LoadoutError):
            return checked_name

        fields = _add_library_entry(value, address, checked_name, drafts)
        if isinstance(fields, LoadoutError):
            return fields

        for old_name in fields.former_names:
            if old_name in former:
                return _policy_error(
                    address[LibraryEntry.former_names], _FORMER_NAME_OWNER_CONFLICT
                )

            former[old_name] = name

        states[name] = fields.state

    conflict = check_former_names(states, former)
    return conflict if conflict is not None else states


def _add_library_entry(
    value: object,
    address: Address[LibraryEntry],
    name: str,
    drafts: Mapping[str, _ProviderDraft],
) -> _LibraryFields | LoadoutError:
    """
    Validate shared fields, then let the owning draft validate and insert its selection.
    """
    record = _check_fields(value, address, spec=schema.LIBRARY_ENTRY_SPEC)
    if isinstance(record, LoadoutError):
        return record

    provider = _check_name(record[LibraryEntry.provider], address[LibraryEntry.provider])
    if isinstance(provider, LoadoutError):
        return provider

    draft = drafts.get(provider)
    if draft is None:
        return _policy_error(address[LibraryEntry.provider], _UNKNOWN_PROVIDER)

    fields = _parse_library_fields(record, address)
    if isinstance(fields, LoadoutError):
        return fields

    error = draft.add_entry(name, fields, record, address)
    if isinstance(error, LoadoutError):
        return error

    return fields


def _parse_library_fields(
    record: Record[LibraryEntry], address: Address[LibraryEntry]
) -> _LibraryFields | LoadoutError:
    """
    Validate common entry fields before Source-specific selection checks.
    """
    path = _check_relative_path(record[LibraryEntry.path], address[LibraryEntry.path])
    if isinstance(path, LoadoutError):
        return path

    tree_sha256 = _check_hex(
        record[LibraryEntry.tree_sha256],
        address[LibraryEntry.tree_sha256],
        width=_TREE_SHA256_HEX_DIGITS,
    )
    if isinstance(tree_sha256, LoadoutError):
        return tree_sha256

    state = _parse_library_state(record, address)
    if isinstance(state, LoadoutError):
        return state

    former_names = _parse_names(
        record.get(LibraryEntry.former_names, []), address[LibraryEntry.former_names]
    )
    if isinstance(former_names, LoadoutError):
        return former_names

    return _LibraryFields(path, tree_sha256, state, former_names)


def _parse_library_state(
    record: Record[LibraryEntry], address: Address[LibraryEntry]
) -> LibraryState | LoadoutError:
    value = record[LibraryEntry.state]
    if value == schema.AVAILABLE_STATE:
        if record.has(LibraryEntry.archive_reason):
            return _record_error(
                address[LibraryEntry.archive_reason], _AVAILABLE_ARCHIVE_REASON_FORBIDDEN
            )

        return Available()

    if value != schema.ARCHIVED_STATE:
        return _record_error(address[LibraryEntry.state], _UNKNOWN_LIBRARY_STATE)

    reason = record.get(LibraryEntry.archive_reason)
    if not isinstance(reason, str) or not reason.strip():
        return _record_error(address[LibraryEntry.archive_reason], _ARCHIVE_REASON_REQUIRED)

    return Archived(reason)


def parse_loadout(
    value: object,
    states: Mapping[str, LibraryState],
    *,
    address: Address[Loadout] = schema.LOADOUT,
) -> model.Loadout | LoadoutError:
    """
    Validate the portable Loadout against the complete Library states.
    """
    record = _check_fields(value, address, spec=schema.LOADOUT_SPEC)
    if isinstance(record, LoadoutError):
        return record

    additions_addr = address[Loadout.additions]
    records = _check_object(record[Loadout.additions], additions_addr)
    if isinstance(records, LoadoutError):
        return records

    shared = _parse_loadout_names(record[Loadout.shared], address[Loadout.shared])
    if isinstance(shared, LoadoutError):
        return shared

    additions: dict[str, tuple[str, ...]] = {}
    for group, raw_names in records.items():
        group_addr = additions_addr[group]
        name = _check_name(group, group_addr)
        if isinstance(name, LoadoutError):
            return name

        names = _parse_loadout_names(raw_names, group_addr)
        if isinstance(names, LoadoutError):
            return names

        additions[name] = names

    shared_names = set(shared)
    for group, names in additions.items():
        if not shared_names.isdisjoint(names):
            return _policy_error(additions_addr[group], _SHARED_ADDITION_SET_OVERLAP)

    for name in chain(shared, chain.from_iterable(additions.values())):
        state = states.get(name)
        if state is None:
            return _policy_error(address, _SKILL_ABSENT_FROM_LIBRARY.format(name=name))

        match state:
            case Available():
                continue
            case Archived():
                return _policy_error(address, _SKILL_ARCHIVED.format(name=name))
            case _:
                assert_never(state)

    return model.Loadout(shared, MappingProxyType(additions))


def _parse_loadout_names(
    value: object, address: Address[SequenceNode[ValueNode]]
) -> tuple[str, ...] | LoadoutError:
    names = _parse_names(value, address)
    if isinstance(names, LoadoutError):
        return names

    if names != tuple(sorted(names)):
        return _policy_error(address, _SORTED_LOADOUT_REQUIRED)

    return names


def _parse_names(
    value: object, address: Address[SequenceNode[ValueNode]]
) -> tuple[str, ...] | LoadoutError:
    if not isinstance(value, list):
        return _record_error(address, _NAME_ARRAY_REQUIRED)

    names: list[str] = []
    for index, raw in enumerate(cast(list[object], value)):
        name = _check_name(raw, address[index])
        if isinstance(name, LoadoutError):
            return name

        names.append(name)

    if len(set(names)) != len(names):
        return _policy_error(address, _UNIQUE_NAMES_REQUIRED)

    return tuple(names)


def _add_provider_records(
    provider: str,
    source: ProviderPolicy,
    sources: dict[str, object],
    library: dict[str, object],
) -> None:
    """
    Project one Provider policy and its matching selections into the flat wire maps.
    """
    source_record = Record[Source]()
    match source:
        case DirectoryPolicy():
            source_record[Source.kind] = schema.DIRECTORY_KIND

        case GitPolicy(minimum_soak=soak):
            seconds = soak.days * _SECONDS_PER_DAY + soak.seconds
            if seconds < 0 or soak.microseconds:
                raise ValueError(_WHOLE_SECOND_SOAK_REQUIRED)

            source_record[Source.kind] = schema.GIT_KIND
            source_record[Source.repository] = source.repository
            source_record[Source.skill_roots] = list(source.skill_roots)
            source_record[Source.minimum_soak_seconds] = seconds

        case _:
            assert_never(source)

    for name, entry in source.entries.items():
        library[name] = _library_entry_record(provider, entry).value
    sources[provider] = source_record.value


def _library_entry_record(
    provider: str,
    entry: model.LibraryEntry[DirectorySelection] | model.LibraryEntry[GitSelection],
) -> Record[LibraryEntry]:
    """
    Project one Library entry into its human-ordered wire record.
    """
    record = Record[LibraryEntry]()
    record[LibraryEntry.provider] = provider
    record[LibraryEntry.path] = entry.selection.path
    selection = entry.selection
    if isinstance(selection, GitSelection):
        record[LibraryEntry.revision] = selection.revision
        if selection.retain_reason is not None:
            record[LibraryEntry.retain_reason] = selection.retain_reason
        if selection.renamed_to is not None:
            record[LibraryEntry.renamed_to] = selection.renamed_to

    state = entry.state
    match state:
        case Available():
            record[LibraryEntry.state] = schema.AVAILABLE_STATE
        case Archived(reason=reason):
            record[LibraryEntry.state] = schema.ARCHIVED_STATE
            record[LibraryEntry.archive_reason] = reason
        case _:
            assert_never(state)

    if entry.former_names:
        record[LibraryEntry.former_names] = list(entry.former_names)

    record[LibraryEntry.tree_sha256] = entry.tree_sha256
    return record


def _record_error[Node](address: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.INVALID_RECORD, address, message)


def _policy_error[Node](address: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.INVALID_POLICY, address, message)


def _unsupported_error[Node](address: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.UNSUPPORTED_RECORD, address, message)
