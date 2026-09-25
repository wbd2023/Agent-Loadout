"""Decode JSON records without losing invalid input before policy validation."""

import json
import math
from typing import cast

from .errors import ErrorCode, LoadoutError


class _ObjectPairs(list[tuple[str, object]]):
    """Keep object pairs until duplicate keys can be located in the tree."""


def _field_path(parent: str, field: str) -> str:
    return field if parent == "$" else f"{parent}.{field}"


def _has_surrogate(text: str) -> bool:
    return any("\ud800" <= character <= "\udfff" for character in text)


def _materialize(value: object, path: str) -> object | LoadoutError:
    if isinstance(value, _ObjectPairs):
        result: dict[str, object] = {}
        for key, child in value:
            field_path = _field_path(path, key)
            if _has_surrogate(key):
                return LoadoutError(
                    ErrorCode.INVALID_RECORD, field_path, "Unpaired Unicode surrogate in key"
                )
            if key in result:
                return LoadoutError(ErrorCode.INVALID_RECORD, field_path, "Duplicate JSON key")
            converted = _materialize(child, field_path)
            if isinstance(converted, LoadoutError):
                return converted
            result[key] = converted
        return result

    if isinstance(value, list):
        result_list: list[object] = []
        for index, child in enumerate(cast(list[object], value)):
            converted = _materialize(child, _field_path(path, str(index)))
            if isinstance(converted, LoadoutError):
                return converted
            result_list.append(converted)
        return result_list

    if isinstance(value, str) and _has_surrogate(value):
        return LoadoutError(ErrorCode.INVALID_RECORD, path, "Unpaired Unicode surrogate in string")
    if isinstance(value, float) and not math.isfinite(value):
        return LoadoutError(ErrorCode.INVALID_RECORD, path, "Non-finite JSON number")
    return value


def decode_json(data: bytes | str) -> object | LoadoutError:
    """Decode strict UTF-8 JSON, returning an error value for malformed records."""
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            return LoadoutError(ErrorCode.INVALID_RECORD, "$", f"Invalid UTF-8: {exc}")

    try:
        parsed = cast(
            object, json.loads(data, object_pairs_hook=_ObjectPairs, parse_constant=float)
        )
    except (ValueError, RecursionError) as exc:
        return LoadoutError(ErrorCode.INVALID_RECORD, "$", f"Invalid JSON: {exc}")

    try:
        return _materialize(parsed, "$")
    except RecursionError:
        return LoadoutError(
            ErrorCode.INVALID_RECORD, "$", "JSON nesting exceeds the supported depth"
        )
