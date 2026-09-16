"""Structured errors raised when an Agent Loadout boundary rejects input."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class ErrorCode(StrEnum):
    """Stable machine-readable reasons for rejected input and boundary failures."""

    invalid_json = "invalid-json"
    invalid_schema = "invalid-schema"
    invalid_value = "invalid-value"
    unsupported_version = "unsupported-version"
    missing_record = "missing-record"
    unapproved_tree = "unapproved-tree"
    revoked_tree = "revoked-tree"
    io = "io"


_MESSAGES: Mapping[ErrorCode, str] = MappingProxyType(
    {
        ErrorCode.invalid_json: "JSON input is invalid.",
        ErrorCode.invalid_schema: "JSON document does not match the required schema.",
        ErrorCode.invalid_value: "A value violates a domain constraint.",
        ErrorCode.unsupported_version: "The document version is not supported.",
        ErrorCode.missing_record: "A required Agent Loadout record is unavailable.",
        ErrorCode.unapproved_tree: "The selected Skill tree lacks an exact approval.",
        ErrorCode.revoked_tree: "The selected Skill tree is revoked.",
        ErrorCode.io: "An I/O boundary operation failed.",
    }
)


class LoadoutError(Exception):
    """A finite error code with structured, renderer-independent details."""

    __slots__ = ("code", "details")

    def __init__(self, code: ErrorCode, details: Mapping[str, object] | None = None) -> None:
        self.code = code
        self.details = MappingProxyType(dict(details or {}))
        super().__init__(self.message)

    @property
    def message(self) -> str:
        """The stable human-facing message associated with :attr:`code`."""
        return _MESSAGES[self.code]

    def __str__(self) -> str:
        if not self.details:
            return self.message
        rendered_details = ", ".join(f"{key}={value!r}" for key, value in self.details.items())
        return f"{self.message} ({rendered_details})"
