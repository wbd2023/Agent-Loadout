"""
Structured, non-exceptional refusals returned at policy and lifecycle boundaries.
"""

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
    BUSY_LOCK = "busy-lock"
    INSTALLATION_CONFLICT = "installation-conflict"
    UNAPPROVED = "unapproved"
    REVOKED = "revoked"
    SOAK_NOT_MET = "soak-not-met"
    STALE_PLAN = "stale-plan"
    RECOVERY_REQUIRED = "recovery-required"
    TOPOLOGY_CONFLICT = "topology-conflict"
    UNMANAGED_STATE = "unmanaged-state"
    NOT_FOUND = "not-found"


@dataclass(frozen=True, slots=True)
class LoadoutError:
    code: ErrorCode
    path: str
    message: str

    @classmethod
    def at[Node](cls, code: ErrorCode, address: Address[Node], message: str) -> Self:
        return cls(code, address.render(), message)
