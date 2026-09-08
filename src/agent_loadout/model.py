from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
from typing import TypeVar

from .errors import LoadoutError
from .integrity import TREE_HASH_VERSION

NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
REVISION_PATTERN = re.compile(r"^[0-9a-f]{40}$")
CATALOG_SCHEMA_VERSION = 3
EVIDENCE_SCHEMA_VERSION = 1
LAYOUT_VERSION = 2

JsonObject = dict[str, object]


class SkillState(str, Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class ProviderKind(str, Enum):
    OWNED = "owned"
    GIT = "git"


class ReviewStatus(str, Enum):
    OWNED_REVIEWED = "owned-reviewed"
    UPSTREAM_EXACT = "upstream-exact"
    ARCHIVED_INCOMPATIBLE = "archived-incompatible"


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    provider: str
    tree_sha256: str
    state: SkillState


@dataclass(frozen=True, slots=True)
class Activation:
    shared: tuple[str, ...]
    omp: tuple[str, ...]
    claude: tuple[str, ...]

    def members(self) -> frozenset[str]:
        return frozenset(self.shared) | frozenset(self.omp) | frozenset(self.claude)


@dataclass(frozen=True, slots=True)
class Catalog:
    skills: Mapping[str, Skill]
    activation: Activation


@dataclass(frozen=True, slots=True)
class OwnedProvider:
    name: str
    kind: ProviderKind = ProviderKind.OWNED


@dataclass(frozen=True, slots=True)
class GitProvider:
    name: str
    repository: str
    revision: str
    checkout: str
    kind: ProviderKind = ProviderKind.GIT


Provider = OwnedProvider | GitProvider


@dataclass(frozen=True, slots=True)
class SkillReview:
    skill: str
    status: ReviewStatus
    reviewed_tree_sha256: str
    source_path: str | None
    former_names: tuple[str, ...]
    archive_reason: str | None


@dataclass(frozen=True, slots=True)
class CandidateEvidence:
    provider: str
    tree_sha256: str


@dataclass(frozen=True, slots=True)
class Evidence:
    providers: Mapping[str, Provider]
    skills: Mapping[str, SkillReview]
    candidates: Mapping[str, tuple[CandidateEvidence, ...]]


@dataclass(frozen=True, slots=True)
class PublicationDocuments:
    catalog_bytes: bytes
    evidence_bytes: bytes
    catalog_value: JsonObject
    evidence_value: JsonObject
    catalog: Catalog
    evidence: Evidence

    @property
    def publication_id(self) -> str:
        return publication_id(self.catalog_value, self.evidence_value)


def canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()


def publication_id(
    catalog: JsonObject,
    evidence: JsonObject,
    *,
    layout_version: int = LAYOUT_VERSION,
    tree_hash_version: int = TREE_HASH_VERSION,
) -> str:
    if type(layout_version) is not int or layout_version not in (1, LAYOUT_VERSION):
        raise LoadoutError(f"unsupported publication layout: {layout_version}")
    if type(tree_hash_version) is not int or tree_hash_version not in (1, TREE_HASH_VERSION):
        raise LoadoutError(f"unsupported tree hash version: {tree_hash_version}")

    payload: JsonObject = {"catalog": catalog, "evidence": evidence}
    if layout_version != 1:
        payload["layoutVersion"] = layout_version
    if tree_hash_version != 1:
        payload["treeHashVersion"] = tree_hash_version
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def parse_catalog(value: object) -> Catalog:
    root = _object(value, "catalog", required={"schemaVersion", "skills", "activation"})
    if type(root["schemaVersion"]) is not int or root["schemaVersion"] != CATALOG_SCHEMA_VERSION:
        raise LoadoutError(f"catalog schemaVersion must be {CATALOG_SCHEMA_VERSION}")

    raw_skills = root["skills"]
    if type(raw_skills) is not dict or not raw_skills:
        raise LoadoutError("catalog.skills must be a nonempty object")

    skills: dict[str, Skill] = {}
    for raw_name, raw_skill in raw_skills.items():
        skill_name = _name(raw_name, "skill name")
        item = _object(
            raw_skill,
            f"skill {skill_name}",
            required={"provider", "treeSha256", "state"},
        )
        provider = _name(item["provider"], f"skill {skill_name} provider")
        tree_sha256 = _sha256(item["treeSha256"], f"skill {skill_name} treeSha256")
        state = _enum(SkillState, item["state"], f"skill {skill_name} state")
        skills[skill_name] = Skill(skill_name, provider, tree_sha256, state)

    raw_activation = _object(root["activation"], "activation", required={"shared", "adapters"})
    shared = _names(raw_activation["shared"], "activation.shared")
    raw_adapters = _object(
        raw_activation["adapters"],
        "activation.adapters",
        required={"omp", "claude"},
    )
    omp = _names(raw_adapters["omp"], "adapter omp")
    claude = _names(raw_adapters["claude"], "adapter claude")

    shared_set = set(shared)
    omp_set = set(omp)
    claude_set = set(claude)
    if shared_set & omp_set:
        raise LoadoutError("shared and omp adapter membership overlap")
    if shared_set & claude_set:
        raise LoadoutError("shared and claude adapter membership overlap")

    activation = Activation(shared, omp, claude)
    unknown = activation.members() - skills.keys()
    if unknown:
        raise LoadoutError(f"activation references unknown skills: {sorted(unknown)}")

    members = activation.members()
    for skill in skills.values():
        active = skill.name in members
        if (skill.state is SkillState.ACTIVE) != active:
            raise LoadoutError(f"skill {skill.name} state and activation disagree")

    return Catalog(skills=skills, activation=activation)


def parse_evidence(value: object, catalog: Catalog) -> Evidence:
    root = _object(
        value,
        "evidence",
        required={"schemaVersion", "providers", "skills", "candidates"},
    )
    if type(root["schemaVersion"]) is not int or root["schemaVersion"] != EVIDENCE_SCHEMA_VERSION:
        raise LoadoutError(f"evidence schemaVersion must be {EVIDENCE_SCHEMA_VERSION}")

    providers = _parse_providers(root["providers"])
    reviews = _parse_reviews(root["skills"], catalog, providers)
    candidates = _parse_candidates(root["candidates"], catalog, providers)
    return Evidence(providers=providers, skills=reviews, candidates=candidates)


def _parse_providers(value: object) -> dict[str, Provider]:
    if type(value) is not dict or not value:
        raise LoadoutError("evidence.providers must be a nonempty object")

    providers: dict[str, Provider] = {}
    for raw_name, raw_provider in value.items():
        provider_name = _name(raw_name, "provider name")
        provider = _object(
            raw_provider,
            f"provider {provider_name}",
            required={"kind"},
            allow_extra=True,
        )
        kind = _enum(ProviderKind, provider["kind"], f"provider {provider_name} kind")

        if kind is ProviderKind.OWNED:
            _exact_keys(provider, f"provider {provider_name}", {"kind"})
            providers[provider_name] = OwnedProvider(provider_name)
            continue

        _exact_keys(
            provider,
            f"provider {provider_name}",
            {"kind", "repository", "revision", "checkout"},
        )
        repository = provider["repository"]
        if type(repository) is not str or not repository:
            raise LoadoutError(f"provider {provider_name} repository is invalid")
        revision = provider["revision"]
        if type(revision) is not str or not REVISION_PATTERN.fullmatch(revision):
            raise LoadoutError(f"provider {provider_name} revision is invalid")
        checkout = _name(provider["checkout"], f"provider {provider_name} checkout")
        providers[provider_name] = GitProvider(
            name=provider_name,
            repository=repository,
            revision=revision,
            checkout=checkout,
        )

    return providers


def _parse_reviews(
    value: object,
    catalog: Catalog,
    providers: Mapping[str, Provider],
) -> dict[str, SkillReview]:
    if type(value) is not dict or set(value) != set(catalog.skills):
        raise LoadoutError("evidence.skills must match catalog.skills exactly")

    reviews: dict[str, SkillReview] = {}
    former_names: set[str] = set()
    optional = {"sourcePath", "formerNames", "archiveReason"}

    for raw_name, raw_review in value.items():
        skill_name = _name(raw_name, "evidence skill name")
        item = _object(
            raw_review,
            f"evidence for {skill_name}",
            required={"reviewStatus", "reviewedTreeSha256"},
            optional=optional,
        )
        status = _enum(
            ReviewStatus,
            item["reviewStatus"],
            f"evidence for {skill_name} reviewStatus",
        )
        reviewed_hash = _sha256(
            item["reviewedTreeSha256"],
            f"evidence for {skill_name} reviewedTreeSha256",
        )
        skill = catalog.skills[skill_name]
        if reviewed_hash != skill.tree_sha256:
            raise LoadoutError(f"review evidence digest differs for {skill_name}")

        provider = providers.get(skill.provider)
        if provider is None:
            raise LoadoutError(f"skill {skill_name} references unknown provider")

        source_path = item.get("sourcePath")
        if isinstance(provider, GitProvider):
            if type(source_path) is not str or not source_path:
                raise LoadoutError(f"upstream skill {skill_name} lacks a relative sourcePath")
            source = PurePosixPath(source_path)
            if source.is_absolute() or ".." in source.parts:
                raise LoadoutError(f"upstream skill {skill_name} sourcePath escapes checkout")
            if status is not ReviewStatus.UPSTREAM_EXACT:
                raise LoadoutError(f"upstream skill {skill_name} lacks exact review evidence")
        elif source_path is not None and type(source_path) is not str:
            raise LoadoutError(f"evidence for {skill_name} sourcePath is invalid")

        previous = _names(item.get("formerNames", []), f"former names for {skill_name}")
        if any(name in catalog.skills or name in former_names for name in previous):
            raise LoadoutError(f"former name collision for {skill_name}")
        former_names.update(previous)

        archive_reason = item.get("archiveReason")
        if archive_reason is not None and type(archive_reason) is not str:
            raise LoadoutError(f"archive reason for {skill_name} is invalid")
        if skill.state is SkillState.ARCHIVED and not archive_reason:
            raise LoadoutError(f"archived skill {skill_name} lacks an archive reason")

        reviews[skill_name] = SkillReview(
            skill=skill_name,
            status=status,
            reviewed_tree_sha256=reviewed_hash,
            source_path=source_path if isinstance(source_path, str) else None,
            former_names=previous,
            archive_reason=archive_reason if isinstance(archive_reason, str) else None,
        )

    return reviews


def _parse_candidates(
    value: object,
    catalog: Catalog,
    providers: Mapping[str, Provider],
) -> dict[str, tuple[CandidateEvidence, ...]]:
    if type(value) is not dict:
        raise LoadoutError("evidence.candidates must be an object")

    candidates: dict[str, tuple[CandidateEvidence, ...]] = {}
    for raw_name, raw_records in value.items():
        skill_name = _name(raw_name, "candidate collision name")
        if (
            skill_name not in catalog.skills
            or type(raw_records) is not list
            or len(raw_records) < 2
        ):
            raise LoadoutError(f"candidate collision {skill_name} is malformed")

        records: list[CandidateEvidence] = []
        for raw_record in raw_records:
            item = _object(
                raw_record,
                f"candidate {skill_name}",
                required={"provider", "treeSha256"},
            )
            provider = _name(item["provider"], f"candidate {skill_name} provider")
            if provider not in providers:
                raise LoadoutError(f"candidate {skill_name} is invalid")
            tree_sha256 = _sha256(item["treeSha256"], f"candidate {skill_name} treeSha256")
            records.append(CandidateEvidence(provider, tree_sha256))

        candidates[skill_name] = tuple(records)

    return candidates


def _object(
    value: object,
    where: str,
    *,
    required: set[str],
    optional: set[str] | None = None,
    allow_extra: bool = False,
) -> JsonObject:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise LoadoutError(f"{where} must be an object")

    result = value
    missing = required - result.keys()
    if missing:
        raise LoadoutError(f"{where} lacks required keys")

    if not allow_extra:
        allowed = required | (optional or set())
        if set(result) - allowed:
            raise LoadoutError(f"{where} keys are invalid")

    return result


def _exact_keys(value: Mapping[str, object], where: str, expected: set[str]) -> None:
    if set(value) != expected:
        raise LoadoutError(f"{where} keys are invalid")


def _name(value: object, where: str) -> str:
    if type(value) is not str or not NAME_PATTERN.fullmatch(value):
        raise LoadoutError(f"{where} is not a clean name")
    return value


def _names(value: object, where: str) -> tuple[str, ...]:
    if type(value) is not list or any(type(item) is not str for item in value):
        raise LoadoutError(f"{where} must be a string array")
    if len(value) != len(set(value)) or any(not NAME_PATTERN.fullmatch(item) for item in value):
        raise LoadoutError(f"{where} contains duplicate or invalid names")
    return tuple(value)


def _sha256(value: object, where: str) -> str:
    if type(value) is not str or not SHA256_PATTERN.fullmatch(value):
        raise LoadoutError(f"{where} is invalid")
    return value


_EnumT = TypeVar("_EnumT", bound=Enum)


def _enum[EnumT: Enum](enum: type[_EnumT], value: object, where: str) -> _EnumT:
    if type(value) is not str:
        raise LoadoutError(f"{where} is invalid")
    try:
        return enum(value)
    except ValueError as exc:
        raise LoadoutError(f"{where} is invalid") from exc
