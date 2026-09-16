"""One-shot, pure conversion of the deployed v0.4 catalog and evidence records.

This module intentionally does not participate in normal version-1 parsing.  Its input is the
retired catalog schema 3 plus evidence schema 1; its output is already-valid version-1 domain state.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType

from .config import desired_state_id, parse_desired_value
from .errors import ErrorCode, LoadoutError
from .model import (
    Approval,
    ApprovalBasis,
    DesiredState,
    GitSource,
    ObservationState,
    ResolvedDirectoryProvenance,
    ResolvedGitProvenance,
    ResolvedProvenance,
    ReviewAuthority,
    VersionedTreeIdentity,
)
from .records import (
    JSONValue,
    canonical_json_bytes,
    derive_id,
    require_array,
    require_clean_name,
    require_git_revision,
    require_integer,
    require_object,
    require_sha256,
    require_string,
    strict_json_loads,
)

_CATALOG_SCHEMA_VERSION = 3
_EVIDENCE_SCHEMA_VERSION = 1
_TREE_HASH_VERSION = 2


@dataclass(frozen=True, slots=True)
class GitMigrationInput:
    """Explicit current Source policy required for one retired Git Provider."""

    skill_roots: tuple[str, ...]
    minimum_soak_seconds: int


@dataclass(frozen=True, slots=True)
class BaselineSubject:
    """One exact selected tree whose migration approval must be confirmed together."""

    name: str
    provider: str
    tree: VersionedTreeIdentity
    provenance: ResolvedProvenance


@dataclass(frozen=True, slots=True)
class Collision:
    """A retired candidate list and the catalog selection that resolved it."""

    name: str
    selected_provider: str
    selected_tree_sha256: str
    alternatives: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class MigrationReceipt:
    """Canonical, immutable evidence of the exact imported baseline."""

    receipt_id: str
    old_catalog_sha256: str
    old_evidence_sha256: str
    desired_id: str
    baseline_import_id: str
    subjects: tuple[BaselineSubject, ...]
    collisions: Mapping[str, Collision]


@dataclass(frozen=True, slots=True)
class MigrationResult:
    """The three version-1 records and immutable receipt produced by one conversion."""

    desired: DesiredState
    reviews: ReviewAuthority
    observations: ObservationState
    receipt: MigrationReceipt


@dataclass(frozen=True, slots=True)
class _Provider:
    name: str
    kind: str
    repository: str | None = None
    revision: str | None = None


@dataclass(frozen=True, slots=True)
class _Skill:
    name: str
    provider: str
    tree_sha256: str
    state: str


@dataclass(frozen=True, slots=True)
class _Review:
    source_path: str | None
    former_names: tuple[str, ...]
    archive_reason: str | None


def _invalid(path: str, expected: str, actual: object | None = None) -> None:
    details: dict[str, object] = {"path": path, "expected": expected}
    if actual is not None:
        details["actual"] = actual
    raise LoadoutError(ErrorCode.invalid_value, details)


def _map(value: JSONValue, *, path: str) -> dict[str, JSONValue]:
    if not isinstance(value, dict):
        require_object(value, path=path)
    return require_object(value, optional=frozenset(value), path=path)


def _relative_path(value: JSONValue, *, path: str) -> str:
    candidate = require_string(value, path=path)
    if (
        not candidate
        or "\x00" in candidate
        or "\\" in candidate
        or candidate.startswith("/")
        or candidate.endswith("/")
    ):
        _invalid(path, "a normalized relative POSIX path", candidate)
    if any(not part or part in {".", ".."} for part in candidate.split("/")):
        _invalid(path, "a normalized relative POSIX path", candidate)
    return candidate


def _names(value: JSONValue, *, path: str) -> tuple[str, ...]:
    names = tuple(
        require_clean_name(item, path=f"{path}[{index}]")
        for index, item in enumerate(require_array(value, path=path))
    )
    if len(names) != len(set(names)):
        _invalid(path, "unique clean Skill names")
    return names


def _parse_catalog(
    value: JSONValue,
) -> tuple[dict[str, _Skill], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    document = require_object(
        value,
        required=frozenset({"schemaVersion", "skills", "activation"}),
        path="$.catalog",
    )
    schema_version = require_integer(document["schemaVersion"], path="$.catalog.schemaVersion")
    if schema_version != _CATALOG_SCHEMA_VERSION:
        raise LoadoutError(
            ErrorCode.unsupported_version,
            {
                "path": "$.catalog.schemaVersion",
                "supported": _CATALOG_SCHEMA_VERSION,
                "actual": schema_version,
            },
        )
    raw_skills = _map(document["skills"], path="$.catalog.skills")
    if not raw_skills:
        _invalid("$.catalog.skills", "a nonempty Skill map")
    skills: dict[str, _Skill] = {}
    for raw_name, raw_skill in raw_skills.items():
        name = require_clean_name(raw_name, path="$.catalog.skills key")
        item = require_object(
            raw_skill,
            required=frozenset({"provider", "treeSha256", "state"}),
            path=f"$.catalog.skills.{name}",
        )
        state = require_string(item["state"], path=f"$.catalog.skills.{name}.state")
        if state not in {"active", "archived"}:
            _invalid(f"$.catalog.skills.{name}.state", "active or archived", state)
        skills[name] = _Skill(
            name=name,
            provider=require_clean_name(item["provider"], path=f"$.catalog.skills.{name}.provider"),
            tree_sha256=require_sha256(
                item["treeSha256"], path=f"$.catalog.skills.{name}.treeSha256"
            ),
            state=state,
        )

    activation = require_object(
        document["activation"],
        required=frozenset({"shared", "adapters"}),
        path="$.catalog.activation",
    )
    shared = _names(activation["shared"], path="$.catalog.activation.shared")
    adapters = require_object(
        activation["adapters"],
        required=frozenset({"omp", "claude"}),
        path="$.catalog.activation.adapters",
    )
    omp = _names(adapters["omp"], path="$.catalog.activation.adapters.omp")
    claude = _names(adapters["claude"], path="$.catalog.activation.adapters.claude")
    if set(shared).intersection(omp) or set(shared).intersection(claude):
        _invalid("$.catalog.activation", "shared membership disjoint from adapter membership")
    members = set(shared) | set(omp) | set(claude)
    unknown = members - set(skills)
    if unknown:
        _invalid("$.catalog.activation", "only catalog Skill names", min(unknown))
    for skill in skills.values():
        if (skill.state == "active") != (skill.name in members):
            _invalid(
                f"$.catalog.skills.{skill.name}.state",
                "active exactly when present in the retired activation",
            )
    return skills, shared, omp, claude


def _parse_providers(value: JSONValue) -> dict[str, _Provider]:
    raw_providers = _map(value, path="$.evidence.providers")
    if not raw_providers:
        _invalid("$.evidence.providers", "a nonempty Provider map")
    providers: dict[str, _Provider] = {}
    for raw_name, raw_provider in raw_providers.items():
        name = require_clean_name(raw_name, path="$.evidence.providers key")
        provider = require_object(
            raw_provider,
            required=frozenset({"kind"}),
            optional=frozenset({"repository", "revision", "checkout"}),
            path=f"$.evidence.providers.{name}",
        )
        kind = require_string(provider["kind"], path=f"$.evidence.providers.{name}.kind")
        if kind == "owned":
            require_object(
                provider, required=frozenset({"kind"}), path=f"$.evidence.providers.{name}"
            )
            providers[name] = _Provider(name=name, kind=kind)
        elif kind == "git":
            git = require_object(
                provider,
                required=frozenset({"kind", "repository", "revision", "checkout"}),
                path=f"$.evidence.providers.{name}",
            )
            providers[name] = _Provider(
                name=name,
                kind=kind,
                repository=require_string(
                    git["repository"], path=f"$.evidence.providers.{name}.repository"
                ),
                revision=require_git_revision(
                    git["revision"], path=f"$.evidence.providers.{name}.revision"
                ),
            )
            require_clean_name(git["checkout"], path=f"$.evidence.providers.{name}.checkout")
        else:
            _invalid(f"$.evidence.providers.{name}.kind", "owned or git", kind)
    return providers


def _parse_evidence(
    value: JSONValue,
    skills: Mapping[str, _Skill],
) -> tuple[dict[str, _Provider], dict[str, _Review], dict[str, tuple[tuple[str, str], ...]]]:
    document = require_object(
        value,
        required=frozenset({"schemaVersion", "providers", "skills", "candidates"}),
        path="$.evidence",
    )
    schema_version = require_integer(document["schemaVersion"], path="$.evidence.schemaVersion")
    if schema_version != _EVIDENCE_SCHEMA_VERSION:
        raise LoadoutError(
            ErrorCode.unsupported_version,
            {
                "path": "$.evidence.schemaVersion",
                "supported": _EVIDENCE_SCHEMA_VERSION,
                "actual": schema_version,
            },
        )
    providers = _parse_providers(document["providers"])
    raw_reviews = _map(document["skills"], path="$.evidence.skills")
    if set(raw_reviews) != set(skills):
        _invalid("$.evidence.skills", "exactly the retired catalog Skill set")

    reviews: dict[str, _Review] = {}
    former_names: set[str] = set()
    for name, skill in skills.items():
        item = require_object(
            raw_reviews[name],
            required=frozenset({"reviewStatus", "reviewedTreeSha256"}),
            optional=frozenset({"sourcePath", "formerNames", "archiveReason"}),
            path=f"$.evidence.skills.{name}",
        )
        provider = providers.get(skill.provider)
        if provider is None:
            _invalid(f"$.catalog.skills.{name}.provider", "an evidence Provider", skill.provider)
        reviewed_tree = require_sha256(
            item["reviewedTreeSha256"], path=f"$.evidence.skills.{name}.reviewedTreeSha256"
        )
        if reviewed_tree != skill.tree_sha256:
            _invalid(f"$.evidence.skills.{name}.reviewedTreeSha256", "the catalog Skill tree hash")
        review_status = require_string(
            item["reviewStatus"], path=f"$.evidence.skills.{name}.reviewStatus"
        )
        allowed_statuses = {
            "owned-reviewed",
            "upstream-exact",
            "archived-incompatible",
        }
        if review_status not in allowed_statuses:
            _invalid(
                f"$.evidence.skills.{name}.reviewStatus",
                "a v0.4 Review status",
                review_status,
            )
        if provider.kind == "git" and review_status != "upstream-exact":
            _invalid(
                f"$.evidence.skills.{name}.reviewStatus",
                "upstream-exact for a Git Provider",
                review_status,
            )

        source_path: str | None = None
        if provider.kind == "git":
            if "sourcePath" not in item:
                _invalid(f"$.evidence.skills.{name}.sourcePath", "a Git source path")
            source_path = _relative_path(
                item["sourcePath"], path=f"$.evidence.skills.{name}.sourcePath"
            )
        elif "sourcePath" in item:
            _invalid(f"$.evidence.skills.{name}.sourcePath", "absent for an owned Skill")

        previous = _names(item.get("formerNames", []), path=f"$.evidence.skills.{name}.formerNames")
        if any(
            previous_name in skills or previous_name in former_names for previous_name in previous
        ):
            _invalid(f"$.evidence.skills.{name}.formerNames", "globally unique former names")
        former_names.update(previous)

        archive_reason = item.get("archiveReason")
        if skill.state == "archived":
            if not isinstance(archive_reason, str) or not archive_reason.strip():
                _invalid(f"$.evidence.skills.{name}.archiveReason", "a nonempty archive reason")
        elif archive_reason is not None:
            _invalid(f"$.evidence.skills.{name}.archiveReason", "absent for an active Skill")
        reviews[name] = _Review(
            source_path=source_path,
            former_names=tuple(sorted(previous)),
            archive_reason=archive_reason if isinstance(archive_reason, str) else None,
        )

    raw_candidates = _map(document["candidates"], path="$.evidence.candidates")
    candidates: dict[str, tuple[tuple[str, str], ...]] = {}
    for raw_name, raw_records in raw_candidates.items():
        name = require_clean_name(raw_name, path="$.evidence.candidates key")
        if name not in skills:
            _invalid(f"$.evidence.candidates.{name}", "a selected catalog Skill")
        records = require_array(raw_records, path=f"$.evidence.candidates.{name}")
        if len(records) < 2:
            _invalid(f"$.evidence.candidates.{name}", "at least two collision candidates")
        alternatives: list[tuple[str, str]] = []
        for index, raw_record in enumerate(records):
            candidate = require_object(
                raw_record,
                required=frozenset({"provider", "treeSha256"}),
                path=f"$.evidence.candidates.{name}[{index}]",
            )
            provider = require_clean_name(
                candidate["provider"], path=f"$.evidence.candidates.{name}[{index}].provider"
            )
            if provider not in providers:
                _invalid(f"$.evidence.candidates.{name}[{index}].provider", "an evidence Provider")
            alternatives.append(
                (
                    provider,
                    require_sha256(
                        candidate["treeSha256"],
                        path=f"$.evidence.candidates.{name}[{index}].treeSha256",
                    ),
                )
            )
        if len(set(alternatives)) != len(alternatives):
            _invalid(f"$.evidence.candidates.{name}", "unique provider-and-tree candidates")
        selected = (skills[name].provider, skills[name].tree_sha256)
        if alternatives.count(selected) != 1:
            _invalid(
                f"$.evidence.candidates.{name}",
                "a collision resolved by the selected Provider and tree",
            )
        candidates[name] = tuple(sorted(alternatives))
    return providers, reviews, candidates


def _validate_inputs(
    providers: Mapping[str, _Provider],
    *,
    owned_root: str,
    git_sources: Mapping[str, GitMigrationInput],
) -> Mapping[str, GitSource]:
    if not isinstance(git_sources, Mapping):
        _invalid("git_sources", "a Provider-keyed Git migration input map")
    legacy_git = {name for name, provider in providers.items() if provider.kind == "git"}
    if set(git_sources) != legacy_git:
        _invalid("git_sources", "exactly one explicit input for every retired Git Provider")

    source_values: dict[str, object] = {
        "migration-owned": {"kind": "directory", "root": owned_root}
    }
    for provider_name in sorted(legacy_git):
        migration_input = git_sources[provider_name]
        if not isinstance(migration_input, GitMigrationInput):
            _invalid(f"git_sources.{provider_name}", "a GitMigrationInput")
        if not isinstance(migration_input.skill_roots, tuple):
            _invalid(f"git_sources.{provider_name}.skill_roots", "an explicit immutable path tuple")
        provider = providers[provider_name]
        if provider.repository is None:
            raise AssertionError("validated Git Provider lacks a repository")
        source_values[provider_name] = {
            "kind": "git",
            "repository": provider.repository,
            "skill_roots": list(migration_input.skill_roots),
            "minimum_soak_seconds": migration_input.minimum_soak_seconds,
        }
    validated = parse_desired_value(
        {
            "schema_version": 1,
            "sources": source_values,
            "library": {},
            "loadout": {"shared": [], "additions": {"omp": [], "claude": []}},
        }
    )
    return MappingProxyType(
        {
            provider: source
            for provider, source in validated.sources.items()
            if isinstance(source, GitSource)
        }
    )


def _subject_json(subject: BaselineSubject) -> dict[str, object]:
    provenance: dict[str, object]
    if isinstance(subject.provenance, ResolvedDirectoryProvenance):
        provenance = {
            "kind": "directory",
            "root": subject.provenance.root,
            "path": subject.provenance.path,
        }
    else:
        provenance = {
            "kind": "git",
            "repository": subject.provenance.repository,
            "revision": subject.provenance.revision,
            "path": subject.provenance.path,
        }
    return {
        "name": subject.name,
        "provider": subject.provider,
        "tree": {
            "tree_hash_version": subject.tree.tree_hash_version,
            "tree_sha256": subject.tree.tree_sha256,
        },
        "provenance": provenance,
    }


def receipt_to_json(receipt: MigrationReceipt) -> dict[str, object]:
    """Return the canonical body of an immutable migration receipt."""
    collisions = {
        name: {
            "selected_provider": collision.selected_provider,
            "selected_tree_sha256": collision.selected_tree_sha256,
            "alternatives": [
                {"provider": provider, "tree_sha256": tree_sha256}
                for provider, tree_sha256 in collision.alternatives
            ],
        }
        for name, collision in sorted(receipt.collisions.items())
    }
    return {
        "schema_version": 1,
        "receipt_id": receipt.receipt_id,
        "old_catalog_sha256": receipt.old_catalog_sha256,
        "old_evidence_sha256": receipt.old_evidence_sha256,
        "desired_id": receipt.desired_id,
        "baseline_import_id": receipt.baseline_import_id,
        "subjects": [_subject_json(subject) for subject in receipt.subjects],
        "collisions": collisions,
    }


def serialize_receipt(receipt: MigrationReceipt) -> bytes:
    """Serialize a migration receipt in the foundation's canonical JSON representation."""
    return canonical_json_bytes(receipt_to_json(receipt))


def migrate_v04(
    catalog: bytes | str,
    evidence: bytes | str,
    *,
    owned_root: str,
    git_sources: Mapping[str, GitMigrationInput],
    clock_floor: datetime,
) -> MigrationResult:
    """Strictly convert one v0.4 catalog/evidence pair without touching external state.

    ``owned_root`` and every Git Provider's current Source policy are deliberately caller inputs.
    ``clock_floor`` is also the recorded time of the all-or-none baseline approval decision; no Git
    observation is synthesized or backdated by this conversion.
    """
    catalog_value = strict_json_loads(catalog)
    evidence_value = strict_json_loads(evidence)
    skills, shared, omp, claude = _parse_catalog(catalog_value)
    providers, reviews, candidates = _parse_evidence(evidence_value, skills)
    validated_git_sources = _validate_inputs(
        providers, owned_root=owned_root, git_sources=git_sources
    )
    if (
        not isinstance(clock_floor, datetime)
        or clock_floor.tzinfo is None
        or clock_floor.utcoffset() is None
    ):
        _invalid("clock_floor", "an aware current clock floor")
    recorded_at = clock_floor.astimezone(UTC)

    source_values: dict[str, object] = {}
    library_values: dict[str, object] = {}
    subjects: list[BaselineSubject] = []
    for name in sorted(skills):
        skill = skills[name]
        provider = providers.get(skill.provider)
        if provider is None:
            raise AssertionError("catalog Provider was validated while parsing evidence")
        review = reviews[name]
        if provider.kind == "owned":
            source_values.setdefault(skill.provider, {"kind": "directory", "root": owned_root})
            path = name
            provenance: ResolvedProvenance = ResolvedDirectoryProvenance(root=owned_root, path=path)
        else:
            source = validated_git_sources[skill.provider]
            source_values.setdefault(
                skill.provider,
                {
                    "kind": "git",
                    "repository": source.repository,
                    "skill_roots": list(source.skill_roots),
                    "minimum_soak_seconds": source.minimum_soak_seconds,
                },
            )
            if provider.revision is None or review.source_path is None:
                raise AssertionError("validated Git Skill lacks revision or source path")
            path = review.source_path
            provenance = ResolvedGitProvenance(
                repository=source.repository,
                revision=provider.revision,
                path=path,
            )
        entry: dict[str, object] = {
            "provider": skill.provider,
            "path": path,
            "tree_sha256": skill.tree_sha256,
            "state": "available" if skill.state == "active" else "archived",
        }
        if provider.kind == "git":
            if provider.revision is None:
                raise AssertionError("validated Git Provider lacks revision")
            entry["revision"] = provider.revision
        if review.archive_reason is not None:
            entry["archive_reason"] = review.archive_reason
        if review.former_names:
            entry["former_names"] = list(review.former_names)
        library_values[name] = entry
        subjects.append(
            BaselineSubject(
                name=name,
                provider=skill.provider,
                tree=VersionedTreeIdentity(_TREE_HASH_VERSION, skill.tree_sha256),
                provenance=provenance,
            )
        )

    desired = parse_desired_value(
        {
            "schema_version": 1,
            "sources": source_values,
            "library": library_values,
            "loadout": {
                "shared": sorted(shared),
                "additions": {"omp": sorted(omp), "claude": sorted(claude)},
            },
        }
    )
    sorted_subjects = tuple(subjects)
    subject_list = [_subject_json(subject) for subject in sorted_subjects]
    baseline_import_id = derive_id("baseline-import", subject_list)
    approvals = tuple(
        Approval(
            name=subject.name,
            provider=subject.provider,
            tree=subject.tree,
            provenance=subject.provenance,
            basis=ApprovalBasis.baseline_import,
            recorded_at=recorded_at,
            baseline_import_id=baseline_import_id,
        )
        for subject in sorted_subjects
    )
    collisions = MappingProxyType(
        {
            name: Collision(
                name=name,
                selected_provider=skills[name].provider,
                selected_tree_sha256=skills[name].tree_sha256,
                alternatives=alternatives,
            )
            for name, alternatives in sorted(candidates.items())
        }
    )
    old_catalog_sha256 = hashlib.sha256(
        canonical_json_bytes(catalog_value, trailing_newline=False)
    ).hexdigest()
    old_evidence_sha256 = hashlib.sha256(
        canonical_json_bytes(evidence_value, trailing_newline=False)
    ).hexdigest()
    receipt_body = {
        "schema_version": 1,
        "old_catalog_sha256": old_catalog_sha256,
        "old_evidence_sha256": old_evidence_sha256,
        "desired_id": desired_state_id(desired),
        "baseline_import_id": baseline_import_id,
        "subjects": subject_list,
        "collisions": {
            name: {
                "selected_provider": skills[name].provider,
                "selected_tree_sha256": skills[name].tree_sha256,
                "alternatives": [
                    {"provider": provider, "tree_sha256": tree_sha256}
                    for provider, tree_sha256 in alternatives
                ],
            }
            for name, alternatives in sorted(candidates.items())
        },
    }
    receipt = MigrationReceipt(
        receipt_id=derive_id("migration-receipt", receipt_body),
        old_catalog_sha256=old_catalog_sha256,
        old_evidence_sha256=old_evidence_sha256,
        desired_id=desired_state_id(desired),
        baseline_import_id=baseline_import_id,
        subjects=sorted_subjects,
        collisions=collisions,
    )
    return MigrationResult(
        desired=desired,
        reviews=ReviewAuthority(schema_version=1, approvals=approvals, revocations=()),
        observations=ObservationState(schema_version=1, clock_floor=recorded_at, observations=()),
        receipt=receipt,
    )
