"""JSON payload builders and human terminal formatters for the Agent Loadout CLI."""

import json
from collections.abc import Sequence
from datetime import timedelta
from typing import TextIO, assert_never, cast

from ..core.config import encode_desired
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
from ..lifecycle.plans import Plan, summarise_plan
from ..lifecycle.publications import observed_current_generation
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


def propose_payload(
    desired: DesiredPolicy, prep: Preparation, selectors: Sequence[str]
) -> dict[str, object] | LoadoutError:
    """Build the read-only --propose payload for selected Skills in a Preparation."""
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


def preparation_payload(
    prep: Preparation, *, paths: ResolvedPaths, desired: DesiredPolicy
) -> dict[str, object]:
    """Build the canonical payload for `agent-loadout prepare`."""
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


def approval_payload(result: ApprovalResult) -> dict[str, object]:
    """Build the canonical payload for `agent-loadout review` approval."""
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


def plan_payload(paths: ResolvedPaths, plan: Plan) -> dict[str, object]:
    """Build the canonical payload for `agent-loadout plan`."""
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


def publish_payload(result: PublishResult) -> dict[str, object]:
    """Build the canonical payload for `agent-loadout apply` / `rollback`."""
    return {
        "kind": "published",
        "attempt_id": result.attempt_id,
        "plan_id": result.plan_id,
        "publication_id": result.publication.publication_id,
        "generation_id": result.publication.generation_id,
        "reused_generation": result.reused_generation,
    }


def recovery_payload(result: RecoveryResult) -> dict[str, object]:
    """Build the canonical payload for `agent-loadout recover`."""
    return {
        "kind": f"recovered_{result.outcome}",
        "attempt_id": result.attempt_id,
        "generation_id": result.generation_id,
    }


def emit_error(command: str, error: LoadoutError, as_json: bool, out: TextIO, err: TextIO) -> int:
    """Emit a structured LoadoutError in JSON or terminal format and return exit status 1."""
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
    """Print every selected Skill subject (including provenance-only relocations) and its diffs."""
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
    """Print a concise diff summary for an interactive Plan or Rollback confirmation."""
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


def print_human(command: str, payload: dict[str, object], out: TextIO) -> None:
    """Render any successful CLI payload for interactive terminal reading."""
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
