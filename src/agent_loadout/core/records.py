"""
Strict JSON decoding, canonical encoding, domain-separated IDs, and shared record checks.
"""

import hashlib
import json
import math
from datetime import UTC, datetime
from typing import Final, assert_never, cast

from .errors import ErrorCode, LoadoutError
from .fields import (
    JSON_ROOT,
    Address,
    Field,
    RawJsonNode,
    Record,
    RecordNode,
    RecordSpec,
    ValueNode,
)
from .integrity import TREE_HASH_VERSION
from .model import (
    DirectoryProvenance,
    GitProvenance,
    SkillSubject,
    SourceProvenance,
    TreeIdentity,
    is_clean_name,
)
from .path_syntax import parse_absolute, parse_relative

_HEX = "0123456789abcdef"

_INVALID_UTF8 = "Invalid UTF-8: {cause}"
_INVALID_JSON = "Invalid JSON: {cause}"
_JSON_TOO_DEEP = "JSON nesting exceeds the supported depth"

_UNPAIRED_STRING_SURROGATE = "Unpaired Unicode surrogate in string"
_NONFINITE_JSON_NUMBER = "Non-finite JSON number"
_UNPAIRED_KEY_SURROGATE = "Unpaired Unicode surrogate in key"
_DUPLICATE_JSON_KEY = "Duplicate JSON key"

_OBJECT_REQUIRED = "expected object"
_STRING_OBJECT_KEYS_REQUIRED = "expected string object keys"
_MISSING_REQUIRED_FIELD = "missing required field"
_UNKNOWN_FIELD = "unknown field"
_STRING_REQUIRED = "expected string"
_NONEMPTY_STRING_REQUIRED = "expected nonempty string"
_NONNEG_INT_REQUIRED = "expected nonnegative integer"
_INTEGER_VERSION_REQUIRED = "expected integer version"
_UNSUPPORTED_VERSION = "unsupported version"
_CLEAN_NAME_REQUIRED = "expected clean ASCII name"
_LOWERCASE_HEX_REQUIRED = "expected {width}-character lowercase hex"
_ABSOLUTE_PATH_REQUIRED = "expected normalised absolute POSIX path"
_RELATIVE_PATH_REQUIRED = "expected normalised relative POSIX path"
_UTC_TIMESTAMP_REQUIRED = "expected canonical UTC timestamp"
_AWARE_UTC_REQUIRED = "UTC timestamp requires a timezone-aware datetime"
_UNSUPPORTED_TREE_VERSION = "unsupported tree hash version"
_UNKNOWN_PROVENANCE_KIND = "unknown provenance kind"
_TREE_SHA256_WIDTH = 64
_GIT_REVISION_WIDTH = 40


class TreeRecord(RecordNode):
    """
    Wire vocabulary for a versioned Skill tree identity.
    """

    version: Final[Field[TreeRecord, ValueNode]] = Field("version")
    sha256: Final[Field[TreeRecord, ValueNode]] = Field("sha256")


class ProvenanceRecord(RecordNode):
    """
    Wire vocabulary for resolved Directory or Git Skill provenance.
    """

    kind: Final[Field[ProvenanceRecord, ValueNode]] = Field("kind")
    root: Final[Field[ProvenanceRecord, ValueNode]] = Field("root")
    repository: Final[Field[ProvenanceRecord, ValueNode]] = Field("repository")
    revision: Final[Field[ProvenanceRecord, ValueNode]] = Field("revision")
    path: Final[Field[ProvenanceRecord, ValueNode]] = Field("path")


class SubjectRecord(RecordNode):
    """
    Wire vocabulary for a SkillSubject.
    """

    name: Final[Field[SubjectRecord, ValueNode]] = Field("name")
    provider: Final[Field[SubjectRecord, ValueNode]] = Field("provider")
    provenance: Final[Field[SubjectRecord, ProvenanceRecord]] = Field("provenance")
    tree: Final[Field[SubjectRecord, TreeRecord]] = Field("tree")


_TREE_SPEC: Final[RecordSpec[TreeRecord]] = RecordSpec(
    required=(TreeRecord.version, TreeRecord.sha256),
)
_DIRECTORY_PROVENANCE_SPEC: Final[RecordSpec[ProvenanceRecord]] = RecordSpec(
    required=(ProvenanceRecord.kind, ProvenanceRecord.root, ProvenanceRecord.path),
)
_GIT_PROVENANCE_SPEC: Final[RecordSpec[ProvenanceRecord]] = RecordSpec(
    required=(
        ProvenanceRecord.kind,
        ProvenanceRecord.repository,
        ProvenanceRecord.revision,
        ProvenanceRecord.path,
    ),
)
_SUBJECT_SPEC: Final[RecordSpec[SubjectRecord]] = RecordSpec(
    required=(
        SubjectRecord.name,
        SubjectRecord.provider,
        SubjectRecord.provenance,
        SubjectRecord.tree,
    ),
)


class _ObjectPairs(list[tuple[str, object]]):
    """
    Keep object pairs until duplicate keys can be located in the tree.
    """


def decode_json(data: bytes | str) -> object | LoadoutError:
    """
    Decode strict UTF-8 JSON, returning an error value for malformed records.
    """
    try:
        if isinstance(data, bytes):
            data = data.decode("utf-8")

        parsed = cast(
            object, json.loads(data, object_pairs_hook=_ObjectPairs, parse_constant=float)
        )
    except UnicodeDecodeError as exc:
        return _record_error(JSON_ROOT, _INVALID_UTF8.format(cause=exc))
    except (ValueError, RecursionError) as exc:
        return _record_error(JSON_ROOT, _INVALID_JSON.format(cause=exc))

    try:
        return _materialise(parsed, JSON_ROOT)
    except RecursionError:
        return _record_error(JSON_ROOT, _JSON_TOO_DEEP)


def encode_canonical_json(value: object) -> bytes:
    """
    Encode a validated JSON value without whitespace or a trailing newline.
    """
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def record_id(domain: bytes, payload: bytes) -> str:
    """
    Hash canonical bytes under a versioned, NUL-delimited domain.
    """
    hasher = hashlib.sha256(domain)
    hasher.update(b"\0")
    hasher.update(payload)

    return hasher.hexdigest()


def format_utc(instant: datetime) -> str:
    """
    Format an aware datetime in canonical UTC ISO-8601 Z spelling.
    """
    if instant.tzinfo is None:
        raise ValueError(_AWARE_UTC_REQUIRED)

    return instant.astimezone(UTC).isoformat().removesuffix("+00:00") + "Z"


def parse_utc(value: str) -> datetime:
    """
    Parse a validated canonical UTC ISO-8601 Z timestamp into an aware UTC datetime.
    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or format_utc(parsed) != value:
        raise ValueError(_UTC_TIMESTAMP_REQUIRED)

    return parsed.astimezone(UTC)


def check_utc(value: object, address: Address[ValueNode]) -> str | LoadoutError:
    """
    Require a canonical UTC timestamp string matching format_utc().
    """
    if not isinstance(value, str):
        return _record_error(address, _UTC_TIMESTAMP_REQUIRED)

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return _record_error(address, _UTC_TIMESTAMP_REQUIRED)

    if parsed.tzinfo is None or format_utc(parsed) != value:
        return _record_error(address, _UTC_TIMESTAMP_REQUIRED)

    return value


def check_fields[Owner: RecordNode](
    value: object,
    address: Address[Owner],
    *,
    spec: RecordSpec[Owner],
) -> Record[Owner] | LoadoutError:
    """
    Validate that value is an object satisfying spec's required and allowed fields.
    """
    fields = check_object(value, address)
    if isinstance(fields, LoadoutError):
        return fields

    return check_record(Record[Owner](fields), address, spec=spec)


def check_record[Owner: RecordNode](
    record: Record[Owner],
    address: Address[Owner],
    *,
    spec: RecordSpec[Owner],
) -> Record[Owner] | LoadoutError:
    """
    Validate required and allowed keys on an already-constructed Record.
    """
    for field in spec.required:
        if not record.has(field):
            return _record_error(address[field], _MISSING_REQUIRED_FIELD)

    extra = record.value.keys() - spec.allowed
    if extra:
        key = min(extra)
        return _record_error(address.unknown_field(key), _UNKNOWN_FIELD)

    return record


def check_object[Node](value: object, address: Address[Node]) -> dict[str, object] | LoadoutError:
    """
    Require a dictionary with string keys.
    """
    if not isinstance(value, dict):
        return _record_error(address, _OBJECT_REQUIRED)

    if any(not isinstance(key, str) for key in cast(dict[object, object], value)):
        return _record_error(address, _STRING_OBJECT_KEYS_REQUIRED)

    return cast(dict[str, object], value)


def check_string(
    value: object, address: Address[ValueNode], *, nonempty: bool = False
) -> str | LoadoutError:
    """
    Require a string, optionally refusing blank text.
    """
    if not isinstance(value, str):
        return _record_error(address, _STRING_REQUIRED)
    if nonempty and not value.strip():
        return _record_error(address, _NONEMPTY_STRING_REQUIRED)

    return value


def check_nonneg_int(value: object, address: Address[ValueNode]) -> int | LoadoutError:
    """
    Require a nonnegative integer (rejecting booleans).
    """
    if type(value) is not int or value < 0:
        return _record_error(address, _NONNEG_INT_REQUIRED)

    return value


def check_schema_version(
    value: object, address: Address[ValueNode], *, expected: int
) -> int | LoadoutError:
    """
    Require an integer schema/format version matching expected.
    """
    if type(value) is not int:
        return _record_error(address, _INTEGER_VERSION_REQUIRED)
    if value != expected:
        return LoadoutError.at(ErrorCode.UNSUPPORTED_RECORD, address, _UNSUPPORTED_VERSION)

    return value


def check_name[Node](value: object, address: Address[Node]) -> str | LoadoutError:
    """
    Require a clean ASCII kebab-case identifier.
    """
    if not isinstance(value, str) or not is_clean_name(value):
        return _record_error(address, _CLEAN_NAME_REQUIRED)

    return value


def check_hex(value: object, address: Address[ValueNode], *, width: int) -> str | LoadoutError:
    """
    Require a fixed-width lowercase hexadecimal digest or identifier.
    """
    if not isinstance(value, str) or len(value) != width or any(char not in _HEX for char in value):
        return _record_error(address, _LOWERCASE_HEX_REQUIRED.format(width=width))

    return value


def check_absolute_path(value: object, address: Address[ValueNode]) -> str | LoadoutError:
    """
    Require a lexically normalised absolute POSIX path.
    """
    if not isinstance(value, str) or parse_absolute(value) is None:
        return _record_error(address, _ABSOLUTE_PATH_REQUIRED)

    return value


def check_relative_path(value: object, address: Address[ValueNode]) -> str | LoadoutError:
    """
    Require a lexically normalised relative POSIX path.
    """
    if not isinstance(value, str) or parse_relative(value) is None:
        return _record_error(address, _RELATIVE_PATH_REQUIRED)

    return value


def parse_tree_identity(value: object, address: Address[TreeRecord]) -> TreeIdentity | LoadoutError:
    """
    Decode and validate a versioned TreeIdentity record.
    """
    record = check_fields(value, address, spec=_TREE_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_nonneg_int(record[TreeRecord.version], address[TreeRecord.version])
    if isinstance(version, LoadoutError):
        return version
    if version != TREE_HASH_VERSION:
        return LoadoutError.at(
            ErrorCode.UNSUPPORTED_RECORD, address[TreeRecord.version], _UNSUPPORTED_TREE_VERSION
        )

    sha256 = check_hex(
        record[TreeRecord.sha256], address[TreeRecord.sha256], width=_TREE_SHA256_WIDTH
    )
    if isinstance(sha256, LoadoutError):
        return sha256

    return TreeIdentity(version=version, sha256=sha256)


def encode_tree_identity(tree: TreeIdentity) -> dict[str, object]:
    """
    Encode a validated TreeIdentity into its canonical wire dict.
    """
    record = Record[TreeRecord]()
    record[TreeRecord.version] = tree.version
    record[TreeRecord.sha256] = tree.sha256
    return record.value


def parse_provenance(
    value: object, address: Address[ProvenanceRecord]
) -> SourceProvenance | LoadoutError:
    """
    Decode and validate a resolved Directory or Git provenance record.
    """
    fields = check_object(value, address)
    if isinstance(fields, LoadoutError):
        return fields

    candidate = Record[ProvenanceRecord](fields)
    if not candidate.has(ProvenanceRecord.kind):
        return _record_error(address[ProvenanceRecord.kind], _MISSING_REQUIRED_FIELD)

    kind = check_string(candidate[ProvenanceRecord.kind], address[ProvenanceRecord.kind])
    if isinstance(kind, LoadoutError):
        return kind

    if kind == "directory":
        record = check_record(candidate, address, spec=_DIRECTORY_PROVENANCE_SPEC)
        if isinstance(record, LoadoutError):
            return record

        root = check_absolute_path(record[ProvenanceRecord.root], address[ProvenanceRecord.root])
        if isinstance(root, LoadoutError):
            return root

        path = check_relative_path(record[ProvenanceRecord.path], address[ProvenanceRecord.path])
        if isinstance(path, LoadoutError):
            return path

        return DirectoryProvenance(root=root, path=path)

    if kind != "git":
        return LoadoutError.at(
            ErrorCode.UNSUPPORTED_RECORD, address[ProvenanceRecord.kind], _UNKNOWN_PROVENANCE_KIND
        )

    record = check_record(candidate, address, spec=_GIT_PROVENANCE_SPEC)
    if isinstance(record, LoadoutError):
        return record

    repository = check_string(
        record[ProvenanceRecord.repository], address[ProvenanceRecord.repository], nonempty=True
    )
    if isinstance(repository, LoadoutError):
        return repository

    revision = check_hex(
        record[ProvenanceRecord.revision],
        address[ProvenanceRecord.revision],
        width=_GIT_REVISION_WIDTH,
    )
    if isinstance(revision, LoadoutError):
        return revision

    path = check_relative_path(record[ProvenanceRecord.path], address[ProvenanceRecord.path])
    if isinstance(path, LoadoutError):
        return path

    return GitProvenance(repository=repository, revision=revision, path=path)


def encode_provenance(provenance: SourceProvenance) -> dict[str, object]:
    """
    Encode resolved SourceProvenance into its canonical wire dict.
    """
    record = Record[ProvenanceRecord]()
    match provenance:
        case DirectoryProvenance(root=root, path=path):
            record[ProvenanceRecord.kind] = "directory"
            record[ProvenanceRecord.root] = root
            record[ProvenanceRecord.path] = path
        case GitProvenance(repository=repository, revision=revision, path=path):
            record[ProvenanceRecord.kind] = "git"
            record[ProvenanceRecord.repository] = repository
            record[ProvenanceRecord.revision] = revision
            record[ProvenanceRecord.path] = path
        case _:
            assert_never(provenance)

    return record.value


def parse_subject(value: object, address: Address[SubjectRecord]) -> SkillSubject | LoadoutError:
    """
    Decode and validate a SkillSubject record.
    """
    record = check_fields(value, address, spec=_SUBJECT_SPEC)
    if isinstance(record, LoadoutError):
        return record

    name = check_name(record[SubjectRecord.name], address[SubjectRecord.name])
    if isinstance(name, LoadoutError):
        return name

    provider = check_name(record[SubjectRecord.provider], address[SubjectRecord.provider])
    if isinstance(provider, LoadoutError):
        return provider

    provenance = parse_provenance(
        record[SubjectRecord.provenance], address[SubjectRecord.provenance]
    )
    if isinstance(provenance, LoadoutError):
        return provenance

    tree = parse_tree_identity(record[SubjectRecord.tree], address[SubjectRecord.tree])
    if isinstance(tree, LoadoutError):
        return tree

    return SkillSubject(name=name, provider=provider, provenance=provenance, tree=tree)


def encode_subject(subject: SkillSubject) -> dict[str, object]:
    """
    Encode a SkillSubject into its canonical wire dict.
    """
    record = Record[SubjectRecord]()
    record[SubjectRecord.name] = subject.name
    record[SubjectRecord.provider] = subject.provider
    record[SubjectRecord.provenance] = encode_provenance(subject.provenance)
    record[SubjectRecord.tree] = encode_tree_identity(subject.tree)
    return record.value


def _materialise(value: object, path: Address[RawJsonNode]) -> object | LoadoutError:
    """
    Check decoded values and replace pair-preserving objects with dicts.
    """
    if isinstance(value, _ObjectPairs):
        return _materialise_object(value, path)

    if isinstance(value, list):
        return _materialise_array(cast(list[object], value), path)

    if isinstance(value, str) and _has_surrogate(value):
        return _record_error(path, _UNPAIRED_STRING_SURROGATE)

    if isinstance(value, float) and not math.isfinite(value):
        return _record_error(path, _NONFINITE_JSON_NUMBER)

    return value


def _materialise_object(
    pairs: _ObjectPairs, path: Address[RawJsonNode]
) -> dict[str, object] | LoadoutError:
    result: dict[str, object] = {}

    for key, child in pairs:
        child_path = path.raw_member(key)
        if _has_surrogate(key):
            return _record_error(child_path, _UNPAIRED_KEY_SURROGATE)

        if key in result:
            return _record_error(child_path, _DUPLICATE_JSON_KEY)

        converted = _materialise(child, child_path)
        if isinstance(converted, LoadoutError):
            return converted

        result[key] = converted

    return result


def _materialise_array(
    items: list[object], path: Address[RawJsonNode]
) -> list[object] | LoadoutError:
    for index, child in enumerate(items):
        converted = _materialise(child, path.raw_index(index))
        if isinstance(converted, LoadoutError):
            return converted

        items[index] = converted

    return items


def _has_surrogate(text: str) -> bool:
    return any("\ud800" <= character <= "\udfff" for character in text)


def _record_error[Node](path: Address[Node], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.INVALID_RECORD, path, message)
