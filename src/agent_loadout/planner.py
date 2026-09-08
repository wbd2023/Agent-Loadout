from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .filesystem import read_json, require_directory, tree_hash
from .model import CATALOG_SCHEMA_VERSION, PublicationDocuments, SkillState
from .paths import LoadoutPaths
from .runtime import LoadoutRuntime


@dataclass(frozen=True, slots=True)
class ActivationDelta:
    add: tuple[str, ...]
    remove: tuple[str, ...]

    def to_dict(self) -> dict[str, list[str]]:
        return {"add": list(self.add), "remove": list(self.remove)}


@dataclass(frozen=True, slots=True)
class PlanChanges:
    documents: tuple[str, ...]
    runtime_layout: tuple[str, ...]
    bundle_content: tuple[str, ...]
    bundle_remove: tuple[str, ...]
    bundle_layout: tuple[str, ...]
    skill_state: tuple[str, ...]
    provider_provenance: tuple[str, ...]
    review_evidence: tuple[str, ...]
    candidate_evidence: tuple[str, ...]
    shared: ActivationDelta
    omp: ActivationDelta
    claude: ActivationDelta

    def to_dict(self) -> dict[str, object]:
        return {
            "documents": list(self.documents),
            "runtimeLayout": list(self.runtime_layout),
            "bundleContent": list(self.bundle_content),
            "bundleRemove": list(self.bundle_remove),
            "bundleLayout": list(self.bundle_layout),
            "skillState": list(self.skill_state),
            "providerProvenance": list(self.provider_provenance),
            "reviewEvidence": list(self.review_evidence),
            "candidateEvidence": list(self.candidate_evidence),
            "shared": self.shared.to_dict(),
            "omp": self.omp.to_dict(),
            "claude": self.claude.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class PlanExpected:
    installed: int
    archived: int
    shared: int
    omp_effective: int
    claude_effective: int

    def to_dict(self) -> dict[str, int]:
        return {
            "installed": self.installed,
            "archived": self.archived,
            "shared": self.shared,
            "ompEffective": self.omp_effective,
            "claudeEffective": self.claude_effective,
        }


@dataclass(frozen=True, slots=True)
class PublicationPlan:
    publication_id: str
    changes: PlanChanges
    expected: PlanExpected
    backup: str
    handoff: str

    def to_dict(self) -> dict[str, object]:
        return {
            "publicationId": self.publication_id,
            "changes": self.changes.to_dict(),
            "expected": self.expected.to_dict(),
            "backup": self.backup,
            "handoff": self.handoff,
        }


def build_plan(
    paths: LoadoutPaths,
    runtime: LoadoutRuntime,
    documents: PublicationDocuments,
) -> PublicationPlan:
    catalog = documents.catalog
    desired_shared = frozenset(catalog.activation.shared)
    desired_omp = frozenset(catalog.activation.omp)
    desired_claude = desired_shared | frozenset(catalog.activation.claude)

    live_shared = runtime.names(paths.shared, "shared catalog")
    live_omp = runtime.names(paths.adapters / "omp", "OMP adapter")
    live_claude = runtime.names(runtime.claude_root(), "Claude skills")
    live_active = live_shared | live_omp | live_claude

    _, live_catalog = read_json(paths.live_catalog, "live catalog")
    live_skills = _object_or_empty(live_catalog.get("skills"))

    content_updates: list[str] = []
    state_updates: list[str] = []
    for skill in catalog.skills.values():
        live_skill = _object_or_empty(live_skills.get(skill.name))
        installed = paths.bundles / skill.provider / "skills" / skill.name
        installed_path = Path(os.path.realpath(installed))
        installed_hash = (
            tree_hash(installed_path)
            if os.path.lexists(installed) and installed_path.is_dir()
            else None
        )
        if (
            live_skill.get("provider") != skill.provider
            or live_skill.get("treeSha256") != skill.tree_sha256
            or installed_hash != skill.tree_sha256
        ):
            content_updates.append(skill.name)

        live_state = live_skill.get(
            "state",
            "active" if skill.name in live_active else "archived",
        )
        if live_state != skill.state.value:
            state_updates.append(f"{skill.name}: {live_state} -> {skill.state.value}")

    live_evidence: dict[str, object] | None = None
    live_providers = _object_or_empty(live_catalog.get("providers"))
    live_reviews: dict[str, object] = {}
    live_candidates: dict[str, object] = {}
    if os.path.lexists(paths.live_evidence):
        _, live_evidence = read_json(paths.live_evidence, "live evidence")
        live_providers = _object_or_empty(live_evidence.get("providers"))
        live_reviews = _object_or_empty(live_evidence.get("skills"))
        live_candidates = _object_or_empty(live_evidence.get("candidates"))

    desired_providers = _object_or_empty(documents.evidence_value.get("providers"))
    desired_reviews = _object_or_empty(documents.evidence_value.get("skills"))
    desired_candidates = _object_or_empty(documents.evidence_value.get("candidates"))

    document_updates: list[str] = []
    live_schema = live_catalog.get("schemaVersion", "unknown")
    if live_schema != CATALOG_SCHEMA_VERSION:
        document_updates.append(f"skill-catalog schema {live_schema} -> {CATALOG_SCHEMA_VERSION}")
    if live_evidence is None:
        document_updates.append("create skill-evidence.json")
    else:
        evidence_schema = live_evidence.get("schemaVersion", "unknown")
        desired_schema = documents.evidence_value.get("schemaVersion")
        if evidence_schema != desired_schema:
            document_updates.append(f"skill-evidence schema {evidence_schema} -> {desired_schema}")

    immutable_conversions = sorted(
        skill.name
        for skill in catalog.skills.values()
        if _installed_as_symlink(paths, skill.provider, skill.name)
    )

    changes = PlanChanges(
        documents=tuple(document_updates),
        runtime_layout=(
            ("Claude: native directory -> managed adapter root symlink",)
            if not paths.claude.is_symlink()
            else ()
        ),
        bundle_content=tuple(sorted(content_updates)),
        bundle_remove=tuple(sorted(_installed_names(paths) - catalog.skills.keys())),
        bundle_layout=tuple(immutable_conversions),
        skill_state=tuple(sorted(state_updates)),
        provider_provenance=tuple(_provider_updates(live_providers, desired_providers)),
        review_evidence=tuple(_mapping_updates(live_reviews, desired_reviews)),
        candidate_evidence=tuple(_mapping_updates(live_candidates, desired_candidates)),
        shared=_activation_delta(live_shared, desired_shared),
        omp=_activation_delta(live_omp, desired_omp),
        claude=_activation_delta(live_claude, desired_claude),
    )
    expected = PlanExpected(
        installed=len(catalog.skills),
        archived=sum(skill.state is SkillState.ARCHIVED for skill in catalog.skills.values()),
        shared=len(desired_shared),
        omp_effective=len(desired_shared | desired_omp),
        claude_effective=len(desired_claude),
    )
    return PublicationPlan(
        publication_id=documents.publication_id,
        changes=changes,
        expected=expected,
        backup=str(paths.transactions / f"{documents.publication_id}-<transaction-id>"),
        handoff="Reload OMP and restart Claude after successful publication.",
    )


def _activation_delta(live: frozenset[str], desired: frozenset[str]) -> ActivationDelta:
    return ActivationDelta(
        add=tuple(sorted(desired - live)),
        remove=tuple(sorted(live - desired)),
    )


def _installed_names(paths: LoadoutPaths) -> set[str]:
    names: set[str] = set()
    require_directory(paths.bundles, "live bundle root")
    with os.scandir(paths.bundles) as providers:
        for provider in providers:
            root = Path(provider.path)
            require_directory(root, f"live provider {provider.name}")
            skills = root / "skills"
            require_directory(skills, f"live provider skills {provider.name}")
            names.update(os.listdir(skills))
    return names


def _installed_as_symlink(paths: LoadoutPaths, provider: str, skill: str) -> bool:
    path = paths.bundles / provider / "skills" / skill
    return os.path.lexists(path) and stat.S_ISLNK(os.lstat(path).st_mode)


def _provider_updates(
    live: Mapping[str, object],
    desired: Mapping[str, object],
) -> list[str]:
    return sorted(
        name
        for name in set(live) | set(desired)
        if _provider_summary(live.get(name)) != _provider_summary(desired.get(name))
    )


def _provider_summary(value: object) -> object:
    if type(value) is not dict:
        return None
    kind = value.get("kind")
    if kind in {"owned", "git"}:
        keys = ("kind", "repository", "revision", "checkout")
        return {key: value[key] for key in keys if key in value}
    if value.get("ownership") == "owned":
        return {"kind": "owned"}
    if value.get("sourceUrl") and value.get("sourceRevision"):
        return {
            "kind": "git",
            "repository": value["sourceUrl"],
            "revision": value["sourceRevision"],
        }
    return {"kind": "unknown"}


def _mapping_updates(live: Mapping[str, object], desired: Mapping[str, object]) -> list[str]:
    return sorted(name for name in set(live) | set(desired) if live.get(name) != desired.get(name))


def _object_or_empty(value: object) -> dict[str, object]:
    return value if type(value) is dict else {}
