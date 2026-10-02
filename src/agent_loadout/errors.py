"""Structured, non-exceptional refusals returned at policy boundaries."""

from dataclasses import dataclass
from enum import StrEnum


class ErrorCode(StrEnum):
    INVALID_POLICY = "invalid-policy"
    INVALID_RECORD = "invalid-record"
    UNSUPPORTED_RECORD = "unsupported-record"
    SOURCE_MISMATCH = "source-mismatch"
    UNSAFE_TREE = "unsafe-tree"
    IO_FAILURE = "io-failure"


@dataclass(frozen=True, slots=True)
class LoadoutError:
    code: ErrorCode
    path: str
    message: str
