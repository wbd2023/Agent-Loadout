"""
Interactive-first and saved-ID CLI for Agent Loadout.
"""

import argparse
import importlib.metadata
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TextIO, assert_never

from ..core.config import desired_document, parse_desired, parse_locations
from ..core.errors import ErrorCode, LoadoutError
from ..core.integrity import TREE_HASH_VERSION
from ..core.model import (
    DesiredPolicy,
    DirectoryPolicy,
    GitPolicy,
    MachineBindings,
    TreeIdentity,
)
from ..core.paths import ResolvedPaths, resolve_paths
from ..core.records import encode_canonical_json, format_utc
from ..lifecycle.generations import verify_generation
from ..lifecycle.harnesses import (
    AttachResult,
    DetachResult,
    attach_project_group,
    detach_project_group,
    lower_bindings,
    verify_links,
)
from ..lifecycle.plans import (
    Plan,
    build_publish_plan,
    build_rollback_plan,
    load_plan,
    save_plan,
    summarise_plan,
)
from ..lifecycle.publications import (
    load_publication_history,
    observed_current,
    publication_baseline,
)
from ..lifecycle.publish import (
    execute_plan,
    find_in_progress_journal,
    require_no_in_progress_journal,
)
from ..lifecycle.recovery import (
    PrunePlan,
    PruneResult,
    VerificationReport,
    apply_prune,
    plan_prune,
    recover_interrupted,
    verify_installation,
)
from ..review.observations import load_observations, remaining_soak
from ..review.preparations import (
    GitPreparationSource,
    Preparation,
    PreparedSkill,
    SkillComparison,
    approve_preparation,
    compare_skills,
    load_preparation,
    prepare_directory,
    prepare_git,
    propose_desired,
    resolve_selection,
)
from ..review.reviews import RevocationFact, append_revocation
from ..review.updates import compare_upstream
from ..sources.git import inspect_upstream, resolve_remote_head
from ..storage.filesystem import read_bytes_no_follow
from ..storage.locks import LockGuard, check_installation_pairing, hold_locks
from .output import (
    AttachedPayload,
    CheckedPayload,
    CommandPayload,
    DetachedPayload,
    PendingSoakItem,
    PreparedPayload,
    ProposedPayload,
    PrunedPayload,
    PrunePreviewPayload,
    RevokedPayload,
    StatusPayload,
    VerifiedPayload,
    approval_payload,
    checked_provider,
    emit_error,
    plan_payload,
    preparation_payload,
    print_human,
    print_plan_summary,
    print_review_subjects,
    publish_payload,
    recovery_payload,
)

type PromptFn = Callable[[str], str]

_HEX_CHARS = frozenset("0123456789abcdef")
_FALLBACK_VERSION = "0.7.0"

_UNKNOWN_COMMAND = "unknown command {command!a}"
_UNKNOWN_PROVIDER = "Provider is not configured in sources"
_GIT_PROVIDER_REQUIRED = "expected a configured Git Provider"
_REVISION_FOR_DIRECTORY = "--revision is only valid for Git Providers"
_REVISION_REQUIRED_FOR_GIT = "Git Provider requires --revision <40-hex commit>"
_CONFIRM_PREPARATION_REQUIRED = "non-interactive review requires --confirm <exact preparation_id>"
_CONFIRM_PLAN_REQUIRED = "applying a saved Plan requires --confirm <exact plan_id>"
_POLICY_CHANGED = "selected Library, Loadout or bindings changed since planning"
_INVALID_TREE_HASH = "expected 64-character lowercase hex"
_REVOCATION_REASON_REQUIRED = "revocation reason is required"
_EXPOSE_REQUIRES_WRITE = "--expose requires --write-desired or --propose"


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    prompt: PromptFn | None = None,
) -> int:
    """
    Parse CLI arguments, dispatch the command, and return an exit status.
    """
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
        return emit_error(args.command or "cli", paths, args.as_json, out, err)

    outcome = _dispatch(args, paths, out, err, ask)
    if isinstance(outcome, LoadoutError):
        return emit_error(args.command, outcome, args.as_json, out, err)

    if args.as_json:
        envelope = {"output_version": 1, "command": args.command, "result": outcome}
        out.write(encode_canonical_json(envelope).decode("utf-8") + "\n")
    else:
        print_human(args.command, outcome, out)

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
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="emit canonical JSON",
    )

    parser = argparse.ArgumentParser(
        prog="agent-loadout",
        description="Manage a reviewed personal Skill Library and cross-Harness symlink Loadout.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_package_version()}")
    parser.add_argument(
        "--json", dest="as_json", action="store_true", default=False, help="emit canonical JSON"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "status", parents=[common], help="show active Generation, bindings, or pending Recovery"
    )

    chk = sub.add_parser(
        "check", parents=[common], help="compare selected Git Skills with upstream HEAD"
    )
    chk.add_argument("provider", nargs="?", default=None, help="specific Git Provider name")
    chk.add_argument(
        "--fetch",
        action="store_true",
        help="inspect uncached HEAD in a temporary mirror without starting soak",
    )

    prep = sub.add_parser(
        "prepare", parents=[common], help="snapshot candidate Skills and save a Preparation ID"
    )
    prep.add_argument("provider", help="configured Directory or Git Provider name")
    prep.add_argument("--revision", default=None, help="40-hex commit SHA for Git Providers")
    prep.add_argument("--path", action="append", default=[], help="explicit relative Skill path")

    rev = sub.add_parser(
        "review", parents=[common], help="inspect diffs and approve candidate Skills"
    )
    rev.add_argument("target", help="Provider name (interactive) or 64-hex Preparation ID")
    rev.add_argument("--revision", default=None, help="40-hex commit SHA for Git Providers")
    rev.add_argument("--path", action="append", default=[], help="explicit relative Skill path")
    rev.add_argument("--propose", action="store_true", help="print proposed desired.json only")
    rev.add_argument(
        "--approve",
        nargs="+",
        default=None,
        help="Skill names, paths, or explicit ./<path> selectors to approve",
    )
    rev.add_argument("--confirm", default=None, help="exact Preparation ID confirmation")
    rev.add_argument(
        "--write-desired",
        action="store_true",
        help="atomically write the proposed desired.json update (never publishes)",
    )
    rev.add_argument(
        "--expose",
        default=None,
        metavar="shared|GROUP|loadout.shared|additions/GROUP",
        help="use loadout.shared or additions/shared if a group is named shared",
    )

    revoke = sub.add_parser(
        "revoke", parents=[common], help="permanently revoke a versioned Skill tree hash"
    )
    revoke.add_argument("tree_sha256", help="64-character lowercase SHA-256 tree hash")
    revoke.add_argument("--reason", required=True, help="reason for permanent revocation")

    plan = sub.add_parser(
        "plan", parents=[common], help="compute and save an exact transition Plan"
    )
    plan_sub = plan.add_subparsers(dest="plan_intent")
    rb_plan = plan_sub.add_parser(
        "rollback", parents=[common], help="save an offline Rollback Plan"
    )
    rb_plan.add_argument("publication_id", nargs="?", default=None, help="target Publication ID")

    apply_cmd = sub.add_parser(
        "apply", parents=[common], help="publish desired state (interactive or saved Plan)"
    )
    apply_cmd.add_argument("--plan", dest="plan_id", default=None, help="saved 64-hex Plan ID")
    apply_cmd.add_argument("--confirm", default=None, help="exact Plan ID confirmation")

    rb = sub.add_parser(
        "rollback", parents=[common], help="interactively roll back to a retained Publication"
    )
    rb.add_argument("publication_id", nargs="?", default=None, help="target Publication ID")

    rec = sub.add_parser(
        "recover", parents=[common], help="idempotently resolve an interrupted Attempt"
    )
    rec.add_argument("--confirm", default=None, help="exact 32-hex Attempt ID confirmation")
    rec.add_argument(
        "--abandon-revoked",
        action="store_true",
        help="detach all managed links when the interrupted predecessor is revoked",
    )

    sub.add_parser(
        "verify", parents=[common], help="audit active Generation hashes, views, links, and Reviews"
    )

    prune = sub.add_parser(
        "prune", parents=[common], help="delete unreferenced Generations, Preparations, staging"
    )
    prune.add_argument("--keep", type=int, default=2, help="recent Publications to retain")
    prune.add_argument("--confirm", action="store_true", help="actually delete listed items")

    attach = sub.add_parser(
        "attach",
        parents=[common],
        help="attach an active Addition set symlink to a project directory",
    )
    attach.add_argument("group", help="published Addition set name")
    attach.add_argument(
        "project_dir", nargs="?", default=".", help="target project directory (default: '.')"
    )
    attach.add_argument(
        "--target",
        default=".agents/skills",
        help="relative symlink path inside the project (default: '.agents/skills')",
    )
    attach.add_argument(
        "--no-git-exclude",
        action="store_true",
        help="do not add the attached symlink path to .git/info/exclude",
    )

    detach = sub.add_parser(
        "detach",
        parents=[common],
        help="detach an Addition set symlink from a project directory",
    )
    detach.add_argument(
        "project_dir", nargs="?", default=".", help="target project directory (default: '.')"
    )
    detach.add_argument(
        "--target",
        default=".agents/skills",
        help="relative symlink path inside the project (default: '.agents/skills')",
    )
    detach.add_argument(
        "--no-git-exclude",
        action="store_true",
        help="do not remove the attached symlink path from .git/info/exclude",
    )

    return parser


def _dispatch(
    args: argparse.Namespace,
    paths: ResolvedPaths,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> CommandPayload | LoadoutError:
    cmd = args.command
    if cmd == "status":
        return _cmd_status(paths)
    if cmd == "check":
        return _cmd_check(paths, args.provider, fetch=args.fetch)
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
    if cmd == "attach":
        return _cmd_attach(
            paths,
            args.group,
            Path(args.project_dir),
            target_rel=args.target,
            update_git_exclude=not args.no_git_exclude,
        )
    if cmd == "detach":
        return _cmd_detach(
            paths,
            Path(args.project_dir),
            target_rel=args.target,
            update_git_exclude=not args.no_git_exclude,
        )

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


def _cmd_status(paths: ResolvedPaths) -> StatusPayload | LoadoutError:
    pairing_error = check_installation_pairing(paths)
    if pairing_error is not None:
        return pairing_error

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
    links = lower_bindings(latest.bindings, paths)
    if isinstance(links, LoadoutError):
        return links

    is_active = (
        verify_links(links) is None
        and observed is not None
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
    paths: ResolvedPaths, provider_filter: str | None, *, fetch: bool
) -> CheckedPayload | LoadoutError:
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
    checked: CheckedPayload = {"kind": "checked", "providers": []}
    for name, policy in targets:
        upstream_head = resolve_remote_head(policy.repository, diagnostic_path=f"sources.{name}")
        if isinstance(upstream_head, LoadoutError):
            return upstream_head

        inventory = inspect_upstream(
            paths, policy, upstream_head, fetch=fetch, diagnostic_path=f"sources.{name}"
        )
        if isinstance(inventory, LoadoutError):
            return inventory

        obs = ledger.get(policy.repository, upstream_head)
        rem_secs: int | None = None
        if obs is not None:
            rem = remaining_soak(
                ledger, policy.repository, upstream_head, policy.minimum_soak, now=now
            )
            if isinstance(rem, LoadoutError):
                return rem
            rem_secs = int(rem.total_seconds())

        checked["providers"].append(
            checked_provider(
                name,
                policy.repository,
                upstream_head,
                compare_upstream(policy, inventory),
                observed_at=None if obs is None else obs.first_observed_at,
                remaining_soak_seconds=rem_secs,
            )
        )

    return checked


def _cmd_prepare(
    paths: ResolvedPaths,
    provider: str,
    revision: str | None,
    explicit_paths: tuple[str, ...],
) -> CommandPayload | LoadoutError:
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

        return _preview_preparation(guard, prep, desired)


def _comparisons(
    guard: LockGuard, prep: Preparation, selected: Sequence[PreparedSkill]
) -> tuple[SkillComparison, ...] | LoadoutError:
    paths = guard.paths
    baseline = publication_baseline(paths)
    if isinstance(baseline, LoadoutError):
        return baseline

    _, generation_id, _ = baseline
    if generation_id is None:
        return compare_skills(paths, prep, selected, installed={}, library=None)

    directory = paths.generations_dir / generation_id
    installed = verify_generation(directory)
    if isinstance(installed, LoadoutError):
        return installed
    return compare_skills(
        paths, prep, selected, installed=installed.subjects, library=directory / "library"
    )


def _preview_preparation(
    guard: LockGuard, prep: Preparation, desired: DesiredPolicy, *, show_diff: bool = False
) -> PreparedPayload | LoadoutError:
    rows = _comparisons(guard, prep, prep.skills)
    if isinstance(rows, LoadoutError):
        return rows

    remaining = None
    if isinstance(prep.source, GitPreparationSource):
        policy = desired.providers.get(prep.provider)
        if isinstance(policy, GitPolicy):
            ledger = load_observations(guard.paths.observations_path)
            if isinstance(ledger, LoadoutError):
                return ledger
            duration = remaining_soak(
                ledger, prep.source.repository, prep.source.revision, policy.minimum_soak
            )
            if isinstance(duration, LoadoutError):
                return duration
            remaining = int(duration.total_seconds())

    return preparation_payload(prep, rows, remaining, show_diff=show_diff)


def _proposal(
    desired: DesiredPolicy,
    locations: MachineBindings,
    prep: Preparation,
    chosen: Sequence[PreparedSkill],
    expose: str | None,
) -> ProposedPayload | LoadoutError:
    proposed = propose_desired(desired, locations, [item.subject for item in chosen], expose=expose)
    if isinstance(proposed, LoadoutError):
        return proposed
    return {
        "kind": "proposed",
        "preparation_id": prep.preparation_id,
        "desired": desired_document(proposed),
    }


def _cmd_review(
    args: argparse.Namespace,
    paths: ResolvedPaths,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> CommandPayload | LoadoutError:
    if args.expose is not None and not (args.write_desired or args.propose):
        return LoadoutError(ErrorCode.INVALID_POLICY, "expose", _EXPOSE_REQUIRES_WRITE)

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
) -> CommandPayload | LoadoutError:
    if args.propose or not (args.approve or args.confirm or args.write_desired):
        prep = load_preparation(guard.paths, args.target)
        if isinstance(prep, LoadoutError):
            return prep

        if not args.propose:
            return _preview_preparation(guard, prep, desired, show_diff=True)

        selectors = args.approve or [f"./{skill.path}" for skill in prep.skills]
        chosen = resolve_selection(prep, selectors)
        if isinstance(chosen, LoadoutError):
            return chosen
        return _proposal(desired, locations, prep, chosen, args.expose)

    if args.confirm != args.target:
        return LoadoutError(ErrorCode.STALE_PLAN, "confirm", _CONFIRM_PREPARATION_REQUIRED)

    result = approve_preparation(
        guard,
        desired,
        locations,
        args.target,
        args.approve or [],
        write_desired=args.write_desired,
        expose=args.expose,
    )
    if isinstance(result, LoadoutError):
        return result

    return approval_payload(result)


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
) -> CommandPayload | LoadoutError:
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

        selectors = args.approve or [f"./{skill.path}" for skill in prep.skills]
        chosen = resolve_selection(prep, selectors)
        if isinstance(chosen, LoadoutError):
            return chosen

        if args.propose:
            return _proposal(desired, locations, prep, chosen, args.expose)

        rows = _comparisons(guard, prep, chosen)
        if isinstance(rows, LoadoutError):
            return rows

    exact_selectors = [f"./{item.path}" for item in chosen]
    print_review_subjects(prep, rows, err if args.as_json else out)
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
            exact_selectors,
            write_desired=args.write_desired,
            expose=args.expose,
        )
        if isinstance(result, LoadoutError):
            return result

    return approval_payload(result)


def _cmd_revoke(
    paths: ResolvedPaths, tree_sha256: str, reason: str
) -> RevokedPayload | LoadoutError:
    if len(tree_sha256) != 64 or not all(ch in _HEX_CHARS for ch in tree_sha256):
        return LoadoutError(ErrorCode.INVALID_RECORD, "tree_sha256", _INVALID_TREE_HASH)
    if not reason.strip():
        return LoadoutError(ErrorCode.INVALID_RECORD, "reason", _REVOCATION_REASON_REQUIRED)

    fact = RevocationFact(
        tree=TreeIdentity(version=TREE_HASH_VERSION, sha256=tree_sha256),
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
) -> CommandPayload | LoadoutError:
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

        summary = summarise_plan(paths, plan)
        if isinstance(summary, LoadoutError):
            return summary

        saved = save_plan(guard, plan)
        if isinstance(saved, LoadoutError):
            return saved

    return plan_payload(plan, summary)


def _cmd_apply(
    paths: ResolvedPaths,
    plan_id: str | None,
    confirm: str | None,
    as_json: bool,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> CommandPayload | LoadoutError:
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

    return _confirm_plan(paths, plan, err if as_json else out, prompt)


def _cmd_rollback(
    paths: ResolvedPaths,
    pub_id: str | None,
    as_json: bool,
    out: TextIO,
    err: TextIO,
    prompt: PromptFn,
) -> CommandPayload | LoadoutError:
    plan = build_rollback_plan(paths, target_publication_id=pub_id)
    if isinstance(plan, LoadoutError):
        return plan

    return _confirm_plan(paths, plan, err if as_json else out, prompt)


def _confirm_plan(
    paths: ResolvedPaths, plan: Plan, out: TextIO, prompt: PromptFn
) -> CommandPayload | LoadoutError:
    if plan.is_noop:
        return _execute_under_lock(paths, plan)

    summary = summarise_plan(paths, plan)
    if isinstance(summary, LoadoutError):
        return summary

    print_plan_summary(plan_payload(plan, summary), out)
    action = "Rollback" if plan.intent == "rollback" else "Plan"
    answer = prompt(f"Apply this {action}? [y/N] ").strip().lower()
    if answer not in ("y", "yes"):
        return {"kind": "declined", "plan_id": plan.plan_id}

    return _execute_under_lock(paths, plan)


def _execute_under_lock(paths: ResolvedPaths, plan: Plan) -> CommandPayload | LoadoutError:
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard

        if plan.intent == "publish":
            config = _load_config(paths)
            if isinstance(config, LoadoutError):
                return config
            if not plan.matches_policy(*config):
                return LoadoutError(ErrorCode.STALE_PLAN, str(paths.config_root), _POLICY_CHANGED)

        result = execute_plan(guard, plan)
        if isinstance(result, LoadoutError):
            return result
        if result is None:
            return {"kind": "no_op", "generation_id": plan.target_generation_id}

    return publish_payload(result)


def _cmd_recover(
    paths: ResolvedPaths, confirm: str | None, abandon_revoked: bool
) -> CommandPayload | LoadoutError:
    with hold_locks(paths) as guard:
        if isinstance(guard, LoadoutError):
            return guard

        result = recover_interrupted(
            guard, confirm_attempt_id=confirm, abandon_revoked=abandon_revoked
        )
        if isinstance(result, LoadoutError):
            return result

    return recovery_payload(result)


def _cmd_verify(paths: ResolvedPaths) -> VerifiedPayload | LoadoutError:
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
) -> PrunePreviewPayload | PrunedPayload | LoadoutError:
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


def _cmd_attach(
    paths: ResolvedPaths,
    group: str,
    project_dir: Path,
    *,
    target_rel: str,
    update_git_exclude: bool,
) -> AttachedPayload | LoadoutError:
    result = attach_project_group(
        paths,
        group,
        project_dir,
        target_rel=target_rel,
        update_git_exclude=update_git_exclude,
    )
    if isinstance(result, LoadoutError):
        return result
    assert isinstance(result, AttachResult)

    exclude_path = None if result.git_exclude_path is None else str(result.git_exclude_path)
    return {
        "kind": "attached",
        "group": result.group,
        "path": str(result.path),
        "target": result.target,
        "changed": result.changed,
        "git_exclude_path": exclude_path,
        "git_exclude_updated": result.git_exclude_updated,
    }


def _cmd_detach(
    paths: ResolvedPaths,
    project_dir: Path,
    *,
    target_rel: str,
    update_git_exclude: bool,
) -> DetachedPayload | LoadoutError:
    result = detach_project_group(
        paths,
        project_dir,
        target_rel=target_rel,
        update_git_exclude=update_git_exclude,
    )
    if isinstance(result, LoadoutError):
        return result
    assert isinstance(result, DetachResult)

    exclude_path = None if result.git_exclude_path is None else str(result.git_exclude_path)
    return {
        "kind": "detached",
        "group": result.group,
        "path": str(result.path),
        "removed": result.removed,
        "git_exclude_path": exclude_path,
        "git_exclude_updated": result.git_exclude_updated,
    }


def _collect_pending_soaks(paths: ResolvedPaths) -> list[PendingSoakItem]:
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

    pending: list[PendingSoakItem] = []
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
