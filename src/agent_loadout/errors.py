"""Structured, non-exceptional refusals returned at policy boundaries."""

from dataclasses import dataclass
from enum import StrEnum


class ErrorCode(StrEnum):
    INVALID_POLICY = "invalid-policy"
    INVALID_RECORD = "invalid-record"
    UNSUPPORTED_RECORD = "unsupported-record"


@dataclass(frozen=True, slots=True)
class LoadoutError:
    code: ErrorCode
    path: str
    message: str
