"""
Read, verify, and append exact Review approvals and sticky tree revocations.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import Address, Field, Record, RecordNode, RecordSpec, SequenceNode, ValueNode
from ..core.model import SkillSubject, TreeIdentity
from ..core.records import (
    SubjectRecord,
    TreeRecord,
    check_fields,
    check_hex,
    check_schema_version,
    check_string,
    check_utc,
    decode_json,
    encode_canonical_json,
    encode_subject,
    encode_tree_identity,
    parse_subject,
    parse_tree_identity,
    record_id,
)
from ..storage.filesystem import read_bytes_no_follow, write_bytes_atomic
from ..storage.locks import LockGuard

_REVIEWS_VERSION: Final = 1
_REVIEWS_MODE = 0o600
_APPROVAL_DOMAIN = b"agent-loadout-approval-v1"
_REVOCATION_DOMAIN = b"agent-loadout-revocation-v1"
_ID_HEX_WIDTH = 64

_ARRAY_REQUIRED = "expected array"
_DUPLICATE_APPROVAL = "duplicate approval fact"
_DUPLICATE_REVOCATION = "duplicate revocation fact"
_REVIEWS_MISSING = "reviews.json is missing"
_REVIEWS_IO_ERROR = "cannot access reviews.json: {cause}"
_WITNESS_KEYS_MISMATCH = "saved approval witnesses must cover the exact Library"
_SKILL_REVOKED = "Skill {name!a} content is revoked"
_SKILL_UNAPPROVED = "Skill {name!a} lacks an exact matching approval"


class _ApprovalRecord(RecordNode):
    subject: Final[Field[_ApprovalRecord, SubjectRecord]] = Field("subject")
    preparation_id: Final[Field[_ApprovalRecord, ValueNode]] = Field("preparation_id")
    recorded_at: Final[Field[_ApprovalRecord, ValueNode]] = Field("recorded_at")


class _RevocationRecord(RecordNode):
    tree: Final[Field[_RevocationRecord, TreeRecord]] = Field("tree")
    reason: Final[Field[_RevocationRecord, ValueNode]] = Field("reason")
    recorded_at: Final[Field[_RevocationRecord, ValueNode]] = Field("recorded_at")


class _ReviewsDocument(RecordNode):
    schema_version: Final[Field[_ReviewsDocument, ValueNode]] = Field("schema_version")
    approvals: Final[Field[_ReviewsDocument, SequenceNode[_ApprovalRecord]]] = Field("approvals")
    revocations: Final[Field[_ReviewsDocument, SequenceNode[_RevocationRecord]]] = Field(
        "revocations"
    )


_APPROVAL_SPEC: Final[RecordSpec[_ApprovalRecord]] = RecordSpec(
    required=(
        _ApprovalRecord.subject,
        _ApprovalRecord.preparation_id,
        _ApprovalRecord.recorded_at,
    ),
)
_REVOCATION_SPEC: Final[RecordSpec[_RevocationRecord]] = RecordSpec(
    required=(
        _RevocationRecord.tree,
        _RevocationRecord.reason,
        _RevocationRecord.recorded_at,
    ),
)
_REVIEWS_SPEC: Final[RecordSpec[_ReviewsDocument]] = RecordSpec(
    required=(
        _ReviewsDocument.schema_version,
        _ReviewsDocument.approvals,
        _ReviewsDocument.revocations,
    ),
)
_REVIEWS_ROOT: Final[Address[_ReviewsDocument]] = Address(context="reviews")


@dataclass(frozen=True, slots=True)
class ApprovalFact:
    """
    Immutable human approval binding exact Skill content, provenance, and Preparation.
    """

    subject: SkillSubject
    preparation_id: str
    recorded_at: str

    @property
    def approval_id(self) -> str:
        return record_id(_APPROVAL_DOMAIN, encode_canonical_json(_encode_approval(self)))


@dataclass(frozen=True, slots=True)
class RevocationFact:
    """
    Permanent refusal of a versioned Skill tree across all Providers and Sources.
    """

    tree: TreeIdentity
    reason: str
    recorded_at: str

    @property
    def revocation_id(self) -> str:
        return record_id(_REVOCATION_DOMAIN, encode_canonical_json(_encode_revocation(self)))


@dataclass(frozen=True, slots=True)
class ReviewAuthority:
    """
    Validated append-only Review authority from reviews.json.
    """

    approvals: Mapping[str, ApprovalFact]
    revocations: Mapping[TreeIdentity, RevocationFact]

    def is_revoked(self, tree: TreeIdentity) -> bool:
        return tree in self.revocations

    def matching_approval(
        self, subject: SkillSubject, *, preparation_id: str | None = None
    ) -> str | None:
        """
        Select exact retry match first, otherwise the least derived matching approval ID.
        """
        best: str | None = None
        for identity, fact in self.approvals.items():
            if fact.subject != subject:
                continue
            if preparation_id is not None and fact.preparation_id == preparation_id:
                return identity
            if best is None or identity < best:
                best = identity

        return best

    def authorise(
        self,
        subjects: Mapping[str, SkillSubject],
        *,
        saved_witnesses: Mapping[str, str] | None = None,
    ) -> Mapping[str, str] | LoadoutError:
        """
        Check sticky revocations and either verify saved witness IDs or select canonical IDs.

        Revocations always take precedence over approvals. Saved witnesses are verified without
        substituting a newer approval.
        """
        if saved_witnesses is not None and saved_witnesses.keys() != subjects.keys():
            return LoadoutError(ErrorCode.INVALID_RECORD, "reviews", _WITNESS_KEYS_MISMATCH)

        for name, subject in subjects.items():
            if subject.tree in self.revocations:
                return LoadoutError(
                    ErrorCode.REVOKED, f"library.{name}", _SKILL_REVOKED.format(name=name)
                )

        resolved: dict[str, str] = {}
        for name, subject in subjects.items():
            if saved_witnesses is not None:
                witness = saved_witnesses[name]
                fact = self.approvals.get(witness)
                if fact is None or fact.subject != subject:
                    return LoadoutError(
                        ErrorCode.UNAPPROVED,
                        f"library.{name}",
                        _SKILL_UNAPPROVED.format(name=name),
                    )
                resolved[name] = witness
            else:
                witness = self.matching_approval(subject)
                if witness is None:
                    return LoadoutError(
                        ErrorCode.UNAPPROVED,
                        f"library.{name}",
                        _SKILL_UNAPPROVED.format(name=name),
                    )
                resolved[name] = witness

        return MappingProxyType(resolved)


EMPTY_AUTHORITY = ReviewAuthority(MappingProxyType({}), MappingProxyType({}))


def parse_reviews(data: bytes | str) -> ReviewAuthority | LoadoutError:
    """
    Decode and validate reviews.json.
    """
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _REVIEWS_ROOT, spec=_REVIEWS_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_schema_version(
        record[_ReviewsDocument.schema_version],
        _REVIEWS_ROOT[_ReviewsDocument.schema_version],
        expected=_REVIEWS_VERSION,
    )
    if isinstance(version, LoadoutError):
        return version

    approvals = _parse_approvals(
        record[_ReviewsDocument.approvals], _REVIEWS_ROOT[_ReviewsDocument.approvals]
    )
    if isinstance(approvals, LoadoutError):
        return approvals

    revocations = _parse_revocations(
        record[_ReviewsDocument.revocations], _REVIEWS_ROOT[_ReviewsDocument.revocations]
    )
    if isinstance(revocations, LoadoutError):
        return revocations

    return ReviewAuthority(MappingProxyType(approvals), MappingProxyType(revocations))


def encode_reviews(authority: ReviewAuthority) -> bytes:
    """
    Encode ReviewAuthority in canonical JSON form.
    """
    record = Record[_ReviewsDocument]()
    record[_ReviewsDocument.schema_version] = _REVIEWS_VERSION
    record[_ReviewsDocument.approvals] = [
        _encode_approval(fact) for fact in authority.approvals.values()
    ]
    record[_ReviewsDocument.revocations] = [
        _encode_revocation(fact) for fact in authority.revocations.values()
    ]
    return encode_canonical_json(record.value)


def load_reviews(path: Path, *, allow_absent: bool = False) -> ReviewAuthority | LoadoutError:
    """
    Read and parse reviews.json without following symlinks.
    """
    try:
        raw = read_bytes_no_follow(path)
    except FileNotFoundError:
        if allow_absent:
            return EMPTY_AUTHORITY
        return LoadoutError(ErrorCode.UNMANAGED_STATE, str(path), _REVIEWS_MISSING)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(path), _REVIEWS_IO_ERROR.format(cause=exc))

    return parse_reviews(raw)


def append_approvals(
    guard: LockGuard, facts: Sequence[ApprovalFact]
) -> tuple[ReviewAuthority, tuple[tuple[SkillSubject, str], ...]] | LoadoutError:
    """
    Append missing approval facts all-or-none under the lock.

    Refuses if any requested tree is revoked. Reuses existing exact matching approvals without
    creating duplicates.
    """
    path = guard.paths.reviews_path
    authority = load_reviews(path, allow_absent=True)
    if isinstance(authority, LoadoutError):
        return authority

    for fact in facts:
        if authority.is_revoked(fact.subject.tree):
            return LoadoutError(
                ErrorCode.REVOKED,
                f"library.{fact.subject.name}",
                _SKILL_REVOKED.format(name=fact.subject.name),
            )

    updated = dict(authority.approvals)
    results: list[tuple[SkillSubject, str]] = []
    changed = False

    for fact in facts:
        existing = authority.matching_approval(fact.subject, preparation_id=fact.preparation_id)
        if existing is not None:
            results.append((fact.subject, existing))
            continue

        identity = fact.approval_id
        if identity not in updated:
            updated[identity] = fact
            changed = True
        results.append((fact.subject, identity))

    next_authority = ReviewAuthority(MappingProxyType(updated), authority.revocations)
    if changed or not path.exists():
        try:
            write_bytes_atomic(path, encode_reviews(next_authority), mode=_REVIEWS_MODE)
        except OSError as exc:
            return LoadoutError(
                ErrorCode.IO_FAILURE, str(path), _REVIEWS_IO_ERROR.format(cause=exc)
            )

    return next_authority, tuple(results)


def append_revocation(guard: LockGuard, fact: RevocationFact) -> ReviewAuthority | LoadoutError:
    """
    Append a sticky tree revocation under the lock, preserving any existing entry.
    """
    path = guard.paths.reviews_path
    authority = load_reviews(path, allow_absent=True)
    if isinstance(authority, LoadoutError):
        return authority

    if fact.tree in authority.revocations:
        return authority

    updated = dict(authority.revocations)
    updated[fact.tree] = fact
    next_authority = ReviewAuthority(authority.approvals, MappingProxyType(updated))

    try:
        write_bytes_atomic(path, encode_reviews(next_authority), mode=_REVIEWS_MODE)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(path), _REVIEWS_IO_ERROR.format(cause=exc))

    return next_authority


def _parse_approvals(
    value: object, address: Address[SequenceNode[_ApprovalRecord]]
) -> dict[str, ApprovalFact] | LoadoutError:
    if not isinstance(value, list):
        return LoadoutError.at(ErrorCode.INVALID_RECORD, address, _ARRAY_REQUIRED)

    result: dict[str, ApprovalFact] = {}
    for index, raw in enumerate(cast(list[object], value)):
        item_addr = address[index]
        record = check_fields(raw, item_addr, spec=_APPROVAL_SPEC)
        if isinstance(record, LoadoutError):
            return record

        subject = parse_subject(record[_ApprovalRecord.subject], item_addr[_ApprovalRecord.subject])
        if isinstance(subject, LoadoutError):
            return subject

        prep_id = check_hex(
            record[_ApprovalRecord.preparation_id],
            item_addr[_ApprovalRecord.preparation_id],
            width=_ID_HEX_WIDTH,
        )
        if isinstance(prep_id, LoadoutError):
            return prep_id

        recorded_at = check_utc(
            record[_ApprovalRecord.recorded_at], item_addr[_ApprovalRecord.recorded_at]
        )
        if isinstance(recorded_at, LoadoutError):
            return recorded_at

        fact = ApprovalFact(subject=subject, preparation_id=prep_id, recorded_at=recorded_at)
        identity = fact.approval_id
        if identity in result:
            return LoadoutError.at(ErrorCode.INVALID_RECORD, item_addr, _DUPLICATE_APPROVAL)

        result[identity] = fact

    return result


def _parse_revocations(
    value: object, address: Address[SequenceNode[_RevocationRecord]]
) -> dict[TreeIdentity, RevocationFact] | LoadoutError:
    if not isinstance(value, list):
        return LoadoutError.at(ErrorCode.INVALID_RECORD, address, _ARRAY_REQUIRED)

    result: dict[TreeIdentity, RevocationFact] = {}
    for index, raw in enumerate(cast(list[object], value)):
        item_addr = address[index]
        record = check_fields(raw, item_addr, spec=_REVOCATION_SPEC)
        if isinstance(record, LoadoutError):
            return record

        tree = parse_tree_identity(
            record[_RevocationRecord.tree], item_addr[_RevocationRecord.tree]
        )
        if isinstance(tree, LoadoutError):
            return tree

        reason = check_string(
            record[_RevocationRecord.reason], item_addr[_RevocationRecord.reason], nonempty=True
        )
        if isinstance(reason, LoadoutError):
            return reason

        recorded_at = check_utc(
            record[_RevocationRecord.recorded_at], item_addr[_RevocationRecord.recorded_at]
        )
        if isinstance(recorded_at, LoadoutError):
            return recorded_at

        if tree in result:
            return LoadoutError.at(ErrorCode.INVALID_RECORD, item_addr, _DUPLICATE_REVOCATION)

        result[tree] = RevocationFact(tree=tree, reason=reason, recorded_at=recorded_at)

    return result


def _encode_approval(fact: ApprovalFact) -> dict[str, object]:
    record = Record[_ApprovalRecord]()
    record[_ApprovalRecord.subject] = encode_subject(fact.subject)
    record[_ApprovalRecord.preparation_id] = fact.preparation_id
    record[_ApprovalRecord.recorded_at] = fact.recorded_at
    return record.value


def _encode_revocation(fact: RevocationFact) -> dict[str, object]:
    record = Record[_RevocationRecord]()
    record[_RevocationRecord.tree] = encode_tree_identity(fact.tree)
    record[_RevocationRecord.reason] = fact.reason
    record[_RevocationRecord.recorded_at] = fact.recorded_at
    return record.value
