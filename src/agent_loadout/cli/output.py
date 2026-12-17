"""
JSON payload builders and human terminal formatters for the Agent Loadout CLI.
"""

import json
from collections.abc import Sequence
from typing import Literal, NotRequired, TextIO, TypedDict, assert_never

from ..core.config import desired_document
from ..core.errors import LoadoutError
from ..core.integrity import canonical_mode
from ..core.model import DirectoryProvenance, GitProvenance, HarnessBinding, SkillSubject
from ..core.records import encode_canonical_json
from ..lifecycle.generations import view_relative_path
from ..lifecycle.plans import Plan, PlanIntent, PlanSummary
from ..lifecycle.publish import PublishResult
from ..lifecycle.recovery import RecoveryResult
from ..review.preparations import (
    ApprovalResult,
    DirectoryPreparationSource,
    GitPreparationSource,
    Preparation,
    SkillComparison,
)
from ..review.updates import UpdateReport, UpdateStatus
from ..sources.git import GitSkill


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


class UpstreamCandidate(TypedDict):
    name: str
    path: str
    tree_sha256: str


class CheckedSkillItem(TypedDict):
    name: str
    path: str
    revision: str
    tree_sha256: str
    status: UpdateStatus
    content_changed: bool | None
    upstream: UpstreamCandidate | None
    alternatives: list[UpstreamCandidate]
    retain_reason: str | None
    renamed_to: str | None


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
    skills: list[CheckedSkillItem]
    unselected: list[UpstreamCandidate] | None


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
    diff: NotRequired[list[str]]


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
    unexposed_skills: NotRequired[list[str]]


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


class BindingItem(TypedDict):
    path: str
    view: str


class Change[T](TypedDict):
    before: T | None
    after: T | None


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
    exposure_changes: dict[str, Change[tuple[str, ...]]]
    binding_changes: dict[str, Change[BindingItem]]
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


class AttachedPayload(TypedDict):
    """
    Payload for `agent-loadout attach`.
    """

    kind: Literal["attached"]
    group: str
    path: str
    target: str
    changed: bool
    git_exclude_path: str | None
    git_exclude_updated: bool


class DetachedPayload(TypedDict):
    """
    Payload for `agent-loadout detach`.
    """

    kind: Literal["detached"]
    group: str | None
    path: str
    removed: bool
    git_exclude_path: str | None
    git_exclude_updated: bool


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
    | AttachedPayload
    | DetachedPayload
)


def checked_provider(
    name: str,
    repository: str,
    head: str,
    report: UpdateReport,
    *,
    observed_at: str | None,
    remaining_soak_seconds: int | None,
) -> CheckedProviderItem:
    """
    Keep the v1 revision comparison independent of per-Skill content and operator intent.
    """
    pinned = sorted({row.entry.selection.revision for row in report.skills})
    skills: list[CheckedSkillItem] = []
    for row in report.skills:
        selection = row.entry.selection
        skills.append(
            {
                "name": row.name,
                "path": selection.path,
                "revision": selection.revision,
                "tree_sha256": row.entry.tree_sha256,
                "status": row.status,
                "content_changed": row.content_changed,
                "upstream": _candidate(row.upstream) if row.upstream is not None else None,
                "alternatives": [_candidate(item) for item in row.alternatives],
                "retain_reason": selection.retain_reason,
                "renamed_to": selection.renamed_to,
            }
        )

    return {
        "provider": name,
        "repository": repository,
        "pinned_revisions": pinned,
        "upstream_head": head,
        "update_available": pinned != [head],
        "observed_at": observed_at,
        "remaining_soak_seconds": remaining_soak_seconds,
        "skills": skills,
        "unselected": (
            None if report.unselected is None else [_candidate(item) for item in report.unselected]
        ),
    }


def preparation_payload(
    prep: Preparation,
    rows: Sequence[SkillComparison],
    soak_remaining: int | None,
    *,
    show_diff: bool,
) -> PreparedPayload:
    """
    Render a locked comparison snapshot without consulting live files.
    """
    source_obj: dict[str, str]
    match prep.source:
        case DirectoryPreparationSource(root=root):
            source_obj = {"kind": "directory", "root": root}
        case GitPreparationSource(repository=repository, revision=revision):
            source_obj = {"kind": "git", "repository": repository, "revision": revision}
        case _:
            assert_never(prep.source)

    skills_list: list[PreparedSkillItem] = []
    for row in rows:
        skill = row.candidate
        entry_payload: PreparedSkillItem = {
            "name": skill.subject.name,
            "path": skill.path,
            "status": row.status,
            "provenance": _format_provenance(skill.subject),
            "tree_sha256": skill.subject.tree.sha256,
            "changed_files": [change.path for change in row.changes],
        }
        if row.relocated and row.previous is not None:
            entry_payload["previous_provenance"] = _format_provenance(row.previous)
        if show_diff:
            entry_payload["diff"] = _render_changes(row)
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
    payload: ApprovedPayload = {
        "kind": "approved",
        "preparation_id": result.preparation_id,
        "wrote_desired": result.wrote_desired,
        "approvals": [
            {"skill": subject.name, "approval_id": approval_id}
            for subject, approval_id in result.approvals
        ],
        "desired": desired_document(result.proposed_desired),
    }
    if result.wrote_desired:
        unexposed = result.unexposed_skills
        if unexposed:
            payload["unexposed_skills"] = unexposed

    return payload


def plan_payload(plan: Plan, summary: PlanSummary) -> SavedPlanPayload:
    """
    Build the canonical payload for `agent-loadout plan`.
    """

    def binding_item(binding: HarnessBinding | None) -> BindingItem | None:
        if binding is None:
            return None
        return {"path": binding.path, "view": view_relative_path(binding.view)}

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
        "exposure_changes": {
            name: {"before": before, "after": after}
            for name, (before, after) in summary.exposure_changes.items()
        },
        "binding_changes": {
            name: {"before": binding_item(before), "after": binding_item(after)}
            for name, (before, after) in summary.binding_changes.items()
        },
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


def print_review_subjects(prep: Preparation, rows: Sequence[SkillComparison], out: TextIO) -> None:
    """
    Show all subjects being approved, including provenance-only changes.
    """
    out.write(
        f"Preparation {prep.preparation_id[:12]} ({prep.provider}): "
        f"{len(rows)} skill(s) selected for approval\n"
    )
    for row in rows:
        subject = row.candidate.subject
        origin = _format_provenance(subject)
        if row.relocated and row.previous is not None:
            origin = f"{_format_provenance(row.previous)} -> {origin}"
        out.write(f"  [{row.status}] {subject.name} | {origin} [{subject.tree.sha256[:12]}]\n")
        out.writelines(_render_changes(row))


def print_plan_summary(payload: SavedPlanPayload, out: TextIO, *, saved: bool = False) -> None:
    """
    Render the same explicit transition for saved Plans and interactive confirmation.
    """
    plan_id = payload["plan_id"]
    gen = payload["target_generation_id"][:12]
    if payload["is_noop"]:
        out.write(f"Plan {plan_id[:12]} ({payload['intent']}): no changes (generation {gen})\n")
        return

    prefix = "Saved plan" if saved else "Plan"
    out.write(f"{prefix} {plan_id[:12]} ({payload['intent']}) -> generation {gen}\n")
    for name in payload["added_skills"]:
        out.write(f"  + {name}\n")
    for name in payload["removed_skills"]:
        out.write(f"  - {name}\n")
    for name in payload["changed_skills"]:
        out.write(f"  ~ {name}\n")

    if payload["loadout_changed"]:
        out.write("  ~ loadout exposure updated\n")
    for group, exposure in payload["exposure_changes"].items():
        old = _members(exposure["before"])
        new = _members(exposure["after"])
        out.write(f"    {group}: {old} -> {new}\n")

    for name, binding in payload["binding_changes"].items():
        source = _binding_label(binding["before"])
        target = _binding_label(binding["after"])
        out.write(f"  ~ binding {name}: {source} -> {target}\n")

    if saved:
        out.write(f"Apply with: agent-loadout apply --plan {plan_id} --confirm {plan_id}\n")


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
        unexposed = payload.get("unexposed_skills")
        if unexposed:
            listed = ", ".join(unexposed)
            out.write(
                f"Note: {listed} not exposed in loadout yet "
                "(use --expose loadout.shared or edit desired.json).\n"
            )
    elif payload["kind"] == "saved_plan":
        print_plan_summary(payload, out, saved=True)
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
        out.write(
            json.dumps(payload["desired"], indent=2, sort_keys=False, ensure_ascii=False) + "\n"
        )
    elif payload["kind"] == "empty":
        out.write(f"{command}: no candidate skills found\n")
    elif payload["kind"] == "attached":
        state = "Attached" if payload["changed"] else "Already attached"
        out.write(f"{state} {payload['group']} -> {payload['path']}\n")
        if payload["git_exclude_updated"] and payload["git_exclude_path"] is not None:
            out.write(f"Updated git exclude: {payload['git_exclude_path']}\n")
    elif payload["kind"] == "detached":
        if payload["removed"]:
            group = payload["group"] or "addition"
            out.write(f"Detached {group} from {payload['path']}\n")
            if payload["git_exclude_updated"] and payload["git_exclude_path"] is not None:
                out.write(f"Updated git exclude: {payload['git_exclude_path']}\n")
        else:
            out.write(f"Nothing attached at {payload['path']}\n")
    else:
        _print_recovered(payload, out)


def _format_provenance(subject: SkillSubject) -> str:
    match subject.provenance:
        case DirectoryProvenance(root=root, path=path):
            text = f"{subject.provider}:{root!a} / {path!a}"
        case GitProvenance(repository=repo, revision=rev, path=path):
            text = f"{subject.provider}:{repo}@{rev}:{path}"
        case _:
            assert_never(subject.provenance)
    return text if text.isprintable() else ascii(text)


def _render_changes(row: SkillComparison) -> list[str]:
    rendered: list[str] = []
    for change in row.changes:
        before = change.before_mode
        after = change.after_mode
        old = "-" if before is None else f"{canonical_mode(before):04o}"
        new = "-" if after is None else f"{canonical_mode(after):04o}"
        if old != new or not change.text_diff:
            rendered.append(f"    [{change.kind}] {change.path!a} ({old} -> {new})\n")
        if change.text_diff:
            rendered.append(change.text_diff)
    return rendered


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


def _candidate(skill: GitSkill) -> UpstreamCandidate:
    return {"name": skill.name, "path": skill.path, "tree_sha256": skill.tree.sha256}


def _print_check(payload: CheckedPayload, out: TextIO) -> None:
    providers = payload["providers"]
    if not providers:
        out.write("No Git Providers configured.\n")
        return

    for item in providers:
        name = item["provider"]
        head = item["upstream_head"]
        rem = item["remaining_soak_seconds"]
        note = ""
        if rem is not None:
            note = " (soak ready)" if rem == 0 else f" (soaking: {_format_seconds(rem)} left)"
        pins = ", ".join(rev[:12] for rev in item["pinned_revisions"])
        if not pins:
            revision = "no selections"
        elif item["update_available"]:
            revision = f"revision differs; pinned: {pins}"
        else:
            revision = "at HEAD"
        out.write(f"{name} @ {head} ({revision}){note}\n")

        unchanged = 0
        for skill in item["skills"]:
            if (
                skill["status"] == "unchanged"
                and not skill["retain_reason"]
                and not skill["renamed_to"]
            ):
                unchanged += 1
                continue
            _print_skill_update(skill, out)

        if unchanged:
            out.write(f"  {unchanged} unchanged\n")
        if item["unselected"] is None:
            out.write(f"  HEAD not cached; inspect updates: agent-loadout check {name} --fetch\n")
        elif item["unselected"]:
            out.write(f"  Unselected: {', '.join(s['name'] for s in item['unselected'])}\n")
        elif not item["skills"]:
            out.write("  No Skills in the configured roots.\n")

        if any(
            s["status"] in ("changed", "moved", "renamed") and s["retain_reason"] is None
            for s in item["skills"]
        ):
            out.write(f"  Review updates: agent-loadout prepare {name} --revision {head}\n")


def _print_skill_update(skill: CheckedSkillItem, out: TextIO) -> None:
    status = skill["status"]
    target = skill["upstream"]
    detail = ""
    if target is not None:
        if status == "renamed":
            evidence = "declared" if skill["renamed_to"] == target["name"] else "same path"
            detail = f" -> {target['name']} ({evidence})"
        if target["path"] != skill["path"]:
            detail += f" {skill['path']!a} -> {target['path']!a}"
        if status in ("renamed", "moved") and skill["content_changed"]:
            detail += " (content changed)"
    elif status == "ambiguous":
        detail = ": " + ", ".join(f"{s['name']} at {s['path']!a}" for s in skill["alternatives"])

    if (
        skill["renamed_to"]
        and status != "not_inspected"
        and (target is None or skill["renamed_to"] != target["name"])
    ):
        detail += f" (unconfirmed successor: {skill['renamed_to']})"
    if skill["retain_reason"]:
        detail += f" [retained: {skill['retain_reason']!a}]"
    out.write(f"  {status:14} {skill['name']} @ {skill['revision'][:12]}{detail}\n")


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
        prov_text = item["provenance"]
        if prev_prov:
            prov_text = f"{prev_prov} -> {prov_text}"
        digest = item["tree_sha256"][:12]
        out.write(f"  [{item['status']:7}] {item['name']} ({prov_text}) [{digest}]\n")
        if "diff" in item:
            out.writelines(item["diff"])

    rem = payload.get("remaining_soak_seconds")
    if rem is not None and rem > 0:
        out.write(f"  soak: {_format_seconds(rem)} remaining before approval\n")
    out.write(f"Preparation ID: {prep_id}\n")
    if changed:
        out.write(
            f"Review with: agent-loadout review {prep_id} "
            f"--approve <skill> --confirm {prep_id} --write-desired\n"
        )


def _members(names: tuple[str, ...] | None) -> str:
    return "absent" if names is None else f"[{', '.join(names)}]"


def _binding_label(binding: BindingItem | None) -> str:
    return "absent" if binding is None else f"{binding['path']!a} ({binding['view']})"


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
