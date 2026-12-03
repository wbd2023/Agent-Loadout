"""Interactive-first and saved-ID CLI for Agent Loadout."""

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import TextIO, assert_never

from .core.config import encode_desired, parse_desired, parse_locations
from .core.errors import ErrorCode, LoadoutError
from .core.model import (
    DesiredPolicy,
    DirectoryPolicy,
    GitPolicy,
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
    load_publications,
    observed_current_generation,
    save_plan,
    summarize_plan,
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
    approve_preparation,
    load_preparation,
    prepare_directory,
    prepare_git,
    propose_desired,
    resolve_selection,
)
from .review.reviews import RevocationFact, append_revocation
from .sources.filesystem import read_bytes_no_follow
from .sources.locks import LockGuard, hold_locks

type PromptFn = Callable[[str], str]

_HEX_CHARS = frozenset("0123456789abcdef")

_UNKNOWN_COMMAND = "unknown command {command!a}"
_UNKNOWN_PROVIDER = "Provider is not configured in sources"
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

    outcome = _dispatch(args, paths, out, ask)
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


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-loadout",
        description="Manage a reviewed personal Skill Library and cross-Harness symlink Loadout.",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit canonical JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show active Generation, bindings, or pending Recovery")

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

    sub.add_parser("verify", help="audit active Generation hashes, views, links, and Reviews")

    prune = sub.add_parser("prune", help="delete unreferenced Generations, Preparations, staging")
    prune.add_argument("--keep", type=int, default=2, help="recent Publications to retain")
    prune.add_argument("--confirm", action="store_true", help="actually delete listed items")

    return parser


def _dispatch(
    args: argparse.Namespace,
    paths: ResolvedPaths,
    out: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
    cmd = args.command
    if cmd == "status":
        return _cmd_status(paths)
    if cmd == "prepare":
        return _cmd_prepare(paths, args.provider, args.revision, tuple(args.path))
    if cmd == "review":
        return _cmd_review(args, paths, out, prompt)
    if cmd == "revoke":
        return _cmd_revoke(paths, args.tree_sha256, args.reason)
    if cmd == "plan":
        return _cmd_plan(paths, args.plan_intent, getattr(args, "publication_id", None))
    if cmd == "apply":
        return _cmd_apply(paths, args.plan_id, args.confirm, args.as_json, out, prompt)
    if cmd == "rollback":
        return _cmd_rollback(paths, args.publication_id, args.as_json, out, prompt)
    if cmd == "recover":
        return _cmd_recover(paths, args.confirm)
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

    pubs = load_publications(paths)
    if isinstance(pubs, LoadoutError):
        return pubs
    current = observed_current_generation(paths)
    if isinstance(current, LoadoutError):
        return current
    if not pubs:
        return {
            "state": "uninitialized",
            "current_generation_id": current,
            "pending_soaks": pending_soaks,
        }

    latest = pubs[-1]
    return {
        "state": "active" if current == latest.generation_id else "drifted",
        "publication_id": latest.publication_id,
        "generation_id": latest.generation_id,
        "current_generation_id": current,
        "binding_count": len(latest.bindings),
        "publication_count": len(pubs),
        "pending_soaks": pending_soaks,
    }


def _cmd_prepare(
    paths: ResolvedPaths,
    provider: str,
    revision: str | None,
    explicit_paths: tuple[str, ...],
) -> dict[str, object] | LoadoutError:
    config = _load_config(paths)
    if isinstance(config, LoadoutError):
        return config
    desired, locations = config

    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        prep = _prepare_provider(guard, desired, locations, provider, revision, explicit_paths)
        if isinstance(prep, LoadoutError):
            return prep

    return _preparation_payload(prep, paths=paths, desired=desired)


def _cmd_review(
    args: argparse.Namespace, paths: ResolvedPaths, out: TextIO, prompt: PromptFn
) -> dict[str, object] | LoadoutError:
    config = _load_config(paths)
    if isinstance(config, LoadoutError):
        return config
    desired, locations = config

    is_prep_id = len(args.target) == 64 and all(ch in _HEX_CHARS for ch in args.target)

    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        if is_prep_id:
            return _review_saved_preparation(guard, desired, locations, args)
        return _review_provider_interactive(guard, desired, locations, args, out, prompt)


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
    guard: LockGuard,
    desired: DesiredPolicy,
    locations: MachineBindings,
    args: argparse.Namespace,
    out: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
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
    if args.propose:
        return _propose_payload(desired, prep, selectors)

    if args.approve is None and not args.as_json:
        _print_preparation(prep, out)
        answer = prompt("Approve all shown Skills? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            return {"kind": "declined", "preparation_id": prep.preparation_id}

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

    if not as_json:
        _print_plan_summary(paths, plan, out)
    answer = prompt("Apply this Plan? [y/N] ").strip().lower()
    if answer not in ("y", "yes"):
        return {"kind": "declined", "plan_id": plan.plan_id}

    return _execute_under_lock(paths, plan)


def _cmd_rollback(
    paths: ResolvedPaths,
    pub_id: str | None,
    as_json: bool,
    out: TextIO,
    prompt: PromptFn,
) -> dict[str, object] | LoadoutError:
    plan = build_rollback_plan(paths, target_publication_id=pub_id)
    if isinstance(plan, LoadoutError):
        return plan

    if not as_json:
        _print_plan_summary(paths, plan, out)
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


def _cmd_recover(paths: ResolvedPaths, confirm: str | None) -> dict[str, object] | LoadoutError:
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        result = recover_interrupted(guard, confirm_attempt_id=confirm)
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


def _cmd_prune(
    paths: ResolvedPaths, keep: int, confirm: bool
) -> dict[str, object] | LoadoutError:
    prune = plan_prune(paths, keep_recent=keep)
    if isinstance(prune, LoadoutError):
        return prune
    assert isinstance(prune, PrunePlan)

    if not confirm:
        return {
            "kind": "prune_preview",
            "generations": [str(p) for p in prune.generations],
            "preparations": [str(p) for p in prune.preparations],
            "staging": [str(p) for p in prune.staging],
        }

    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard
        result = apply_prune(guard, prune)
        if isinstance(result, LoadoutError):
            return result
    assert isinstance(result, PruneResult)
    return {
        "kind": "pruned",
        "removed_generations": [str(p) for p in result.removed_generations],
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
        for obs in ledger.observations.values():
            if obs.repository != policy.repository:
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

    payload: dict[str, object] = {
        "kind": "prepared",
        "preparation_id": prep.preparation_id,
        "provider": prep.provider,
        "source": source_obj,
        "skills": [
            {
                "name": skill.subject.name,
                "path": skill.path,
                "tree_sha256": skill.subject.tree.sha256,
                "changed_files": [change.path for change in skill.changes],
            }
            for skill in prep.skills
        ],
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
    summary = summarize_plan(paths, plan)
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


def _emit_error(
    command: str, error: LoadoutError, as_json: bool, out: TextIO, err: TextIO
) -> int:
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


def _print_preparation(prep: Preparation, out: TextIO) -> None:
    out.write(f"Preparation {prep.preparation_id[:12]} ({prep.provider}):\n")
    for skill in prep.skills:
        out.write(f"  - {skill.subject.name} ({skill.path}) [{skill.subject.tree.sha256[:12]}]\n")
        for change in skill.changes:
            if change.text_diff:
                out.write(change.text_diff)
            else:
                out.write(f"    [{change.kind}] {change.path}\n")


def _print_plan_summary(paths: ResolvedPaths, plan: Plan, out: TextIO) -> None:
    summary = summarize_plan(paths, plan)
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
    out.write(f"{command}: {json.dumps(payload, sort_keys=True)}\n")
