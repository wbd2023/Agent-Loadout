"""
Locked Plan execution, per-attempt journals, and atomic current symlink switching.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal
from uuid import uuid4

from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import Address, Field, MapNode, Record, RecordNode, RecordSpec, ValueNode
from ..core.model import HarnessBinding
from ..core.paths import ResolvedPaths
from ..core.records import (
    check_fields,
    check_hex,
    check_schema_version,
    check_utc,
    decode_json,
    encode_canonical_json,
)
from ..core.schema import Binding
from ..review.reviews import append_approvals, load_reviews
from ..storage.filesystem import (
    ensure_directory,
    read_bytes_no_follow,
    replace_symlink_atomic,
    write_bytes_atomic,
)
from ..storage.locks import LockGuard
from .generations import build_or_reuse_generation, verify_generation
from .harnesses import ResolvedLink, apply_link_delta, check_link_readiness, lower_bindings
from .plans import Plan, new_publication_record
from .publications import (
    PublicationRecord,
    append_publication,
    encode_bindings_map,
    parse_approvals_map,
    parse_bindings_map,
    publication_baseline,
)

_JOURNAL_VERSION: Final = 1
_ID_WIDTH = 64
_ATTEMPT_WIDTH = 32

type JournalStatus = Literal["in_progress", "committed", "restored", "abandoned"]

_INVALID_STATUS = "expected in_progress, committed, restored, or abandoned"
_JOURNAL_IO_ERROR = "cannot access Attempt journal: {cause}"
_MULTIPLE_IN_PROGRESS = "multiple in_progress Attempt journals found"
_RECOVERY_REQUIRED = "interrupted Attempt {attempt_id} requires `agent-loadout recover`"
_STALE_PLAN = "live state changed since Plan was created"
_PUBLISH_IO_ERROR = "Publication failed: {cause}"


class _JournalDoc(RecordNode):
    schema_version: Final[Field[_JournalDoc, ValueNode]] = Field("schema_version")
    attempt_id: Final[Field[_JournalDoc, ValueNode]] = Field("attempt_id")
    plan_id: Final[Field[_JournalDoc, ValueNode]] = Field("plan_id")
    status: Final[Field[_JournalDoc, ValueNode]] = Field("status")
    before_publication_id: Final[Field[_JournalDoc, ValueNode]] = Field("before_publication_id")
    before_generation_id: Final[Field[_JournalDoc, ValueNode]] = Field("before_generation_id")
    before_bindings: Final[Field[_JournalDoc, MapNode[Binding]]] = Field("before_bindings")
    target_publication_id: Final[Field[_JournalDoc, ValueNode]] = Field("target_publication_id")
    target_generation_id: Final[Field[_JournalDoc, ValueNode]] = Field("target_generation_id")
    target_bindings: Final[Field[_JournalDoc, MapNode[Binding]]] = Field("target_bindings")
    target_approvals: Final[Field[_JournalDoc, MapNode[ValueNode]]] = Field("target_approvals")
    recorded_at: Final[Field[_JournalDoc, ValueNode]] = Field("recorded_at")


_JOURNAL_SPEC: Final[RecordSpec[_JournalDoc]] = RecordSpec(
    required=(
        _JournalDoc.schema_version,
        _JournalDoc.attempt_id,
        _JournalDoc.plan_id,
        _JournalDoc.status,
        _JournalDoc.before_generation_id,
        _JournalDoc.before_bindings,
        _JournalDoc.target_generation_id,
        _JournalDoc.target_bindings,
        _JournalDoc.target_approvals,
        _JournalDoc.recorded_at,
    ),
    optional=(_JournalDoc.before_publication_id, _JournalDoc.target_publication_id),
)
_JOURNAL_ROOT: Final[Address[_JournalDoc]] = Address(context="journal")


@dataclass(frozen=True, slots=True)
class AttemptJournal:
    """
    Durable record of one Plan execution (in_progress -> committed | restored | abandoned).
    """

    attempt_id: str
    plan_id: str
    status: JournalStatus
    before_generation_id: str | None
    before_bindings: Mapping[str, HarnessBinding]
    target_generation_id: str
    target_bindings: Mapping[str, HarnessBinding]
    target_approvals: Mapping[str, str]
    recorded_at: str
    before_publication_id: str | None = None
    target_publication_id: str | None = None


@dataclass(frozen=True, slots=True)
class PublishResult:
    """
    Outcome of executing a confirmed Plan.
    """

    attempt_id: str
    plan_id: str
    publication: PublicationRecord
    reused_generation: bool


def parse_journal(data: bytes | str) -> AttemptJournal | LoadoutError:
    """
    Decode and validate a per-attempt journal file.
    """
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _JOURNAL_ROOT, spec=_JOURNAL_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_schema_version(
        record[_JournalDoc.schema_version],
        _JOURNAL_ROOT[_JournalDoc.schema_version],
        expected=_JOURNAL_VERSION,
    )
    if isinstance(version, LoadoutError):
        return version

    attempt_id = check_hex(
        record[_JournalDoc.attempt_id],
        _JOURNAL_ROOT[_JournalDoc.attempt_id],
        width=_ATTEMPT_WIDTH,
    )
    if isinstance(attempt_id, LoadoutError):
        return attempt_id

    plan_id = check_hex(
        record[_JournalDoc.plan_id], _JOURNAL_ROOT[_JournalDoc.plan_id], width=_ID_WIDTH
    )
    if isinstance(plan_id, LoadoutError):
        return plan_id

    raw_status = record[_JournalDoc.status]
    if raw_status == "in_progress":
        status: JournalStatus = "in_progress"
    elif raw_status == "committed":
        status = "committed"
    elif raw_status == "restored":
        status = "restored"
    elif raw_status == "abandoned":
        status = "abandoned"
    else:
        return LoadoutError.at(
            ErrorCode.INVALID_RECORD, _JOURNAL_ROOT[_JournalDoc.status], _INVALID_STATUS
        )

    before_pub = _check_optional_hex(
        record.get(_JournalDoc.before_publication_id),
        _JOURNAL_ROOT[_JournalDoc.before_publication_id],
    )
    if isinstance(before_pub, LoadoutError):
        return before_pub

    before_gen = _check_optional_hex(
        record[_JournalDoc.before_generation_id],
        _JOURNAL_ROOT[_JournalDoc.before_generation_id],
    )
    if isinstance(before_gen, LoadoutError):
        return before_gen

    before_bindings = parse_bindings_map(
        record[_JournalDoc.before_bindings], _JOURNAL_ROOT[_JournalDoc.before_bindings]
    )
    if isinstance(before_bindings, LoadoutError):
        return before_bindings

    target_pub = _check_optional_hex(
        record.get(_JournalDoc.target_publication_id),
        _JOURNAL_ROOT[_JournalDoc.target_publication_id],
    )
    if isinstance(target_pub, LoadoutError):
        return target_pub

    target_gen = check_hex(
        record[_JournalDoc.target_generation_id],
        _JOURNAL_ROOT[_JournalDoc.target_generation_id],
        width=_ID_WIDTH,
    )
    if isinstance(target_gen, LoadoutError):
        return target_gen

    target_bindings = parse_bindings_map(
        record[_JournalDoc.target_bindings], _JOURNAL_ROOT[_JournalDoc.target_bindings]
    )
    if isinstance(target_bindings, LoadoutError):
        return target_bindings

    target_approvals = parse_approvals_map(
        record[_JournalDoc.target_approvals], _JOURNAL_ROOT[_JournalDoc.target_approvals]
    )
    if isinstance(target_approvals, LoadoutError):
        return target_approvals

    recorded_at = check_utc(record[_JournalDoc.recorded_at], _JOURNAL_ROOT[_JournalDoc.recorded_at])
    if isinstance(recorded_at, LoadoutError):
        return recorded_at

    return AttemptJournal(
        attempt_id=attempt_id,
        plan_id=plan_id,
        status=status,
        before_publication_id=before_pub,
        before_generation_id=before_gen,
        before_bindings=before_bindings,
        target_publication_id=target_pub,
        target_generation_id=target_gen,
        target_bindings=target_bindings,
        target_approvals=target_approvals,
        recorded_at=recorded_at,
    )


def encode_journal(journal: AttemptJournal) -> bytes:
    """
    Encode an AttemptJournal in canonical JSON form.
    """
    doc = Record[_JournalDoc]()
    doc[_JournalDoc.schema_version] = _JOURNAL_VERSION
    doc[_JournalDoc.attempt_id] = journal.attempt_id
    doc[_JournalDoc.plan_id] = journal.plan_id
    doc[_JournalDoc.status] = journal.status
    if journal.before_publication_id is not None:
        doc[_JournalDoc.before_publication_id] = journal.before_publication_id
    doc[_JournalDoc.before_generation_id] = journal.before_generation_id
    doc[_JournalDoc.before_bindings] = encode_bindings_map(journal.before_bindings)
    if journal.target_publication_id is not None:
        doc[_JournalDoc.target_publication_id] = journal.target_publication_id
    doc[_JournalDoc.target_generation_id] = journal.target_generation_id
    doc[_JournalDoc.target_bindings] = encode_bindings_map(journal.target_bindings)
    doc[_JournalDoc.target_approvals] = dict(journal.target_approvals)
    doc[_JournalDoc.recorded_at] = journal.recorded_at
    return encode_canonical_json(doc.value)


def write_journal(paths: ResolvedPaths, journal: AttemptJournal) -> Path | LoadoutError:
    """
    Atomically write or update journals/<attempt-id>.json.
    """
    try:
        ensure_directory(paths.journals_dir, mode=0o700)
        path = paths.journals_dir / f"{journal.attempt_id}.json"
        write_bytes_atomic(path, encode_journal(journal), mode=0o600)
        return path
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.journals_dir), _JOURNAL_IO_ERROR.format(cause=exc)
        )


def find_in_progress_journal(paths: ResolvedPaths) -> AttemptJournal | None | LoadoutError:
    """
    Return the single in_progress AttemptJournal if any, or None.
    """
    if not paths.journals_dir.exists():
        return None

    in_progress: list[AttemptJournal] = []
    try:
        names = sorted(os.listdir(paths.journals_dir))
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.journals_dir), _JOURNAL_IO_ERROR.format(cause=exc)
        )

    for name in names:
        if not name.endswith(".json"):
            continue
        path = paths.journals_dir / name
        try:
            raw = read_bytes_no_follow(path)
        except OSError as exc:
            return LoadoutError(
                ErrorCode.IO_FAILURE, str(path), _JOURNAL_IO_ERROR.format(cause=exc)
            )
        parsed = parse_journal(raw)
        if isinstance(parsed, LoadoutError):
            return parsed
        if parsed.status == "in_progress":
            in_progress.append(parsed)

    if len(in_progress) > 1:
        return LoadoutError(
            ErrorCode.RECOVERY_REQUIRED, str(paths.journals_dir), _MULTIPLE_IN_PROGRESS
        )

    return in_progress[0] if in_progress else None


def require_no_in_progress_journal(paths: ResolvedPaths) -> LoadoutError | None:
    """
    Return a RECOVERY_REQUIRED (or read) error when an interrupted Attempt is pending.
    """
    pending = find_in_progress_journal(paths)
    if isinstance(pending, LoadoutError):
        return pending
    if pending is not None:
        return LoadoutError(
            ErrorCode.RECOVERY_REQUIRED,
            str(paths.journals_dir),
            _RECOVERY_REQUIRED.format(attempt_id=pending.attempt_id),
        )
    return None


def execute_plan(
    guard: LockGuard, plan: Plan, *, now: datetime | None = None
) -> PublishResult | LoadoutError | None:
    """
    Execute a confirmed Plan under lock, returning None for a verified no-op.
    """
    paths = guard.paths
    links = _check_plan_preconditions(paths, plan)
    if isinstance(links, LoadoutError):
        return links
    before_links, target_links = links

    target = paths.generations_dir / plan.target_generation_id
    if plan.intent == "rollback" or plan.is_noop:
        verified = verify_generation(target, expected=plan.target_descriptor)
        if isinstance(verified, LoadoutError):
            return verified
        if plan.is_noop:
            return None
        reused = True
    else:
        reused = target.exists()
        built = build_or_reuse_generation(guard, plan.target_descriptor)
        if isinstance(built, LoadoutError):
            return built

    if plan.before_publication_id is None and not plan.target_descriptor.library:
        initialised = append_approvals(guard, ())
        if isinstance(initialised, LoadoutError):
            return initialised

    instant = datetime.now(UTC) if now is None else now
    attempt_id = uuid4().hex
    publication = new_publication_record(plan, now=instant)

    try:
        ensure_directory(paths.publications_dir, mode=0o755)
        replace_symlink_atomic(
            paths.publications_dir / publication.publication_id,
            f"../generations/{plan.target_generation_id}",
        )
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            str(paths.publications_dir),
            _PUBLISH_IO_ERROR.format(cause=exc),
        )

    journal = AttemptJournal(
        attempt_id=attempt_id,
        plan_id=plan.plan_id,
        status="in_progress",
        before_publication_id=plan.before_publication_id,
        before_generation_id=plan.before_generation_id,
        before_bindings=plan.before_bindings,
        target_publication_id=publication.publication_id,
        target_generation_id=plan.target_generation_id,
        target_bindings=plan.target_bindings,
        target_approvals=plan.approvals,
        recorded_at=publication.recorded_at,
    )
    written = write_journal(paths, journal)
    if isinstance(written, LoadoutError):
        return written

    try:
        if before_links != target_links:
            apply_link_delta(before_links, target_links)

        replace_symlink_atomic(paths.current_path, f"publications/{publication.publication_id}")
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.current_path), _PUBLISH_IO_ERROR.format(cause=exc)
        )

    appended = append_publication(guard, publication)
    if isinstance(appended, LoadoutError):
        return appended

    committed = write_journal(paths, replace(journal, status="committed"))
    if isinstance(committed, LoadoutError):
        return committed

    return PublishResult(
        attempt_id=attempt_id,
        plan_id=plan.plan_id,
        publication=publication,
        reused_generation=reused,
    )


def _check_plan_preconditions(
    paths: ResolvedPaths, plan: Plan
) -> tuple[tuple[ResolvedLink, ...], tuple[ResolvedLink, ...]] | LoadoutError:
    pending_error = require_no_in_progress_journal(paths)
    if pending_error is not None:
        return pending_error

    baseline = publication_baseline(paths)
    if isinstance(baseline, LoadoutError):
        return baseline
    latest_pub, generation_id, bindings = baseline
    publication_id = None if latest_pub is None else latest_pub.publication_id
    if (
        publication_id != plan.before_publication_id
        or generation_id != plan.before_generation_id
        or bindings != plan.before_bindings
    ):
        return LoadoutError(ErrorCode.STALE_PLAN, str(paths.current_path), _STALE_PLAN)

    authority = load_reviews(paths.reviews_path, allow_absent=latest_pub is None)
    if isinstance(authority, LoadoutError):
        return authority
    witness_check = authority.authorise(
        plan.target_descriptor.subjects, saved_witnesses=plan.approvals
    )
    if isinstance(witness_check, LoadoutError):
        return witness_check

    before_links = lower_bindings(plan.before_bindings, paths)
    if isinstance(before_links, LoadoutError):
        return before_links
    target_links = lower_bindings(plan.target_bindings, paths)
    if isinstance(target_links, LoadoutError):
        return target_links
    readiness = check_link_readiness(target_links, owned_links=before_links)
    if readiness is not None:
        return readiness

    return before_links, target_links


def _check_optional_hex(value: object, address: Address[ValueNode]) -> str | None | LoadoutError:
    if value is None:
        return None
    return check_hex(value, address, width=_ID_WIDTH)
