"""Strict JSON, canonical serialization, and domain identity utilities."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import cast
from urllib.parse import urlsplit, urlunsplit

from .errors import ErrorCode, LoadoutError

type JSONScalar = None | bool | int | float | str
type JSONValue = JSONScalar | list["JSONValue"] | dict[str, "JSONValue"]
type JSONObject = dict[str, JSONValue]

_NAME_PATTERN = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_GIT_REVISION_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
_TIMESTAMP_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})\Z"
)
_IDENTITY_PREFIX = b"agent-loadout\x00"

_HOST_PATTERN = re.compile(
    r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*\Z"
)


def _contains_control_character(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def _failure(code: ErrorCode, path: str, expected: str, actual: object) -> LoadoutError:
    return LoadoutError(
        code,
        {
            "path": path,
            "expected": expected,
            "actual_type": type(actual).__name__,
        },
    )


def _reject_constant(value: str) -> object:
    raise LoadoutError(ErrorCode.invalid_json, {"reason": "non-finite-number", "value": value})


def _parse_finite_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise LoadoutError(
            ErrorCode.invalid_json,
            {"reason": "non-finite-number", "value": value},
        )
    return parsed


def _reject_duplicate_keys(pairs: list[tuple[str, JSONValue]]) -> JSONObject:
    result: JSONObject = {}
    for key, value in pairs:
        if key in result:
            raise LoadoutError(ErrorCode.invalid_json, {"reason": "duplicate-key", "key": key})
        result[key] = value
    return result


def strict_json_loads(data: bytes | str) -> JSONValue:
    """Decode one JSON value, rejecting duplicate keys and non-finite numbers."""
    try:
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        if not isinstance(data, str):
            raise _failure(ErrorCode.invalid_json, "$", "UTF-8 JSON text", data)
        return cast(
            JSONValue,
            json.loads(
                data,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_constant,
                parse_float=_parse_finite_float,
            ),
        )
    except LoadoutError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LoadoutError(ErrorCode.invalid_json, {"reason": str(error)}) from error


def require_object(
    value: JSONValue,
    *,
    required: frozenset[str] = frozenset(),
    optional: frozenset[str] = frozenset(),
    path: str = "$",
) -> JSONObject:
    """Require an object with exactly its declared required and optional fields."""
    if not isinstance(value, dict):
        raise _failure(ErrorCode.invalid_schema, path, "object", value)
    allowed = required | optional
    unknown = sorted(set(value) - allowed)
    missing = sorted(required - set(value))
    if unknown or missing:
        raise LoadoutError(
            ErrorCode.invalid_schema,
            {"path": path, "unknown_fields": unknown, "missing_fields": missing},
        )
    return value


def require_array(value: JSONValue, *, path: str = "$") -> list[JSONValue]:
    """Require a JSON array without accepting similarly iterable values."""
    if not isinstance(value, list):
        raise _failure(ErrorCode.invalid_schema, path, "array", value)
    return value


def require_string(value: JSONValue, *, path: str = "$") -> str:
    """Require a JSON string."""
    if not isinstance(value, str):
        raise _failure(ErrorCode.invalid_value, path, "string", value)
    return value


def require_integer(value: JSONValue, *, path: str = "$") -> int:
    """Require a JSON integer, deliberately excluding JSON booleans."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise _failure(ErrorCode.invalid_value, path, "integer", value)
    return value


def require_nonnegative_integer(value: JSONValue, *, path: str = "$") -> int:
    """Require a nonnegative JSON integer, deliberately excluding booleans."""
    integer = require_integer(value, path=path)
    if integer < 0:
        raise LoadoutError(
            ErrorCode.invalid_value, {"path": path, "expected": "nonnegative integer"}
        )
    return integer


def require_clean_name(value: JSONValue, *, path: str = "$") -> str:
    """Require a nonempty lower-kebab-case Provider or Skill name."""
    name = require_string(value, path=path)
    if not _NAME_PATTERN.fullmatch(name):
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": "clean name"})
    return name


def require_sha256(value: JSONValue, *, path: str = "$") -> str:
    """Require a lowercase hexadecimal SHA-256 digest."""
    digest = require_string(value, path=path)
    if not _SHA256_PATTERN.fullmatch(digest):
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": "SHA-256 digest"})
    return digest


def require_git_revision(value: JSONValue, *, path: str = "$") -> str:
    """Require a full lowercase hexadecimal Git commit object ID."""
    revision = require_string(value, path=path)
    if not _GIT_REVISION_PATTERN.fullmatch(revision):
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": "full Git revision"})
    return revision


def normalize_relative_posix_path(value: object, *, path: str = "$") -> str:
    """Require one normalized, nonempty relative POSIX path."""
    candidate = require_string(cast(JSONValue, value), path=path)
    if (
        not candidate
        or _contains_control_character(candidate)
        or "\\" in candidate
        or candidate.startswith("/")
        or candidate.endswith("/")
    ):
        raise LoadoutError(
            ErrorCode.invalid_value,
            {"path": path, "expected": "normalized relative POSIX path"},
        )
    if any(part in {"", ".", ".."} for part in candidate.split("/")):
        raise LoadoutError(
            ErrorCode.invalid_value,
            {"path": path, "expected": "normalized relative POSIX path"},
        )
    return candidate


def normalize_absolute_posix_path(value: object, *, path: str = "$") -> str:
    """Require one normalized, non-root absolute POSIX path."""
    candidate = require_string(cast(JSONValue, value), path=path)
    if (
        candidate == "/"
        or not candidate.startswith("/")
        or _contains_control_character(candidate)
        or "\\" in candidate
        or candidate.endswith("/")
    ):
        raise LoadoutError(
            ErrorCode.invalid_value,
            {"path": path, "expected": "normalized non-root absolute POSIX path"},
        )
    if any(part in {"", ".", ".."} for part in candidate.split("/")[1:]):
        raise LoadoutError(
            ErrorCode.invalid_value,
            {"path": path, "expected": "normalized non-root absolute POSIX path"},
        )
    return candidate


def normalize_https_repository(value: object, *, path: str = "$") -> str:
    """Normalize a credential-free HTTPS repository URL to its canonical origin spelling."""
    candidate = require_string(cast(JSONValue, value), path=path)
    expected = "credential-free HTTPS repository URL"
    if (
        not candidate
        or _contains_control_character(candidate)
        or any(character.isspace() for character in candidate)
        or "?" in candidate
        or "#" in candidate
    ):
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": expected})
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError as error:
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": expected}) from error
    authority = parsed.netloc
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or authority.endswith(":")
        or (port is not None and not authority.endswith(":443"))
        or port not in {None, 443}
        or not parsed.path
        or "%" in parsed.path
    ):
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": expected})
    host = parsed.hostname.lower()
    if (
        not _HOST_PATTERN.fullmatch(host)
        or host.startswith((".", "-"))
        or host.endswith((".", "-"))
        or ".." in host
    ):
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": expected})
    repository_path = parsed.path.rstrip("/")
    if not repository_path:
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": expected})
    normalized_path = normalize_relative_posix_path(repository_path[1:], path=path)
    return urlunsplit(("https", host, f"/{normalized_path}", "", ""))


def parse_utc_timestamp(value: JSONValue, *, path: str = "$") -> datetime:
    """Parse an offset-bearing ISO-8601 timestamp and normalize it to UTC."""
    timestamp = require_string(value, path=path)
    if not _TIMESTAMP_PATTERN.fullmatch(timestamp):
        raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": "UTC timestamp"})
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise LoadoutError(
            ErrorCode.invalid_value, {"path": path, "expected": "UTC timestamp"}
        ) from error
    return parsed.astimezone(UTC)


def canonical_utc_timestamp(value: datetime) -> str:
    """Render an aware datetime as a minimally precise canonical UTC timestamp."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise LoadoutError(ErrorCode.invalid_value, {"expected": "aware timestamp"})
    normalized = value.astimezone(UTC)
    if normalized.microsecond == 0:
        return normalized.isoformat(timespec="seconds").replace("+00:00", "Z")
    rendered = normalized.isoformat(timespec="microseconds").replace("+00:00", "Z")
    seconds, fraction = rendered[:-1].split(".", maxsplit=1)
    return f"{seconds}.{fraction.rstrip('0')}Z"


def _canonical_value(value: object, *, path: str) -> JSONValue:
    if value is None or isinstance(value, (bool, str)):
        return cast(JSONValue, value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": "finite number"})
        return value
    if isinstance(value, Mapping):
        normalized: JSONObject = {}
        for key, child in value.items():
            if not isinstance(key, str):
                raise LoadoutError(
                    ErrorCode.invalid_value,
                    {"path": path, "expected": "object with string keys"},
                )
            normalized[key] = _canonical_value(child, path=f"{path}.{key}")
        return normalized
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, memoryview, str)):
        return [_canonical_value(child, path=f"{path}[]") for child in value]
    raise LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": "JSON value"})


def canonical_json_bytes(value: object, *, trailing_newline: bool = True) -> bytes:
    """Encode a JSON value in the one deterministic representation used by records."""
    normalized = _canonical_value(value, path="$")
    encoded = json.dumps(
        normalized,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return encoded + (b"\n" if trailing_newline else b"")


def derive_id(domain: str, body: object) -> str:
    """Return a domain-separated SHA-256 identity for canonical semantic JSON."""
    if not _NAME_PATTERN.fullmatch(domain):
        raise LoadoutError(ErrorCode.invalid_value, {"expected": "identity domain"})
    payload = canonical_json_bytes(body, trailing_newline=False)
    return hashlib.sha256(_IDENTITY_PREFIX + domain.encode("ascii") + b"\x00" + payload).hexdigest()


def desired_id(body: object) -> str:
    """Derive the identity of normalized desired semantics."""
    return derive_id("desired", body)


def approval_id(body: object) -> str:
    """Derive the identity of an immutable approval record."""
    return derive_id("approval", body)


def revocation_id(body: object) -> str:
    """Derive the identity of an immutable revocation record."""
    return derive_id("revocation", body)


def observation_id(body: object) -> str:
    """Derive the identity of an immutable first-observed Git revision record."""
    return derive_id("observation", body)
