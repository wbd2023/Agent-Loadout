"""
JSON payload builders and human terminal formatters for the Agent Loadout CLI.
"""

import json
from collections.abc import Sequence
from datetime import timedelta
from typing import Literal, NotRequired, TextIO, TypedDict, assert_never

from ..core.config import encode_desired, parse_desired
from ..core.errors import LoadoutError
from ..core.model import (
    DesiredPolicy,
    DirectoryPolicy,
    DirectoryProvenance,
    GitPolicy,
    GitProvenance,
)
from ..core.paths import ResolvedPaths
from ..core.records import encode_canonical_json
from ..lifecycle.plans import Plan, PlanIntent, summarise_plan
from ..lifecycle.publications import observed_current
from ..lifecycle.publish import PublishResult
from ..lifecycle.recovery import RecoveryResult
from ..review.observations import load_observations, remaining_soak
from ..review.preparations import (
    ApprovalResult,
    DirectoryPreparationSource,
    GitPreparationSource,
    Preparation,
    PreparedSkill,
    propose_desired,
    resolve_selection,
)


class PendingSoakItem(TypedDict):
    """
    One Git commit currently awaiting minimum soak completion.
    """

    provider: str
    repository: str
    revision: str
    first_observed_at: str
    remaining_seconds: int


class RecoveryRequiredStatusPayload(TypedDict):
    """
    Status payload when an interrupted Attempt journal blocks ordinary commands.
    """

    state: Literal["recovery_required"]
    attempt_id: str
    plan_id: str
    target_generation_id: str


class DetachedStatusPayload(TypedDict):
    """
    Status payload after abandoning recovery of a revoked predecessor.
    """

    state: Literal["detached", "drifted"]
    detached_after: str | None
    current_publication_id: str | None
    current_generation_id: str | None
    publication_count: int
    pending_soaks: list[PendingSoakItem]


class UninitialisedStatusPayload(TypedDict):
    """
    Status payload before any Publication has been applied.
    """

    state: Literal["uninitialised"]
    current_publication_id: str | None
    current_generation_id: str | None
    pending_soaks: list[PendingSoakItem]


class ActiveStatusPayload(TypedDict):
    """
    Status payload when a Publication history exists and is not detached.
    """

    state: Literal["active", "drifted"]
    publication_id: str
    generation_id: str
    current_publication_id: str | None
    current_generation_id: str | None
    binding_count: int
    publication_count: int
    pending_soaks: list[PendingSoakItem]


type StatusPayload = (
    RecoveryRequiredStatusPayload
    | DetachedStatusPayload
    | UninitialisedStatusPayload
    | ActiveStatusPayload
)


class CheckedProviderItem(TypedDict):
    """
    Upstream HEAD comparison for one configured Git Provider.
    """

    provider: str
    repository: str
    pinned_revisions: list[str]
    upstream_head: str
    update_available: bool
    observed_at: str | None
    remaining_soak_seconds: int | None


class CheckedPayload(TypedDict):
    """
    Payload for `agent-loadout check`.
    """

    kind: Literal["checked"]
    providers: list[CheckedProviderItem]


class PreparedSkillItem(TypedDict):
    """
    Summary of one candidate Skill inside a Preparation.
    """

    name: str
    path: str
    status: str
    provenance: str
    tree_sha256: str
    changed_files: list[str]
    previous_provenance: NotRequired[str]


class PreparedPayload(TypedDict):
    """
    Payload for `agent-loadout prepare`.
    """

    kind: Literal["prepared"]
    preparation_id: str
    provider: str
    source: dict[str, str]
    skills: list[PreparedSkillItem]
    remaining_soak_seconds: NotRequired[int]


class EmptyPreparationPayload(TypedDict):
    """
    Payload when a Preparation finds no candidate Skills.
    """

    kind: Literal["empty"]
    preparation_id: str
    skills: list[PreparedSkillItem]


class ApprovalItem(TypedDict):
    """
    Recorded approval ID for one approved Skill.
    """

    skill: str
    approval_id: str


class ApprovedPayload(TypedDict):
    """
    Payload for confirmed Skill approvals in `agent-loadout review`.
    """

    kind: Literal["approved"]
    preparation_id: str
    wrote_desired: bool
    approvals: list[ApprovalItem]
    desired: dict[str, object]


class ProposedPayload(TypedDict):
    """
    Payload for read-only `agent-loadout review --propose`.
    """

    kind: Literal["proposed"]
    preparation_id: str
    desired: dict[str, object]


class RevokedPayload(TypedDict):
    """
    Payload for `agent-loadout revoke`.
    """

    kind: Literal["revoked"]
    revocation_id: str
    tree_sha256: str
    reason: str


class SavedPlanPayload(TypedDict):
    """
    Payload for `agent-loadout plan`.
    """

    kind: Literal["saved_plan"]
    plan_id: str
    intent: PlanIntent
    target_generation_id: str
    added_skills: list[str]
    removed_skills: list[str]
    changed_skills: list[str]
    bindings_changed: bool
    loadout_changed: bool
    is_noop: bool


class PublishedPayload(TypedDict):
    """
    Payload for `agent-loadout apply` and `agent-loadout rollback`.
    """

    kind: Literal["published"]
    attempt_id: str
    plan_id: str
    publication_id: str
    generation_id: str
    reused_generation: bool


class RecoveredPayload(TypedDict):
    """
    Payload for `agent-loadout recover`.
    """

    kind: Literal["recovered_committed", "recovered_restored", "recovered_abandoned"]
    attempt_id: str
    generation_id: str | None


class VerifiedPayload(TypedDict):
    """
    Payload for `agent-loadout verify`.
    """

    kind: Literal["verified"]
    publication_id: str
    generation_id: str
    skill_count: int
    binding_count: int


class PrunePreviewPayload(TypedDict):
    """
    Dry-run preview payload for `agent-loadout prune`.
    """

    kind: Literal["prune_preview"]
    generations: list[str]
    publications: list[str]
    preparations: list[str]
    staging: list[str]


class PrunedPayload(TypedDict):
    """
    Confirmed deletion payload for `agent-loadout prune --confirm`.
    """

    kind: Literal["pruned"]
    removed_generations: list[str]
    removed_publications: list[str]
    removed_preparations: list[str]
    removed_staging: list[str]


class NoOpPayload(TypedDict):
    """
    Payload when `agent-loadout apply` finds no changes to publish.
    """

    kind: Literal["no_op"]
    generation_id: str


class DeclinedPayload(TypedDict):
    """
    Payload when the operator declines an interactive confirmation prompt.
    """

    kind: Literal["declined"]
    preparation_id: NotRequired[str]
    plan_id: NotRequired[str]


type CommandPayload = (
    StatusPayload
    | CheckedPayload
    | PreparedPayload
    | EmptyPreparationPayload
    | ApprovedPayload
    | ProposedPayload
    | RevokedPayload
    | SavedPlanPayload
    | PublishedPayload
    | RecoveredPayload
    | VerifiedPayload
    | PrunePreviewPayload
    | PrunedPayload
    | NoOpPayload
    | DeclinedPayload
)


def propose_payload(
    desired: DesiredPolicy,
    prep: Preparation,
    selectors: Sequence[str],
    *,
    expose: str | None = None,
) -> ProposedPayload | LoadoutError:
    """
    Build the read-only --propose payload for selected Skills in a Preparation.
    """
    chosen = resolve_selection(prep, selectors)
    if isinstance(chosen, LoadoutError):
        return chosen

    proposed = propose_desired(desired, [item.subject for item in chosen], expose=expose)
    if isinstance(proposed, LoadoutError):
        return proposed

    return {
        "kind": "proposed",
        "preparation_id": prep.preparation_id,
        "desired": json.loads(encode_desired(proposed)),
    }


def preparation_payload(
    prep: Preparation, *, paths: ResolvedPaths, desired: DesiredPolicy
) -> PreparedPayload:
    """
    Build the canonical payload for `agent-loadout prepare`.
    """
    source_obj: dict[str, str]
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

    observed = observed_current(paths)
    installed_names: set[str] = set()
    if observed is not None and not isinstance(observed, LoadoutError):
        lib_dir = paths.generations_dir / observed.generation_id / "library"
        if lib_dir.is_dir():
            installed_names = {entry.name for entry in lib_dir.iterdir()}

    skills_list: list[PreparedSkillItem] = []
    for skill in prep.skills:
        status, old_prov, new_prov = _classify_prepared_skill(skill, desired, installed_names)
        entry_payload: PreparedSkillItem = {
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

    payload: PreparedPayload = {
        "kind": "prepared",
        "preparation_id": prep.preparation_id,
        "provider": prep.provider,
        "source": source_obj,
        "skills": skills_list,
    }
    if soak_remaining is not None:
        payload["remaining_soak_seconds"] = soak_remaining

    return payload


def approval_payload(result: ApprovalResult) -> ApprovedPayload:
    """
    Build the canonical payload for `agent-loadout review` approval.
    """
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


def plan_payload(paths: ResolvedPaths, plan: Plan) -> SavedPlanPayload:
    """
    Build the canonical payload for `agent-loadout plan`.
    """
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
        "loadout_changed": summary.loadout_changed,
        "is_noop": summary.is_noop,
    }


def publish_payload(result: PublishResult) -> PublishedPayload:
    """
    Build the canonical payload for `agent-loadout apply` / `rollback`.
    """
    return {
        "kind": "published",
        "attempt_id": result.attempt_id,
        "plan_id": result.plan_id,
        "publication_id": result.publication.publication_id,
        "generation_id": result.publication.generation_id,
        "reused_generation": result.reused_generation,
    }


def recovery_payload(result: RecoveryResult) -> RecoveredPayload:
    """
    Build the canonical payload for `agent-loadout recover`.
    """
    kind: Literal["recovered_committed", "recovered_restored", "recovered_abandoned"]
    if result.outcome == "committed":
        kind = "recovered_committed"
    elif result.outcome == "restored":
        kind = "recovered_restored"
    else:
        kind = "recovered_abandoned"

    return {
        "kind": kind,
        "attempt_id": result.attempt_id,
        "generation_id": result.generation_id,
    }


def emit_error(command: str, error: LoadoutError, as_json: bool, out: TextIO, err: TextIO) -> int:
    """
    Emit a structured LoadoutError in JSON or terminal format and return exit status 1.
    """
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


def print_review_subjects(
    prep: Preparation,
    chosen: Sequence[PreparedSkill],
    desired: DesiredPolicy,
    out: TextIO,
) -> None:
    """
    Print every selected Skill subject (including provenance-only relocations) and its diffs.
    """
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


def print_plan_summary(paths: ResolvedPaths, plan: Plan, out: TextIO) -> None:
    """
    Print a concise diff summary for an interactive Plan or Rollback confirmation.
    """
    summary = summarise_plan(paths, plan)
    out.write(f"Plan {plan.plan_id[:12]} ({plan.intent}) -> {plan.target_generation_id[:12]}\n")
    for name in summary.added_skills:
        out.write(f"  + {name}\n")
    for name in summary.removed_skills:
        out.write(f"  - {name}\n")
    for name in summary.changed_skills:
        out.write(f"  ~ {name}\n")
    if summary.loadout_changed:
        out.write("  ~ loadout exposure updated\n")
    if summary.bindings_changed:
        out.write("  ~ harness bindings updated\n")


def print_human(command: str, payload: CommandPayload, out: TextIO) -> None:
    """
    Render any successful CLI payload for interactive terminal reading.
    """
    if "state" in payload:
        _print_status(payload, out)
        return

    if payload["kind"] == "checked":
        _print_check(payload, out)
    elif payload["kind"] == "prepared":
        _print_prepared_payload(payload, out)
    elif payload["kind"] == "verified":
        gen = payload["generation_id"][:12]
        out.write(
            f"Verified generation {gen} "
            f"({payload['skill_count']} skills, {payload['binding_count']} bindings)\n"
        )
    elif payload["kind"] == "approved":
        approvals = payload["approvals"]
        names = ", ".join(item["skill"] for item in approvals)
        suffix = " (updated desired.json)" if payload["wrote_desired"] else ""
        out.write(f"Approved {len(approvals)} skill(s): {names}{suffix}\n")
        if payload["wrote_desired"]:
            unexposed = _unexposed_approved_skills(payload["desired"], approvals)
            if unexposed:
                listed = ", ".join(unexposed)
                out.write(
                    f"Note: {listed} not exposed in loadout yet "
                    "(use --expose shared or edit desired.json).\n"
                )
    elif payload["kind"] == "saved_plan":
        _print_saved_plan(payload, out)
    elif payload["kind"] == "published":
        gen = payload["generation_id"][:12]
        pub = payload["publication_id"][:12]
        reused = " (reused)" if payload["reused_generation"] else ""
        out.write(f"Published generation {gen}{reused} [publication {pub}]\n")
    elif payload["kind"] == "revoked":
        sha = payload["tree_sha256"][:12]
        out.write(f"Revoked tree {sha} ({payload['reason']})\n")
    elif payload["kind"] == "prune_preview":
        _print_prune_preview(payload, out)
    elif payload["kind"] == "pruned":
        _print_pruned(payload, out)
    elif payload["kind"] == "no_op":
        out.write(f"Already up to date (generation {payload['generation_id'][:12]})\n")
    elif payload["kind"] == "declined":
        out.write("Aborted.\n")
    elif payload["kind"] == "proposed":
        out.write(json.dumps(payload["desired"], indent=2, sort_keys=True) + "\n")
    elif payload["kind"] == "empty":
        out.write(f"{command}: no candidate skills found\n")
    else:
        _print_recovered(payload, out)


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


def _unexposed_approved_skills(
    desired: dict[str, object], approvals: list[ApprovalItem]
) -> list[str]:
    parsed = parse_desired(encode_canonical_json(desired))
    if isinstance(parsed, LoadoutError):
        return []

    exposed = set(parsed.loadout.shared)
    for members in parsed.loadout.additions.values():
        exposed.update(members)

    return [item["skill"] for item in approvals if item["skill"] not in exposed]


def _print_status(payload: StatusPayload, out: TextIO) -> None:
    if payload["state"] == "recovery_required":
        out.write(
            f"Recovery required: attempt {payload['attempt_id'][:12]} "
            f"(target {payload['target_generation_id'][:12]})\n"
        )
        out.write("Run `agent-loadout recover` to finish or restore cleanly.\n")
        return

    if payload["state"] == "uninitialised":
        out.write("Status: uninitialised (no Publication applied yet)\n")
    elif "detached_after" in payload:
        if payload["state"] == "detached":
            out.write(
                "Status: detached (revoked Recovery abandoned; edit desired.json and apply)\n"
            )
        else:
            out.write("Status: drifted (detached history with unexpected current pointer)\n")
    else:
        gen = payload["generation_id"][:12]
        pub = payload["publication_id"][:12]
        out.write(
            f"Status: {payload['state']} | generation {gen} | publication {pub} "
            f"({payload['binding_count']} bindings, {payload['publication_count']} publications)\n"
        )

    pending = payload["pending_soaks"]
    if pending:
        out.write("Pending Git soaks:\n")
        for item in pending:
            rem = _format_seconds(item["remaining_seconds"])
            out.write(
                f"  - {item['provider']} @ {item['revision'][:12]} "
                f"({rem} remaining, first observed {item['first_observed_at']})\n"
            )


def _print_check(payload: CheckedPayload, out: TextIO) -> None:
    providers = payload["providers"]
    if not providers:
        out.write("No Git Providers configured.\n")
        return

    for item in providers:
        name = item["provider"]
        head = item["upstream_head"]
        if not item["update_available"]:
            out.write(f"  ok      {name:20} {head[:12]} (up to date)\n")
            continue

        rem = item["remaining_soak_seconds"]
        note = ""
        if rem is not None:
            note = " (soak ready)" if rem == 0 else f" (soaking: {_format_seconds(rem)} left)"
        out.write(f"  update  {name:20} -> {head[:12]}{note}\n")
        out.write(f"          run: agent-loadout prepare {name} --revision {head}\n")


def _print_prepared_payload(payload: PreparedPayload, out: TextIO) -> None:
    prep_id = payload["preparation_id"]
    skills = payload["skills"]
    changed = [item for item in skills if item["status"] != "unchanged"]
    unchanged = len(skills) - len(changed)
    out.write(
        f"Prepared {payload['provider']} [{prep_id[:12]}]: "
        f"{len(changed)} new/changed, {unchanged} unchanged\n"
    )
    for item in changed:
        prev_prov = item.get("previous_provenance")
        prov_text = f"{prev_prov} -> {item['provenance']}" if prev_prov else item["path"]
        out.write(
            f"  [{item['status']:7}] {item['name']} ({prov_text}) [{item['tree_sha256'][:12]}]\n"
        )

    rem = payload.get("remaining_soak_seconds")
    if rem is not None and rem > 0:
        out.write(f"  soak: {_format_seconds(rem)} remaining before approval\n")
    out.write(f"Preparation ID: {prep_id}\n")
    if changed:
        out.write(
            f"Review with: agent-loadout review {prep_id} "
            f"--approve <skill> --confirm {prep_id} --write-desired\n"
        )


def _print_saved_plan(payload: SavedPlanPayload, out: TextIO) -> None:
    plan_id = payload["plan_id"]
    gen = payload["target_generation_id"][:12]
    if payload["is_noop"]:
        out.write(f"Plan {plan_id[:12]} ({payload['intent']}): no changes (generation {gen})\n")
        return

    out.write(f"Saved {payload['intent']} plan {plan_id[:12]} -> generation {gen}\n")
    for name in payload["added_skills"]:
        out.write(f"  + {name}\n")
    for name in payload["removed_skills"]:
        out.write(f"  - {name}\n")
    for name in payload["changed_skills"]:
        out.write(f"  ~ {name}\n")
    if payload["loadout_changed"]:
        out.write("  ~ loadout exposure updated\n")
    if payload["bindings_changed"]:
        out.write("  ~ harness bindings updated\n")
    out.write(f"Apply with: agent-loadout apply --plan {plan_id} --confirm {plan_id}\n")


def _print_recovered(payload: RecoveredPayload, out: TextIO) -> None:
    action = payload["kind"].removeprefix("recovered_")
    gen = payload["generation_id"]
    target = "none" if gen is None else gen[:12]
    out.write(f"Recovered attempt {payload['attempt_id'][:12]}: {action} ({target})\n")


def _print_prune_preview(payload: PrunePreviewPayload, out: TextIO) -> None:
    gens = payload["generations"]
    pubs = payload["publications"]
    preps = payload["preparations"]
    staging = payload["staging"]
    if not (gens or pubs or preps or staging):
        out.write("Nothing to prune.\n")
        return

    out.write(
        f"Would prune {len(gens)} generation(s), {len(pubs)} publication(s), "
        f"{len(preps)} preparation(s), {len(staging)} staging dir(s). "
        "Re-run with --confirm to delete.\n"
    )


def _print_pruned(payload: PrunedPayload, out: TextIO) -> None:
    gens = payload["removed_generations"]
    pubs = payload["removed_publications"]
    preps = payload["removed_preparations"]
    staging = payload["removed_staging"]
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
