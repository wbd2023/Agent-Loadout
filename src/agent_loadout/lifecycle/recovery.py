"""Idempotent crash Recovery, offline installation verification, and confirmed Prune."""

import os
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ..core.errors import ErrorCode, LoadoutError
from ..core.paths import ResolvedPaths
from ..core.records import format_utc
from ..review.reviews import load_reviews
from ..sources.filesystem import remove_tree_no_follow
from ..sources.locks import LockGuard
from .generations import GenerationDescriptor, verify_generation
from .harnesses import ResolvedLink, apply_link_delta, lower_bindings, verify_links
from .plans import (
    PublicationRecord,
    append_publication,
    derive_publication_id,
    load_publications,
    observed_current_generation,
)
from .publish import (
    AttemptJournal,
    find_in_progress_journal,
    require_no_in_progress_journal,
    write_journal,
)

_NO_RECOVERY_NEEDED = "no interrupted Attempt requires Recovery"
_CONFIRM_MISMATCH = "confirmation {given!a} does not match in-progress Attempt {expected!a}"
_CURRENT_UNEXPECTED = "current points to neither before nor target Generation: {actual!a}"
_CANNOT_RESTORE_REVOKED = (
    "cannot restore revoked Skill {name!a}; edit desired.json and publish clean state"
)
_PRUNE_IO_ERROR = "cannot prune {path!a}: {cause}"
_NOT_INITIALIZED = "no Publication has been applied yet"
_CURRENT_MISMATCH = "current points to {actual!a}, expected {expected!a}"
_RECOVERY_IO_ERROR = "Recovery failed: {cause}"


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    """Outcome of idempotent Recovery for an interrupted Attempt."""

    attempt_id: str
    outcome: Literal["committed", "restored"]
    generation_id: str | None


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """Offline integrity and authority check of the active installation."""

    publication_id: str
    generation_id: str
    skill_count: int
    binding_count: int


@dataclass(frozen=True, slots=True)
class PrunePlan:
    """Unreferenced Generations, Preparations, and staging directories safe to delete."""

    generations: tuple[Path, ...]
    preparations: tuple[Path, ...]
    staging: tuple[Path, ...]

    @property
    def is_empty(self) -> bool:
        return not (self.generations or self.preparations or self.staging)


@dataclass(frozen=True, slots=True)
class PruneResult:
    """Paths deleted by confirmed Prune."""

    removed_generations: tuple[Path, ...]
    removed_preparations: tuple[Path, ...]
    removed_staging: tuple[Path, ...]


def recover_interrupted(
    guard: LockGuard,
    *,
    confirm_attempt_id: str | None = None,
    now: datetime | None = None,
) -> RecoveryResult | LoadoutError:
    """
    Resolve an in_progress Attempt journal idempotently.

    - If current already points to target_generation_id: finish links, append Publication
      history if missing, and mark the journal committed.
    - If current still points to before_generation_id (or is absent for first init): verify
      before_generation is not revoked, restore before links, clean staging, and mark restored.
    """
    paths = guard.paths
    journal = find_in_progress_journal(paths)
    if isinstance(journal, LoadoutError):
        return journal
    if journal is None:
        return LoadoutError(ErrorCode.NOT_FOUND, str(paths.journals_dir), _NO_RECOVERY_NEEDED)

    if confirm_attempt_id is not None and confirm_attempt_id != journal.attempt_id:
        return LoadoutError(
            ErrorCode.STALE_PLAN,
            str(paths.journals_dir),
            _CONFIRM_MISMATCH.format(given=confirm_attempt_id, expected=journal.attempt_id),
        )

    before_links = lower_bindings(journal.before_bindings, paths)
    if isinstance(before_links, LoadoutError):
        return before_links
    target_links = lower_bindings(journal.target_bindings, paths)
    if isinstance(target_links, LoadoutError):
        return target_links

    current_gen = observed_current_generation(paths)
    if isinstance(current_gen, LoadoutError):
        return current_gen

    if current_gen == journal.target_generation_id:
        return _settle_committed_attempt(guard, journal, before_links, target_links, now=now)

    if current_gen == journal.before_generation_id:
        return _restore_uncommitted_attempt(guard, journal, before_links, target_links)

    return LoadoutError(
        ErrorCode.UNMANAGED_STATE,
        str(paths.current_path),
        _CURRENT_UNEXPECTED.format(actual=current_gen),
    )


def verify_installation(paths: ResolvedPaths) -> VerificationReport | LoadoutError:
    """Perform a complete offline integrity, link, and Review-authority audit."""
    pending_error = require_no_in_progress_journal(paths)
    if pending_error is not None:
        return pending_error

    pubs = load_publications(paths)
    if isinstance(pubs, LoadoutError):
        return pubs
    if not pubs:
        return LoadoutError(ErrorCode.NOT_FOUND, str(paths.publications_path), _NOT_INITIALIZED)

    latest = pubs[-1]
    current_gen = observed_current_generation(paths)
    if isinstance(current_gen, LoadoutError):
        return current_gen
    if current_gen != latest.generation_id:
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(paths.current_path),
            _CURRENT_MISMATCH.format(actual=current_gen, expected=latest.generation_id),
        )

    descriptor = verify_generation(paths.generations_dir / latest.generation_id)
    if isinstance(descriptor, LoadoutError):
        return descriptor
    assert isinstance(descriptor, GenerationDescriptor)

    links = lower_bindings(latest.bindings, paths)
    if isinstance(links, LoadoutError):
        return links
    link_error = verify_links(links)
    if link_error is not None:
        return link_error

    authority = load_reviews(paths.reviews_path)
    if isinstance(authority, LoadoutError):
        return authority
    auth_check = authority.authorize(descriptor.subjects, saved_witnesses=latest.approvals)
    if isinstance(auth_check, LoadoutError):
        return auth_check

    return VerificationReport(
        publication_id=latest.publication_id,
        generation_id=latest.generation_id,
        skill_count=len(descriptor.library),
        binding_count=len(links),
    )


def plan_prune(paths: ResolvedPaths, *, keep_recent: int = 2) -> PrunePlan | LoadoutError:
    """Identify unreferenced Generations (beyond keep_recent), Preparations, and staging dirs."""
    pending_error = require_no_in_progress_journal(paths)
    if pending_error is not None:
        return pending_error

    pubs = load_publications(paths)
    if isinstance(pubs, LoadoutError):
        return pubs
    current_gen = observed_current_generation(paths)
    if isinstance(current_gen, LoadoutError):
        return current_gen

    keep_ids: set[str] = set()
    if current_gen is not None:
        keep_ids.add(current_gen)
    for pub in pubs[-max(keep_recent, 1) :]:
        keep_ids.add(pub.generation_id)

    generations: list[Path] = []
    if paths.generations_dir.is_dir():
        for name in sorted(os.listdir(paths.generations_dir)):
            if name not in keep_ids:
                generations.append(paths.generations_dir / name)

    preparations: list[Path] = []
    if paths.preparations_dir.is_dir():
        for name in sorted(os.listdir(paths.preparations_dir)):
            preparations.append(paths.preparations_dir / name)

    staging: list[Path] = []
    if paths.staging_dir.is_dir():
        for name in sorted(os.listdir(paths.staging_dir)):
            staging.append(paths.staging_dir / name)

    return PrunePlan(
        generations=tuple(generations),
        preparations=tuple(preparations),
        staging=tuple(staging),
    )


def apply_prune(guard: LockGuard, plan: PrunePlan) -> PruneResult | LoadoutError:
    """Delete every path in an explicitly confirmed PrunePlan."""
    pending_error = require_no_in_progress_journal(guard.paths)
    if pending_error is not None:
        return pending_error

    removed_gens: list[Path] = []
    removed_preps: list[Path] = []
    removed_staging: list[Path] = []

    for group, out in (
        (plan.generations, removed_gens),
        (plan.preparations, removed_preps),
        (plan.staging, removed_staging),
    ):
        for entry in group:
            if not entry.exists():
                continue
            try:
                if entry.is_dir() and not entry.is_symlink():
                    remove_tree_no_follow(entry)
                else:
                    entry.unlink()
                out.append(entry)
            except OSError as exc:
                return LoadoutError(
                    ErrorCode.IO_FAILURE,
                    str(entry),
                    _PRUNE_IO_ERROR.format(path=str(entry), cause=exc),
                )

    return PruneResult(
        removed_generations=tuple(removed_gens),
        removed_preparations=tuple(removed_preps),
        removed_staging=tuple(removed_staging),
    )


def _settle_committed_attempt(
    guard: LockGuard,
    journal: AttemptJournal,
    before_links: tuple[ResolvedLink, ...],
    target_links: tuple[ResolvedLink, ...],
    *,
    now: datetime | None,
) -> RecoveryResult | LoadoutError:
    paths = guard.paths
    verified = verify_generation(paths.generations_dir / journal.target_generation_id)
    if isinstance(verified, LoadoutError):
        return verified

    try:
        apply_link_delta(before_links, target_links)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.current_path), _RECOVERY_IO_ERROR.format(cause=exc)
        )

    pubs = load_publications(paths)
    if isinstance(pubs, LoadoutError):
        return pubs
    if not pubs or pubs[-1].generation_id != journal.target_generation_id:
        recorded_at = format_utc(datetime.now(UTC) if now is None else now)
        pub = PublicationRecord(
            publication_id=derive_publication_id(
                journal.target_generation_id,
                journal.target_bindings,
                journal.target_approvals,
                recorded_at,
            ),
            generation_id=journal.target_generation_id,
            bindings=journal.target_bindings,
            approvals=journal.target_approvals,
            recorded_at=recorded_at,
        )
        appended = append_publication(guard, pub)
        if isinstance(appended, LoadoutError):
            return appended

    written = write_journal(paths, replace(journal, status="committed"))
    if isinstance(written, LoadoutError):
        return written

    return RecoveryResult(
        attempt_id=journal.attempt_id,
        outcome="committed",
        generation_id=journal.target_generation_id,
    )


def _restore_uncommitted_attempt(
    guard: LockGuard,
    journal: AttemptJournal,
    before_links: tuple[ResolvedLink, ...],
    target_links: tuple[ResolvedLink, ...],
) -> RecoveryResult | LoadoutError:
    paths = guard.paths
    if journal.before_generation_id is not None:
        before_desc = verify_generation(paths.generations_dir / journal.before_generation_id)
        if isinstance(before_desc, LoadoutError):
            return before_desc
        authority = load_reviews(paths.reviews_path)
        if isinstance(authority, LoadoutError):
            return authority
        for name, subject in before_desc.subjects.items():
            if authority.is_revoked(subject.tree):
                return LoadoutError(
                    ErrorCode.REVOKED,
                    f"library.{name}",
                    _CANNOT_RESTORE_REVOKED.format(name=name),
                )

    try:
        apply_link_delta(target_links, before_links)
        _clean_staging(paths)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.current_path), _RECOVERY_IO_ERROR.format(cause=exc)
        )

    written = write_journal(paths, replace(journal, status="restored"))
    if isinstance(written, LoadoutError):
        return written

    return RecoveryResult(
        attempt_id=journal.attempt_id,
        outcome="restored",
        generation_id=journal.before_generation_id,
    )


def _clean_staging(paths: ResolvedPaths) -> None:
    if not paths.staging_dir.is_dir():
        return
    for name in os.listdir(paths.staging_dir):
        entry = paths.staging_dir / name
        if entry.is_dir() and not entry.is_symlink():
            remove_tree_no_follow(entry)
        else:
            entry.unlink()
