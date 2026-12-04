"""Interactive-first and saved-ID CLI for Agent Loadout."""

import argparse
import importlib.metadata
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import TextIO, assert_never, cast

from .core.config import encode_desired, parse_desired, parse_locations
from .core.errors import ErrorCode, LoadoutError
from .core.model import (
    DesiredPolicy,
    DirectoryPolicy,
    DirectoryProvenance,
    GitPolicy,
    GitProvenance,
    MachineBindings,
    TreeIdentity,
)
from .core.paths import ResolvedPaths, resolve_paths
from .core.records import encode_canonical_json, format_utc
from .lifecycle.plans import (
    Plan,
    build_publish_plan,
    build_rollback_plan,
    load_plan,
    load_publication_history,
    observed_current,
    observed_current_generation,
    save_plan,
    summarise_plan,
)
from .lifecycle.publish import (
    PublishResult,
    execute_plan,
    find_in_progress_journal,
    require_no_in_progress_journal,
)
from .lifecycle.recovery import (
    PrunePlan,
    PruneResult,
    RecoveryResult,
    VerificationReport,
    apply_prune,
    plan_prune,
    recover_interrupted,
    verify_installation,
)
from .review.observations import load_observations, remaining_soak
from .review.preparations import (
    ApprovalResult,
    DirectoryPreparationSource,
    GitPreparationSource,
    Preparation,
    PreparedSkill,
    approve_preparation,
    load_preparation,
    prepare_directory,
    prepare_git,
    propose_desired,
    resolve_selection,
)
from .review.reviews import RevocationFact, append_revocation
from .sources.git import resolve_remote_head
from .storage.filesystem import read_bytes_no_follow
from .storage.locks import LockGuard, hold_locks

type PromptFn = Callable[[str], str]

_HEX_CHARS = frozenset("0123456789abcdef")
_FALLBACK_VERSION = "0.5.2"

_UNKNOWN_COMMAND = "unknown command {command!a}"
_UNKNOWN_PROVIDER = "Provider is not configured in sources"
_GIT_PROVIDER_REQUIRED = "expected a configured Git Provider"
_REVISION_FOR_DIRECTORY = "--revision is only valid for Git Providers"
_REVISION_REQUIRED_FOR_GIT = "Git Provider requires --revision <40-hex commit>"
_CONFIRM_PREPARATION_REQUIRED = "non-interactive review requires --confirm <exact preparation_id>"
_CONFIRM_PLAN_REQUIRED = "applying a saved Plan requires --confirm <exact plan_id>"
_INVALID_TREE_HASH = "expected 64-character lowercase hex"
_REVOCATION_REASON_REQUIRED = "revocation reason is required"


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    prompt: PromptFn | None = None,
) -> int:
    """Parse CLI arguments, dispatch the command, and return an exit status."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    ask = _default_prompt(err) if prompt is None else prompt

    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    paths = resolve_paths(env)
    if isinstance(paths, LoadoutError):
        return _emit_error(args.command or "cli", paths, args.as_json, out, err)

    outcome = _dispatch(args, paths, out, err, ask)
    if isinstance(outcome, LoadoutError):
        return _emit_error(args.command, outcome, args.as_json, out, err)

    if args.as_json:
        envelope = {"output_version": 1, "command": args.command, "result": outcome}
        out.write(encode_canonical_json(envelope).decode("utf-8") + "\n")
    else:
        _print_human(args.command, outcome, out)

    return 0


def _default_prompt(err: TextIO) -> PromptFn:
    def ask(message: str) -> str:
        err.write(message)
        err.flush()
        try:
            line = sys.stdin.readline()
        except OSError:
            return ""
        return line.rstrip("\r\n")

    return ask


def _package_version() -> str:
    try:
        return importlib.metadata.version("agent-loadout")
    except importlib.metadata.PackageNotFoundError:
        return _FALLBACK_VERSION


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-loadout",
        description="Manage a reviewed personal Skill Library and cross-Harness symlink Loadout.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_package_version()}")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit canonical JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show active Generation, bindings, or pending Recovery")

    chk = sub.add_parser("check", help="check upstream Git Providers for newer commits")
    chk.add_argument("provider", nargs="?", default=None, help="specific Git Provider name")

    prep = sub.add_parser("prepare", help="snapshot candidate Skills and save a Preparation ID")
    prep.add_argument("provider", help="configured Directory or Git Provider name")
    prep.add_argument("--revision", default=None, help="40-hex commit SHA for Git Providers")
    prep.add_argument("--path", action="append", default=[], help="explicit relative Skill path")

    rev = sub.add_parser("review", help="inspect diffs and approve candidate Skills")
    rev.add_argument("target", help="Provider name (interactive) or 64-hex Preparation ID")
    rev.add_argument("--revision", default=None, help="40-hex commit SHA for Git Providers")
    rev.add_argument("--path", action="append", default=[], help="explicit relative Skill path")
    rev.add_argument("--propose", action="store_true", help="print proposed desired.json only")
    rev.add_argument("--approve", nargs="+", default=None, help="Skill names or paths to approve")
    rev.add_argument("--confirm", default=None, help="exact Preparation ID confirmation")
    rev.add_argument(
        "--write-desired",
        action="store_true",
        help="atomically write the canonical desired.json update (never publishes)",
    )

    revoke = sub.add_parser("revoke", help="permanently revoke a versioned Skill tree hash")
    revoke.add_argument("tree_sha256", help="64-character lowercase SHA-256 tree hash")
    revoke.add_argument("--reason", required=True, help="reason for permanent revocation")

    plan = sub.add_parser("plan", help="compute and save an exact transition Plan")
    plan_sub = plan.add_subparsers(dest="plan_intent")
    rb_plan = plan_sub.add_parser("rollback", help="save an offline Rollback Plan")
    rb_plan.add_argument("publication_id", nargs="?", default=None, help="target Publication ID")

    apply_cmd = sub.add_parser("apply", help="publish desired state (interactive or saved Plan)")
    apply_cmd.add_argument("--plan", dest="plan_id", default=None, help="saved 64-hex Plan ID")
    apply_cmd.add_argument("--confirm", default=None, help="exact Plan ID confirmation")

    rb = sub.add_parser("rollback", help="interactively roll back to a retained Publication")
    rb.add_argument("publication_id", nargs="?", default=None, help="target Publication ID")

    rec = sub.add_parser("recover", help="idempotently resolve an interrupted Attempt")
    rec.add_argument("--confirm", default=None, help="exact 32-hex Attempt ID confirmation")
    rec.add_argument(
        "--abandon-revoked",
        action="store_true",
        help="detach all managed links when the interrupted predecessor is revoked",
    )

    sub.add_parser("verify", help="audit active Generation hashes, views, links, and Reviews")

    prune = sub.add_parser("prune", help="delete unreferenced Generations, Preparations, staging")
    prune.add_argument("--keep", type=int, default=2, help="recent Publications to retain")
    prune.add_argument("--confirm", action="store_true", help="actually delete listed items")

    return parser


def _dispatch(
    args: argparse.Namespace,
    paths: ResolvedPaths,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
    cmd = args.command
    if cmd == "status":
        return _cmd_status(paths)
    if cmd == "check":
        return _cmd_check(paths, args.provider)
    if cmd == "prepare":
        return _cmd_prepare(paths, args.provider, args.revision, tuple(args.path))
    if cmd == "review":
        return _cmd_review(args, paths, out, err, prompt)
    if cmd == "revoke":
        return _cmd_revoke(paths, args.tree_sha256, args.reason)
    if cmd == "plan":
        return _cmd_plan(paths, args.plan_intent, getattr(args, "publication_id", None))
    if cmd == "apply":
        return _cmd_apply(paths, args.plan_id, args.confirm, args.as_json, out, err, prompt)
    if cmd == "rollback":
        return _cmd_rollback(paths, args.publication_id, args.as_json, out, err, prompt)
    if cmd == "recover":
        return _cmd_recover(paths, args.confirm, args.abandon_revoked)
    if cmd == "verify":
        return _cmd_verify(paths)
    if cmd == "prune":
        return _cmd_prune(paths, args.keep, args.confirm)

    return LoadoutError(ErrorCode.INVALID_POLICY, "command", _UNKNOWN_COMMAND.format(command=cmd))


def _load_config(paths: ResolvedPaths) -> tuple[DesiredPolicy, MachineBindings] | LoadoutError:
    try:
        desired_bytes = read_bytes_no_follow(paths.desired_path)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(paths.desired_path), str(exc))

    desired = parse_desired(desired_bytes)
    if isinstance(desired, LoadoutError):
        return desired

    locations_bytes: bytes | None = None
    if paths.locations_path.exists():
        try:
            locations_bytes = read_bytes_no_follow(paths.locations_path)
        except OSError as exc:
            return LoadoutError(ErrorCode.IO_FAILURE, str(paths.locations_path), str(exc))

    locations = parse_locations(locations_bytes, desired)
    if isinstance(locations, LoadoutError):
        return locations

    return desired, locations


def _cmd_status(paths: ResolvedPaths) -> dict[str, object] | LoadoutError:
    pending = find_in_progress_journal(paths)
    if isinstance(pending, LoadoutError):
        return pending
    if pending is not None:
        return {
            "state": "recovery_required",
            "attempt_id": pending.attempt_id,
            "plan_id": pending.plan_id,
            "target_generation_id": pending.target_generation_id,
        }

    pending_soaks = _collect_pending_soaks(paths)

    history = load_publication_history(paths)
    if isinstance(history, LoadoutError):
        return history
    observed = observed_current(paths)
    if isinstance(observed, LoadoutError):
        return observed
    current_pub = None if observed is None else observed.publication_id
    current_gen = None if observed is None else observed.generation_id

    if history.is_detached:
        return {
            "state": "detached" if observed is None else "drifted",
            "detached_after": history.detached_after,
            "current_publication_id": current_pub,
            "current_generation_id": current_gen,
            "publication_count": len(history.records),
            "pending_soaks": pending_soaks,
        }

    if not history.records:
        return {
            "state": "uninitialised",
            "current_publication_id": current_pub,
            "current_generation_id": current_gen,
            "pending_soaks": pending_soaks,
        }

    latest = history.records[-1]
    is_active = (
        observed is not None
        and observed.generation_id == latest.generation_id
        and (observed.publication_id is None or observed.publication_id == latest.publication_id)
    )
    return {
        "state": "active" if is_active else "drifted",
        "publication_id": latest.publication_id,
        "generation_id": latest.generation_id,
        "current_publication_id": current_pub,
        "current_generation_id": current_gen,
        "binding_count": len(latest.bindings),
        "publication_count": len(history.records),
        "pending_soaks": pending_soaks,
    }


def _cmd_check(
    paths: ResolvedPaths, provider_filter: str | None
) -> dict[str, object] | LoadoutError:
    config = _load_config(paths)
    if isinstance(config, LoadoutError):
        return config
    desired, _ = config
    ledger = load_observations(paths.observations_path)
    if isinstance(ledger, LoadoutError):
        return ledger

    targets: list[tuple[str, GitPolicy]] = []
    if provider_filter is not None:
        policy = desired.providers.get(provider_filter)
        if policy is None:
            return LoadoutError(
                ErrorCode.INVALID_POLICY, f"sources.{provider_filter}", _UNKNOWN_PROVIDER
            )
        if not isinstance(policy, GitPolicy):
            return LoadoutError(
                ErrorCode.INVALID_POLICY, f"sources.{provider_filter}", _GIT_PROVIDER_REQUIRED
            )
        targets.append((provider_filter, policy))
    else:
        for name, policy in sorted(desired.providers.items()):
            if isinstance(policy, GitPolicy):
                targets.append((name, policy))

    now = datetime.now(UTC)
    checked: list[dict[str, object]] = []
    for name, policy in targets:
        upstream_head = resolve_remote_head(policy.repository, diagnostic_path=f"sources.{name}")
        if isinstance(upstream_head, LoadoutError):
            return upstream_head
        pinned = sorted({entry.selection.revision for entry in policy.entries.values()})
        obs = ledger.get(policy.repository, upstream_head)
        rem_secs: int | None = None
        if obs is not None:
            rem = remaining_soak(
                ledger, policy.repository, upstream_head, policy.minimum_soak, now=now
            )
            if isinstance(rem, timedelta):
                rem_secs = int(rem.total_seconds())
        checked.append(
            {
                "provider": name,
                "repository": policy.repository,
                "pinned_revisions": pinned,
                "upstream_head": upstream_head,
                "update_available": upstream_head not in pinned,
                "observed_at": None if obs is None else obs.first_observed_at,
                "remaining_soak_seconds": rem_secs,
            }
        )

    return {"kind": "checked", "providers": checked}


def _cmd_prepare(
    paths: ResolvedPaths,
    provider: str,
    revision: str | None,
    explicit_paths: tuple[str, ...],
) -> dict[str, object] | LoadoutError:
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        config = _load_config(guard.paths)
        if isinstance(config, LoadoutError):
            return config
        desired, locations = config
        prep = _prepare_provider(guard, desired, locations, provider, revision, explicit_paths)
        if isinstance(prep, LoadoutError):
            return prep

    return _preparation_payload(prep, paths=paths, desired=desired)


def _cmd_review(
    args: argparse.Namespace,
    paths: ResolvedPaths,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
    is_prep_id = len(args.target) == 64 and all(ch in _HEX_CHARS for ch in args.target)
    if is_prep_id:
        with hold_locks(paths) as guard:
            if isinstance(guard, LoadoutError):
                return guard
            config = _load_config(guard.paths)
            if isinstance(config, LoadoutError):
                return config
            desired, locations = config
            return _review_saved_preparation(guard, desired, locations, args)
    return _review_provider_interactive(paths, args, out, err, prompt)


def _review_saved_preparation(
    guard: LockGuard,
    desired: DesiredPolicy,
    locations: MachineBindings,
    args: argparse.Namespace,
) -> dict[str, object] | LoadoutError:
    prep = load_preparation(guard.paths, args.target)
    if isinstance(prep, LoadoutError):
        return prep
    if args.propose:
        selectors = args.approve or [skill.path for skill in prep.skills]
        return _propose_payload(desired, prep, selectors)

    if args.confirm != prep.preparation_id:
        return LoadoutError(ErrorCode.STALE_PLAN, "confirm", _CONFIRM_PREPARATION_REQUIRED)

    selectors: list[str] = list(args.approve) if args.approve else []
    result = approve_preparation(
        guard,
        desired,
        locations,
        prep.preparation_id,
        selectors,
        write_desired=args.write_desired,
    )
    if isinstance(result, LoadoutError):
        return result
    return _approval_payload(result)


def _prepare_provider(
    guard: LockGuard,
    desired: DesiredPolicy,
    locations: MachineBindings,
    provider: str,
    revision: str | None,
    explicit_paths: tuple[str, ...],
) -> Preparation | LoadoutError:
    policy = desired.providers.get(provider)
    if policy is None:
        return LoadoutError(ErrorCode.INVALID_POLICY, f"sources.{provider}", _UNKNOWN_PROVIDER)

    match policy:
        case DirectoryPolicy():
            if revision is not None:
                return LoadoutError(ErrorCode.INVALID_POLICY, "revision", _REVISION_FOR_DIRECTORY)
            return prepare_directory(
                guard, desired, locations, provider, explicit_paths=explicit_paths
            )
        case GitPolicy():
            if revision is None:
                return LoadoutError(
                    ErrorCode.INVALID_POLICY, "revision", _REVISION_REQUIRED_FOR_GIT
                )
            return prepare_git(guard, desired, provider, revision, explicit_paths=explicit_paths)
        case _:
            assert_never(policy)


def _review_provider_interactive(
    paths: ResolvedPaths,
    args: argparse.Namespace,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        config = _load_config(guard.paths)
        if isinstance(config, LoadoutError):
            return config
        desired, locations = config
        prep = _prepare_provider(
            guard, desired, locations, args.target, args.revision, tuple(args.path)
        )
        if isinstance(prep, LoadoutError):
            return prep

    if not prep.skills:
        return {"kind": "empty", "preparation_id": prep.preparation_id, "skills": []}

    selectors = (
        list(args.approve) if args.approve is not None else [skill.path for skill in prep.skills]
    )
    chosen = resolve_selection(prep, selectors)
    if isinstance(chosen, LoadoutError):
        return chosen
    if args.propose:
        return _propose_payload(desired, prep, [item.path for item in chosen])

    review_stream = err if args.as_json else out
    _print_review_subjects(prep, chosen, desired, review_stream)
    answer = prompt(f"Approve {len(chosen)} shown Skill(s)? [y/N] ").strip().lower()
    if answer not in ("y", "yes"):
        return {"kind": "declined", "preparation_id": prep.preparation_id}

    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        fresh_config = _load_config(guard.paths)
        if isinstance(fresh_config, LoadoutError):
            return fresh_config
        fresh_desired, fresh_locations = fresh_config
        result = approve_preparation(
            guard,
            fresh_desired,
            fresh_locations,
            prep.preparation_id,
            [item.path for item in chosen],
            write_desired=args.write_desired,
        )
        if isinstance(result, LoadoutError):
            return result
    return _approval_payload(result)


def _propose_payload(
    desired: DesiredPolicy, prep: Preparation, selectors: Sequence[str]
) -> dict[str, object] | LoadoutError:
    chosen = resolve_selection(prep, selectors)
    if isinstance(chosen, LoadoutError):
        return chosen
    proposed = propose_desired(desired, [item.subject for item in chosen])
    if isinstance(proposed, LoadoutError):
        return proposed
    return {
        "kind": "proposed",
        "preparation_id": prep.preparation_id,
        "desired": json.loads(encode_desired(proposed)),
    }


def _cmd_revoke(
    paths: ResolvedPaths, tree_sha256: str, reason: str
) -> dict[str, object] | LoadoutError:
    if len(tree_sha256) != 64 or not all(ch in _HEX_CHARS for ch in tree_sha256):
        return LoadoutError(ErrorCode.INVALID_RECORD, "tree_sha256", _INVALID_TREE_HASH)
    if not reason.strip():
        return LoadoutError(ErrorCode.INVALID_RECORD, "reason", _REVOCATION_REASON_REQUIRED)

    fact = RevocationFact(
        tree=TreeIdentity(version=2, sha256=tree_sha256),
        reason=reason,
        recorded_at=format_utc(datetime.now(UTC)),
    )
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        updated = append_revocation(guard, fact)
        if isinstance(updated, LoadoutError):
            return updated

    return {
        "kind": "revoked",
        "revocation_id": fact.revocation_id,
        "tree_sha256": tree_sha256,
        "reason": reason,
    }


def _cmd_plan(
    paths: ResolvedPaths, intent: str | None, pub_id: str | None
) -> dict[str, object] | LoadoutError:
    pending_error = require_no_in_progress_journal(paths)
    if pending_error is not None:
        return pending_error

    plan: Plan | LoadoutError
    if intent == "rollback":
        plan = build_rollback_plan(paths, target_publication_id=pub_id)
    else:
        config = _load_config(paths)
        if isinstance(config, LoadoutError):
            return config
        plan = build_publish_plan(paths, config[0], config[1])

    if isinstance(plan, LoadoutError):
        return plan

    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        saved = save_plan(guard, plan)
        if isinstance(saved, LoadoutError):
            return saved

    return _plan_payload(paths, plan)


def _cmd_apply(
    paths: ResolvedPaths,
    plan_id: str | None,
    confirm: str | None,
    as_json: bool,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
    if plan_id is not None:
        if confirm != plan_id:
            return LoadoutError(ErrorCode.STALE_PLAN, "confirm", _CONFIRM_PLAN_REQUIRED)
        plan = load_plan(paths, plan_id)
        if isinstance(plan, LoadoutError):
            return plan
        return _execute_under_lock(paths, plan)

    config = _load_config(paths)
    if isinstance(config, LoadoutError):
        return config
    plan = build_publish_plan(paths, config[0], config[1])
    if isinstance(plan, LoadoutError):
        return plan

    if plan.is_noop:
        return {"kind": "no_op", "generation_id": plan.target_generation_id}

    _print_plan_summary(paths, plan, err if as_json else out)
    answer = prompt("Apply this Plan? [y/N] ").strip().lower()
    if answer not in ("y", "yes"):
        return {"kind": "declined", "plan_id": plan.plan_id}

    return _execute_under_lock(paths, plan)


def _cmd_rollback(
    paths: ResolvedPaths,
    pub_id: str | None,
    as_json: bool,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
    plan = build_rollback_plan(paths, target_publication_id=pub_id)
    if isinstance(plan, LoadoutError):
        return plan

    _print_plan_summary(paths, plan, err if as_json else out)
    answer = prompt("Apply this Rollback? [y/N] ").strip().lower()
    if answer not in ("y", "yes"):
        return {"kind": "declined", "plan_id": plan.plan_id}

    return _execute_under_lock(paths, plan)


def _execute_under_lock(paths: ResolvedPaths, plan: Plan) -> dict[str, object] | LoadoutError:
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        result = execute_plan(guard, plan)
        if isinstance(result, LoadoutError):
            return result
    return _publish_payload(result)


def _cmd_recover(
    paths: ResolvedPaths, confirm: str | None, abandon_revoked: bool
) -> dict[str, object] | LoadoutError:
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        result = recover_interrupted(
            guard, confirm_attempt_id=confirm, abandon_revoked=abandon_revoked
        )
        if isinstance(result, LoadoutError):
            return result
    return _recovery_payload(result)


def _cmd_verify(paths: ResolvedPaths) -> dict[str, object] | LoadoutError:
    report = verify_installation(paths)
    if isinstance(report, LoadoutError):
        return report
    assert isinstance(report, VerificationReport)
    return {
        "kind": "verified",
        "publication_id": report.publication_id,
        "generation_id": report.generation_id,
        "skill_count": report.skill_count,
        "binding_count": report.binding_count,
    }


def _cmd_prune(paths: ResolvedPaths, keep: int, confirm: bool) -> dict[str, object] | LoadoutError:
    if not confirm:
        prune = plan_prune(paths, keep_recent=keep)
        if isinstance(prune, LoadoutError):
            return prune
        assert isinstance(prune, PrunePlan)
        return {
            "kind": "prune_preview",
            "generations": [str(p) for p in prune.generations],
            "publications": [str(p) for p in prune.publications],
            "preparations": [str(p) for p in prune.preparations],
            "staging": [str(p) for p in prune.staging],
        }

    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        prune = plan_prune(guard.paths, keep_recent=keep)
        if isinstance(prune, LoadoutError):
            return prune
        assert isinstance(prune, PrunePlan)
        result = apply_prune(guard, prune)
        if isinstance(result, LoadoutError):
            return result
    assert isinstance(result, PruneResult)
    return {
        "kind": "pruned",
        "removed_generations": [str(p) for p in result.removed_generations],
        "removed_publications": [str(p) for p in result.removed_publications],
        "removed_preparations": [str(p) for p in result.removed_preparations],
        "removed_staging": [str(p) for p in result.removed_staging],
    }


def _collect_pending_soaks(paths: ResolvedPaths) -> list[dict[str, object]]:
    if not paths.desired_path.exists():
        return []
    try:
        desired_bytes = read_bytes_no_follow(paths.desired_path)
    except OSError:
        return []
    desired = parse_desired(desired_bytes)
    if isinstance(desired, LoadoutError):
        return []
    ledger = load_observations(paths.observations_path)
    if isinstance(ledger, LoadoutError):
        return []

    pending: list[dict[str, object]] = []
    now = datetime.now(UTC)
    for provider, policy in sorted(desired.providers.items()):
        if not isinstance(policy, GitPolicy) or policy.minimum_soak <= timedelta(0):
            continue
        active_revisions = {entry.selection.revision for entry in policy.entries.values()}
        for obs in ledger.observations.values():
            if obs.repository != policy.repository or obs.revision in active_revisions:
                continue
            rem = remaining_soak(ledger, obs.repository, obs.revision, policy.minimum_soak, now=now)
            if isinstance(rem, timedelta) and rem > timedelta(0):
                pending.append(
                    {
                        "provider": provider,
                        "repository": obs.repository,
                        "revision": obs.revision,
                        "first_observed_at": obs.first_observed_at,
                        "remaining_seconds": int(rem.total_seconds()),
                    }
                )
    return pending


def _preparation_payload(
    prep: Preparation, *, paths: ResolvedPaths, desired: DesiredPolicy
) -> dict[str, object]:
    source_obj: dict[str, object]
    soak_remaining: int | None = None
    match prep.source:
        case DirectoryPreparationSource(root=root):
            source_obj = {"kind": "directory", "root": root}
        case GitPreparationSource(repository=repository, revision=revision):
            source_obj = {"kind": "git", "repository": repository, "revision": revision}
            policy = desired.providers.get(prep.provider)
            ledger = load_observations(paths.observations_path)
            if isinstance(policy, GitPolicy) and not isinstance(ledger, LoadoutError):
                rem = remaining_soak(ledger, repository, revision, policy.minimum_soak)
                if isinstance(rem, timedelta):
                    soak_remaining = int(rem.total_seconds())
        case _:
            assert_never(prep.source)

    current_gen = observed_current_generation(paths)
    installed_names: set[str] = set()
    if isinstance(current_gen, str):
        lib_dir = paths.generations_dir / current_gen / "library"
        if lib_dir.is_dir():
            installed_names = {entry.name for entry in lib_dir.iterdir()}

    skills_list: list[dict[str, object]] = []
    for skill in prep.skills:
        status, old_prov, new_prov = _classify_prepared_skill(skill, desired, installed_names)
        entry_payload: dict[str, object] = {
            "name": skill.subject.name,
            "path": skill.path,
            "status": status,
            "provenance": new_prov,
            "tree_sha256": skill.subject.tree.sha256,
            "changed_files": [change.path for change in skill.changes],
        }
        if old_prov is not None and old_prov != new_prov:
            entry_payload["previous_provenance"] = old_prov
        skills_list.append(entry_payload)

    payload: dict[str, object] = {
        "kind": "prepared",
        "preparation_id": prep.preparation_id,
        "provider": prep.provider,
        "source": source_obj,
        "skills": skills_list,
    }
    if soak_remaining is not None:
        payload["remaining_soak_seconds"] = soak_remaining
    return payload


def _approval_payload(result: ApprovalResult) -> dict[str, object]:
    return {
        "kind": "approved",
        "preparation_id": result.preparation_id,
        "wrote_desired": result.wrote_desired,
        "approvals": [
            {"skill": subject.name, "approval_id": approval_id}
            for subject, approval_id in result.approvals
        ],
        "desired": json.loads(encode_desired(result.proposed_desired)),
    }


def _plan_payload(paths: ResolvedPaths, plan: Plan) -> dict[str, object]:
    summary = summarise_plan(paths, plan)
    return {
        "kind": "saved_plan",
        "plan_id": plan.plan_id,
        "intent": plan.intent,
        "target_generation_id": plan.target_generation_id,
        "added_skills": list(summary.added_skills),
        "removed_skills": list(summary.removed_skills),
        "changed_skills": list(summary.changed_skills),
        "bindings_changed": summary.bindings_changed,
        "is_noop": summary.is_noop,
    }


def _publish_payload(result: PublishResult) -> dict[str, object]:
    return {
        "kind": "published",
        "attempt_id": result.attempt_id,
        "plan_id": result.plan_id,
        "publication_id": result.publication.publication_id,
        "generation_id": result.publication.generation_id,
        "reused_generation": result.reused_generation,
    }


def _recovery_payload(result: RecoveryResult) -> dict[str, object]:
    return {
        "kind": f"recovered_{result.outcome}",
        "attempt_id": result.attempt_id,
        "generation_id": result.generation_id,
    }


def _emit_error(command: str, error: LoadoutError, as_json: bool, out: TextIO, err: TextIO) -> int:
    if as_json:
        envelope = {
            "output_version": 1,
            "command": command,
            "error": {"code": error.code.value, "path": error.path, "message": error.message},
        }
        out.write(encode_canonical_json(envelope).decode("utf-8") + "\n")
    else:
        err.write(f"error [{error.code.value}] {error.path}: {error.message}\n")
    return 1


def _format_subject_provenance(skill: PreparedSkill) -> str:
    prov = skill.subject.provenance
    match prov:
        case DirectoryProvenance(path=path):
            return f"{skill.subject.provider}:{path}"
        case GitProvenance(repository=repo, revision=rev, path=path):
            return f"{skill.subject.provider}:{repo}@{rev[:12]}:{path}"
        case _:
            assert_never(prov)


def _desired_entry_provenance(desired: DesiredPolicy, name: str) -> tuple[str, str] | None:
    for provider, policy in desired.providers.items():
        match policy:
            case DirectoryPolicy(entries=entries):
                entry = entries.get(name)
                if entry is not None:
                    return f"{provider}:{entry.selection.path}", entry.tree_sha256
            case GitPolicy(repository=repo, entries=entries):
                entry = entries.get(name)
                if entry is not None:
                    rev = entry.selection.revision[:12]
                    return f"{provider}:{repo}@{rev}:{entry.selection.path}", entry.tree_sha256
            case _:
                assert_never(policy)
    return None


def _classify_prepared_skill(
    skill: PreparedSkill,
    desired: DesiredPolicy,
    installed_names: set[str] | None = None,
) -> tuple[str, str | None, str]:
    new_prov = _format_subject_provenance(skill)
    existing = _desired_entry_provenance(desired, skill.subject.name)
    if existing is None:
        if installed_names is not None and skill.subject.name not in installed_names:
            return "new", None, new_prov
        return "new", None, new_prov

    old_prov, old_sha = existing
    content_changed = bool(skill.changes) or old_sha != skill.subject.tree.sha256
    prov_changed = old_prov != new_prov
    if content_changed and prov_changed:
        return "changed+relocated", old_prov, new_prov
    if content_changed:
        return "changed", old_prov, new_prov
    if prov_changed:
        return "relocated", old_prov, new_prov
    if installed_names is not None and skill.subject.name not in installed_names:
        return "new", old_prov, new_prov
    return "unchanged", old_prov, new_prov


def _print_review_subjects(
    prep: Preparation,
    chosen: Sequence[PreparedSkill],
    desired: DesiredPolicy,
    out: TextIO,
) -> None:
    out.write(
        f"Preparation {prep.preparation_id[:12]} ({prep.provider}): "
        f"{len(chosen)} skill(s) selected for approval\n"
    )
    for skill in chosen:
        status, old_prov, new_prov = _classify_prepared_skill(skill, desired)
        prov_display = (
            f"{old_prov} -> {new_prov}"
            if old_prov is not None and old_prov != new_prov
            else new_prov
        )
        out.write(
            f"  [{status}] {skill.subject.name} | {prov_display} "
            f"[{skill.subject.tree.sha256[:12]}]\n"
        )
        for change in skill.changes:
            if change.text_diff:
                out.write(change.text_diff)
            else:
                out.write(f"    [{change.kind}] {change.path}\n")


def _print_plan_summary(paths: ResolvedPaths, plan: Plan, out: TextIO) -> None:
    summary = summarise_plan(paths, plan)
    out.write(f"Plan {plan.plan_id[:12]} ({plan.intent}) -> {plan.target_generation_id[:12]}\n")
    for name in summary.added_skills:
        out.write(f"  + {name}\n")
    for name in summary.removed_skills:
        out.write(f"  - {name}\n")
    for name in summary.changed_skills:
        out.write(f"  ~ {name}\n")
    if summary.bindings_changed:
        out.write("  ~ harness bindings updated\n")


def _print_human(command: str, payload: dict[str, object], out: TextIO) -> None:
    if command == "status":
        _print_status(payload, out)
    elif command == "check":
        _print_check(payload, out)
    elif command == "prepare":
        _print_prepared_payload(payload, out)
    elif command == "verify":
        gen = str(payload["generation_id"])[:12]
        out.write(
            f"Verified generation {gen} "
            f"({payload['skill_count']} skills, {payload['binding_count']} bindings)\n"
        )
    elif payload.get("kind") == "approved":
        approvals = cast(list[dict[str, object]], payload["approvals"])
        names = ", ".join(str(item["skill"]) for item in approvals)
        suffix = " (updated desired.json)" if payload.get("wrote_desired") else ""
        out.write(f"Approved {len(approvals)} skill(s): {names}{suffix}\n")
    elif payload.get("kind") == "saved_plan":
        _print_saved_plan(payload, out)
    elif payload.get("kind") == "published":
        gen = str(payload["generation_id"])[:12]
        pub = str(payload["publication_id"])[:12]
        reused = " (reused)" if payload.get("reused_generation") else ""
        out.write(f"Published generation {gen}{reused} [publication {pub}]\n")
    elif payload.get("kind") in (
        "recovered_committed",
        "recovered_restored",
        "recovered_abandoned",
    ):
        action = str(payload["kind"]).removeprefix("recovered_")
        gen = payload.get("generation_id")
        target = "none" if gen is None else str(gen)[:12]
        out.write(f"Recovered attempt {str(payload['attempt_id'])[:12]}: {action} ({target})\n")
    elif payload.get("kind") == "revoked":
        sha = str(payload["tree_sha256"])[:12]
        out.write(f"Revoked tree {sha} ({payload['reason']})\n")
    elif payload.get("kind") in ("prune_preview", "pruned"):
        _print_prune(payload, out)
    elif payload.get("kind") == "no_op":
        out.write(f"Already up to date (generation {str(payload['generation_id'])[:12]})\n")
    elif payload.get("kind") == "declined":
        out.write("Aborted.\n")
    elif payload.get("kind") == "proposed":
        out.write(json.dumps(payload["desired"], indent=2, sort_keys=True) + "\n")
    else:
        out.write(f"{command}: {json.dumps(payload, sort_keys=True)}\n")


def _print_status(payload: dict[str, object], out: TextIO) -> None:
    state = str(payload["state"])
    if state == "recovery_required":
        out.write(
            f"Recovery required: attempt {str(payload['attempt_id'])[:12]} "
            f"(target {str(payload['target_generation_id'])[:12]})\n"
        )
        out.write("Run `agent-loadout recover` to finish or restore cleanly.\n")
        return

    if state == "uninitialised":
        out.write("Status: uninitialised (no Publication applied yet)\n")
    elif state == "detached":
        out.write("Status: detached (revoked Recovery abandoned; edit desired.json and apply)\n")
    elif payload.get("publication_id") is None:
        out.write(f"Status: {state} (detached history with unexpected current pointer)\n")
    else:
        gen = str(payload["generation_id"])[:12]
        pub = str(payload["publication_id"])[:12]
        out.write(
            f"Status: {state} | generation {gen} | publication {pub} "
            f"({payload['binding_count']} bindings, {payload['publication_count']} total)\n"
        )

    pending = cast(list[dict[str, object]], payload.get("pending_soaks", []))
    if pending:
        out.write("Pending Git soaks:\n")
        for item in pending:
            rem = _format_seconds(cast(int, item["remaining_seconds"]))
            out.write(
                f"  - {item['provider']} @ {str(item['revision'])[:12]} "
                f"({rem} remaining, first observed {item['first_observed_at']})\n"
            )


def _print_check(payload: dict[str, object], out: TextIO) -> None:
    providers = cast(list[dict[str, object]], payload["providers"])
    if not providers:
        out.write("No Git Providers configured.\n")
        return
    for item in providers:
        name = str(item["provider"])
        head = str(item["upstream_head"])
        if not item["update_available"]:
            out.write(f"  ok      {name:20} {head[:12]} (up to date)\n")
            continue
        rem = item.get("remaining_soak_seconds")
        note = ""
        if isinstance(rem, int):
            note = " (soak ready)" if rem == 0 else f" (soaking: {_format_seconds(rem)} left)"
        out.write(f"  update  {name:20} -> {head[:12]}{note}\n")
        out.write(f"          run: agent-loadout prepare {name} --revision {head}\n")


def _print_prepared_payload(payload: dict[str, object], out: TextIO) -> None:
    prep_id = str(payload["preparation_id"])
    skills = cast(list[dict[str, object]], payload["skills"])
    changed = [item for item in skills if item["status"] != "unchanged"]
    unchanged = len(skills) - len(changed)
    out.write(
        f"Prepared {payload['provider']} [{prep_id[:12]}]: "
        f"{len(changed)} new/changed, {unchanged} unchanged\n"
    )
    for item in changed:
        out.write(
            f"  [{item['status']:7}] {item['name']} ({item['path']}) "
            f"[{str(item['tree_sha256'])[:12]}]\n"
        )
    rem = payload.get("remaining_soak_seconds")
    if isinstance(rem, int) and rem > 0:
        out.write(f"  soak: {_format_seconds(rem)} remaining before approval\n")
    out.write(f"Preparation ID: {prep_id}\n")


def _print_saved_plan(payload: dict[str, object], out: TextIO) -> None:
    plan_id = str(payload["plan_id"])
    gen = str(payload["target_generation_id"])[:12]
    if payload["is_noop"]:
        out.write(f"Plan {plan_id[:12]} ({payload['intent']}): no changes (generation {gen})\n")
        return
    out.write(f"Saved {payload['intent']} plan {plan_id[:12]} -> generation {gen}\n")
    for name in cast(list[str], payload["added_skills"]):
        out.write(f"  + {name}\n")
    for name in cast(list[str], payload["removed_skills"]):
        out.write(f"  - {name}\n")
    for name in cast(list[str], payload["changed_skills"]):
        out.write(f"  ~ {name}\n")
    if payload["bindings_changed"]:
        out.write("  ~ harness bindings updated\n")
    out.write(f"Apply with: agent-loadout apply --plan {plan_id} --confirm {plan_id}\n")


def _print_prune(payload: dict[str, object], out: TextIO) -> None:
    if payload["kind"] == "prune_preview":
        gens = cast(list[str], payload["generations"])
        pubs = cast(list[str], payload.get("publications", []))
        preps = cast(list[str], payload["preparations"])
        staging = cast(list[str], payload["staging"])
        total = len(gens) + len(pubs) + len(preps) + len(staging)
        if total == 0:
            out.write("Nothing to prune.\n")
            return
        out.write(
            f"Would prune {len(gens)} generation(s), {len(pubs)} publication(s), "
            f"{len(preps)} preparation(s), {len(staging)} staging dir(s). "
            "Re-run with --confirm to delete.\n"
        )
        return
    gens = cast(list[str], payload["removed_generations"])
    pubs = cast(list[str], payload.get("removed_publications", []))
    preps = cast(list[str], payload["removed_preparations"])
    staging = cast(list[str], payload["removed_staging"])
    out.write(
        f"Pruned {len(gens)} generation(s), {len(pubs)} publication(s), "
        f"{len(preps)} preparation(s), {len(staging)} staging dir(s).\n"
    )


def _format_seconds(total: int) -> str:
    days, rem = divmod(max(total, 0), 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds or not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)
