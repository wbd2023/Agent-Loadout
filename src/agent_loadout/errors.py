"""Structured, non-exceptional refusals returned at policy boundaries."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from .fields import Address


class ErrorCode(StrEnum):
    INVALID_POLICY = "invalid-policy"
    INVALID_RECORD = "invalid-record"
    UNSUPPORTED_RECORD = "unsupported-record"
    UNSUPPORTED_RUNTIME = "unsupported-runtime"
    SOURCE_MISMATCH = "source-mismatch"
    UNSAFE_TREE = "unsafe-tree"
    IO_FAILURE = "io-failure"


@dataclass(frozen=True, slots=True)
class LoadoutError:
    code: ErrorCode
    path: str
    message: str

    @classmethod
    def at[Node](cls, code: ErrorCode, address: Address[Node], message: str) -> Self:
        return cls(code, address.render(), message)
