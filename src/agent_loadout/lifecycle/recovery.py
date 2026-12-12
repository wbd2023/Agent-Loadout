"""
Idempotent crash Recovery, offline installation verification, and confirmed Prune.
"""

import errno
import os
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import chain
from pathlib import Path
from typing import Literal

from ..core.errors import ErrorCode, LoadoutError
from ..core.paths import ResolvedPaths
from ..core.records import format_utc
from ..review.reviews import load_reviews
from ..storage.filesystem import (
    ensure_directory,
    remove_tree_no_follow,
    replace_symlink_atomic,
)
from ..storage.locks import LockGuard, check_installation_pairing
from .generations import GenerationDescriptor, verify_generation
from .harnesses import ResolvedLink, apply_link_delta, lower_bindings, verify_links
from .publications import (
    ObservedCurrent,
    PublicationRecord,
    append_publication,
    derive_publication_id,
    load_publication_history,
    mark_publications_detached,
    observed_current,
)
from .publish import (
    AttemptJournal,
    find_in_progress_journal,
    require_no_in_progress_journal,
    write_journal,
)

_NO_RECOVERY_NEEDED = "no interrupted Attempt requires Recovery"
_CONFIRM_MISMATCH = "confirmation {given!a} does not match in-progress Attempt {expected!a}"
_ABANDON_REQUIRES_CONFIRM = "--abandon-revoked requires explicit --confirm <exact attempt_id>"
_ABANDON_ONLY_FOR_REVOKED = (
    "--abandon-revoked is only permitted when restoring a revoked predecessor"
)
_CURRENT_UNEXPECTED = "current points to neither before nor target Publication: {actual!a}"
_CANNOT_RESTORE_REVOKED = (
    "cannot restore revoked Skill {name!a}; run "
    "`agent-loadout recover --abandon-revoked --confirm {attempt_id}` "
    "to detach harnesses, then edit desired.json and publish clean state"
)
_PRUNE_IO_ERROR = "cannot prune {path!a}: {cause}"
_PRUNE_STALE = "live installation changed since PrunePlan was computed; refusing deletion"
_NOT_INITIALISED = "no Publication has been applied yet"
_DETACHED_INSTALLATION = (
    "installation was detached after a revoked recovery; edit desired.json and apply"
)
_CURRENT_MISMATCH = "current points to {actual!a}, expected {expected!a}"
_RECOVERY_IO_ERROR = "Recovery failed: {cause}"


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    """
    Outcome of idempotent Recovery for an interrupted Attempt.
    """

    attempt_id: str
    outcome: Literal["committed", "restored", "abandoned"]
    generation_id: str | None


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """
    Offline integrity and authority check of the active installation.
    """

    publication_id: str
    generation_id: str
    skill_count: int
    binding_count: int


@dataclass(frozen=True, slots=True)
class PrunePlan:
    """
    Unreferenced Generations, Publications, Preparations, and staging dirs safe to delete.
    """

    generations: tuple[Path, ...]
    preparations: tuple[Path, ...]
    staging: tuple[Path, ...]
    publications: tuple[Path, ...] = ()
    keep_recent: int = 2

    @property
    def is_empty(self) -> bool:
        return not (self.generations or self.publications or self.preparations or self.staging)


@dataclass(frozen=True, slots=True)
class PruneResult:
    """
    Paths deleted by confirmed Prune.
    """

    removed_generations: tuple[Path, ...]
    removed_preparations: tuple[Path, ...]
    removed_staging: tuple[Path, ...]
    removed_publications: tuple[Path, ...] = ()


def recover_interrupted(
    guard: LockGuard,
    *,
    confirm_attempt_id: str | None = None,
    abandon_revoked: bool = False,
    now: datetime | None = None,
) -> RecoveryResult | LoadoutError:
    """
    Resolve an in_progress Attempt journal idempotently.

    - If current already points to target Publication: finish links, append Publication
      history if missing, and mark the journal committed.
    - If current still points to before Publication (or is absent for first init): verify
      before Generation is not revoked, restore before links, remove unused target Publication
      link, clean staging, and mark restored.
    - When before Generation contains a revoked Skill and abandon_revoked=True with exact
      confirm_attempt_id: detach all managed links and current, record detachment, and mark
      the journal abandoned so a clean desired.json can be published next.
    """
    paths = guard.paths
    journal = find_in_progress_journal(paths)
    if isinstance(journal, LoadoutError):
        return journal
    if journal is None:
        return LoadoutError(ErrorCode.NOT_FOUND, str(paths.journals_dir), _NO_RECOVERY_NEEDED)

    if abandon_revoked and confirm_attempt_id != journal.attempt_id:
        return LoadoutError(ErrorCode.STALE_PLAN, "confirm", _ABANDON_REQUIRES_CONFIRM)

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

    observed = observed_current(paths)
    if isinstance(observed, LoadoutError):
        return observed

    if _is_attempt_committed(observed, journal):
        if abandon_revoked:
            return LoadoutError(ErrorCode.INVALID_POLICY, "recover", _ABANDON_ONLY_FOR_REVOKED)
        return _settle_committed_attempt(guard, journal, before_links, target_links, now=now)

    if _is_attempt_uncommitted(observed, journal) or (abandon_revoked and observed is None):
        return _restore_uncommitted_attempt(
            guard, journal, before_links, target_links, abandon_revoked=abandon_revoked
        )

    actual = None if observed is None else (observed.publication_id or observed.generation_id)
    return LoadoutError(
        ErrorCode.UNMANAGED_STATE,
        str(paths.current_path),
        _CURRENT_UNEXPECTED.format(actual=actual),
    )


def verify_installation(paths: ResolvedPaths) -> VerificationReport | LoadoutError:
    """
    Perform a complete offline integrity, link, and Review-authority audit.
    """
    pairing_error = check_installation_pairing(paths)
    if pairing_error is not None:
        return pairing_error

    pending_error = require_no_in_progress_journal(paths)
    if pending_error is not None:
        return pending_error

    history = load_publication_history(paths)
    if isinstance(history, LoadoutError):
        return history

    latest = history.latest
    if latest is None:
        return LoadoutError(ErrorCode.NOT_FOUND, str(paths.publications_path), _NOT_INITIALISED)
    if history.is_detached:
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE, str(paths.current_path), _DETACHED_INSTALLATION
        )

    observed = observed_current(paths)
    if isinstance(observed, LoadoutError):
        return observed

    if observed is None or observed.generation_id != latest.generation_id:
        actual = None if observed is None else observed.generation_id
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(paths.current_path),
            _CURRENT_MISMATCH.format(actual=actual, expected=latest.generation_id),
        )
    if observed.publication_id is not None and observed.publication_id != latest.publication_id:
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(paths.current_path),
            _CURRENT_MISMATCH.format(
                actual=observed.publication_id, expected=latest.publication_id
            ),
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

    auth_check = authority.authorise(descriptor.subjects, saved_witnesses=latest.approvals)
    if isinstance(auth_check, LoadoutError):
        return auth_check

    return VerificationReport(
        publication_id=latest.publication_id,
        generation_id=latest.generation_id,
        skill_count=len(descriptor.library),
        binding_count=len(links),
    )


def plan_prune(paths: ResolvedPaths, *, keep_recent: int = 2) -> PrunePlan | LoadoutError:
    """
    Identify unreferenced Generations, Publications (beyond keep_recent), Preps, and staging.
    """
    pairing_error = check_installation_pairing(paths)
    if pairing_error is not None:
        return pairing_error

    pending_error = require_no_in_progress_journal(paths)
    if pending_error is not None:
        return pending_error

    history = load_publication_history(paths)
    if isinstance(history, LoadoutError):
        return history

    observed = observed_current(paths)
    if isinstance(observed, LoadoutError):
        return observed

    keep_gens, keep_pubs = _retained_ids(history.records, observed, keep_recent=keep_recent)

    generations: list[Path] = []
    if paths.generations_dir.is_dir():
        for name in sorted(os.listdir(paths.generations_dir)):
            if name not in keep_gens:
                generations.append(paths.generations_dir / name)

    publications: list[Path] = []
    if paths.publications_dir.is_dir():
        for name in sorted(os.listdir(paths.publications_dir)):
            if name not in keep_pubs:
                publications.append(paths.publications_dir / name)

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
        publications=tuple(publications),
        preparations=tuple(preparations),
        staging=tuple(staging),
        keep_recent=keep_recent,
    )


def apply_prune(guard: LockGuard, plan: PrunePlan) -> PruneResult | LoadoutError:
    """
    Re-verify live retention under lock, then delete every path in a confirmed PrunePlan.
    """
    paths = guard.paths
    live_plan = plan_prune(paths, keep_recent=plan.keep_recent)
    if isinstance(live_plan, LoadoutError):
        return live_plan

    live_gens = set(live_plan.generations)
    live_pubs = set(live_plan.publications)
    for gen_path in plan.generations:
        if gen_path not in live_gens and (gen_path.exists() or gen_path.is_symlink()):
            return LoadoutError(ErrorCode.STALE_PLAN, str(gen_path), _PRUNE_STALE)
    for pub_path in plan.publications:
        if pub_path not in live_pubs and (pub_path.exists() or pub_path.is_symlink()):
            return LoadoutError(ErrorCode.STALE_PLAN, str(pub_path), _PRUNE_STALE)

    removed_gens: list[Path] = []
    removed_pubs: list[Path] = []
    removed_preps: list[Path] = []
    removed_staging: list[Path] = []

    for group, out in (
        (plan.publications, removed_pubs),
        (plan.generations, removed_gens),
        (plan.preparations, removed_preps),
        (plan.staging, removed_staging),
    ):
        for entry in group:
            if not entry.exists() and not entry.is_symlink():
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
        removed_publications=tuple(removed_pubs),
        removed_preparations=tuple(removed_preps),
        removed_staging=tuple(removed_staging),
    )


def _is_attempt_committed(observed: ObservedCurrent | None, journal: AttemptJournal) -> bool:
    if observed is None:
        return False
    if journal.target_publication_id is not None:
        return observed.publication_id == journal.target_publication_id
    return observed.generation_id == journal.target_generation_id


def _is_attempt_uncommitted(observed: ObservedCurrent | None, journal: AttemptJournal) -> bool:
    if observed is None:
        return journal.before_generation_id is None
    if journal.before_publication_id is not None and observed.publication_id is not None:
        return observed.publication_id == journal.before_publication_id
    return observed.generation_id == journal.before_generation_id


def _retained_ids(
    records: tuple[PublicationRecord, ...],
    observed: ObservedCurrent | None,
    *,
    keep_recent: int,
) -> tuple[set[str], set[str]]:
    keep_gens: set[str] = set()
    keep_pubs: set[str] = set()
    if observed is not None:
        keep_gens.add(observed.generation_id)
        if observed.publication_id is not None:
            keep_pubs.add(observed.publication_id)
    for pub in records[-max(keep_recent, 1) :]:
        keep_gens.add(pub.generation_id)
        keep_pubs.add(pub.publication_id)
    return keep_gens, keep_pubs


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

    target_pub_id = journal.target_publication_id
    recorded_at = journal.recorded_at
    if target_pub_id is None:
        recorded_at = format_utc(datetime.now(UTC) if now is None else now)
        target_pub_id = derive_publication_id(
            journal.target_generation_id,
            journal.target_bindings,
            journal.target_approvals,
            recorded_at,
            before_publication_id=journal.before_publication_id,
        )

    try:
        ensure_directory(paths.publications_dir, mode=0o755)
        replace_symlink_atomic(
            paths.publications_dir / target_pub_id,
            f"../generations/{journal.target_generation_id}",
        )
        apply_link_delta(before_links, target_links)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.current_path), _RECOVERY_IO_ERROR.format(cause=exc)
        )

    history = load_publication_history(paths)
    if isinstance(history, LoadoutError):
        return history
    if history.latest is None or history.latest.publication_id != target_pub_id:
        pub = PublicationRecord(
            publication_id=target_pub_id,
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
    *,
    abandon_revoked: bool,
) -> RecoveryResult | LoadoutError:
    paths = guard.paths
    revoked_name: str | None = None
    if journal.before_generation_id is not None:
        before_desc = verify_generation(paths.generations_dir / journal.before_generation_id)
        if isinstance(before_desc, LoadoutError):
            return before_desc
        authority = load_reviews(paths.reviews_path)
        if isinstance(authority, LoadoutError):
            return authority
        for name, subject in before_desc.subjects.items():
            if authority.is_revoked(subject.tree):
                revoked_name = name
                break

    if revoked_name is not None:
        if not abandon_revoked:
            return LoadoutError(
                ErrorCode.REVOKED,
                f"library.{revoked_name}",
                _CANNOT_RESTORE_REVOKED.format(name=revoked_name, attempt_id=journal.attempt_id),
            )
        return _abandon_revoked_attempt(guard, journal, before_links, target_links)

    if abandon_revoked:
        return LoadoutError(ErrorCode.INVALID_POLICY, "recover", _ABANDON_ONLY_FOR_REVOKED)

    try:
        apply_link_delta(target_links, before_links)
        _remove_unused_publication_link(paths, journal)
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


def _abandon_revoked_attempt(
    guard: LockGuard,
    journal: AttemptJournal,
    before_links: tuple[ResolvedLink, ...],
    target_links: tuple[ResolvedLink, ...],
) -> RecoveryResult | LoadoutError:
    paths = guard.paths
    detached = mark_publications_detached(guard, journal.before_publication_id)
    if isinstance(detached, LoadoutError):
        return detached

    try:
        # An interruption can leave either managed target at a retargeted path.
        for link in chain(before_links, target_links):
            try:
                actual = os.readlink(link.path)
            except OSError as exc:
                if exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.EINVAL):
                    raise
                continue
            if actual == link.target:
                link.path.unlink(missing_ok=True)

        if paths.current_path.is_symlink() or paths.current_path.exists():
            paths.current_path.unlink()
        _remove_unused_publication_link(paths, journal)
        _clean_staging(paths)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.current_path), _RECOVERY_IO_ERROR.format(cause=exc)
        )

    written = write_journal(paths, replace(journal, status="abandoned"))
    if isinstance(written, LoadoutError):
        return written

    return RecoveryResult(
        attempt_id=journal.attempt_id,
        outcome="abandoned",
        generation_id=None,
    )


def _remove_unused_publication_link(paths: ResolvedPaths, journal: AttemptJournal) -> None:
    if journal.target_publication_id is None:
        return
    if journal.target_publication_id == journal.before_publication_id:
        return
    pub_link = paths.publications_dir / journal.target_publication_id
    with suppress(FileNotFoundError):
        pub_link.unlink()


def _clean_staging(paths: ResolvedPaths) -> None:
    if not paths.staging_dir.is_dir():
        return
    for name in os.listdir(paths.staging_dir):
        entry = paths.staging_dir / name
        if entry.is_dir() and not entry.is_symlink():
            remove_tree_no_follow(entry)
        else:
            entry.unlink()
