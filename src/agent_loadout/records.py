"""Strict JSON decoding, canonical encoding, and domain-separated identities."""

import hashlib
import json
import math
from typing import cast

from .errors import ErrorCode, LoadoutError
from .fields import JSON_ROOT, Address, RawJsonNode

_INVALID_UTF8 = "Invalid UTF-8: {cause}"
_INVALID_JSON = "Invalid JSON: {cause}"
_JSON_TOO_DEEP = "JSON nesting exceeds the supported depth"

_UNPAIRED_STRING_SURROGATE = "Unpaired Unicode surrogate in string"
_NONFINITE_JSON_NUMBER = "Non-finite JSON number"
_UNPAIRED_KEY_SURROGATE = "Unpaired Unicode surrogate in key"
_DUPLICATE_JSON_KEY = "Duplicate JSON key"


class _ObjectPairs(list[tuple[str, object]]):
    """Keep object pairs until duplicate keys can be located in the tree."""


def decode_json(data: bytes | str) -> object | LoadoutError:
    """Decode strict UTF-8 JSON, returning an error value for malformed records."""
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
    """Encode a validated JSON value without whitespace or a trailing newline."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def record_id(domain: bytes, payload: bytes) -> str:
    """Hash canonical bytes under a versioned, NUL-delimited domain."""
    hasher = hashlib.sha256(domain)
    hasher.update(b"\0")
    hasher.update(payload)

    return hasher.hexdigest()


def _materialise(value: object, path: Address[RawJsonNode]) -> object | LoadoutError:
    """Check decoded values and replace pair-preserving objects with dicts."""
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


def _record_error(path: Address[RawJsonNode], message: str) -> LoadoutError:
    return LoadoutError.at(ErrorCode.INVALID_RECORD, path, message)
