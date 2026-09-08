from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .errors import LoadoutError
from .filesystem import (
    entry_hash,
    fsync_directory,
    make_directory,
    read_bytes,
    relative_link,
    tree_hash,
    write_bytes,
)
from .model import PublicationDocuments
from .paths import LoadoutPaths
from .runtime import LiveSnapshot, adapter_members
from .sources import SkillSources


class PublicationSurface(str, Enum):
    BUNDLES = "bundles"
    SHARED = "shared"
    ADAPTERS = "adapters"
    CLAUDE = "claude"
    CATALOG = "catalog"
    EVIDENCE = "evidence"


PUBLICATION_ORDER = (
    PublicationSurface.BUNDLES,
    PublicationSurface.SHARED,
    PublicationSurface.ADAPTERS,
    PublicationSurface.CLAUDE,
    PublicationSurface.CATALOG,
    PublicationSurface.EVIDENCE,
)


@dataclass(frozen=True, slots=True)
class PublicationStage:
    bundles: Path
    shared: Path
    adapters: Path
    claude: Path
    catalog: Path
    evidence: Path

    def path(self, surface: PublicationSurface) -> Path:
        match surface:
            case PublicationSurface.BUNDLES:
                return self.bundles
            case PublicationSurface.SHARED:
                return self.shared
            case PublicationSurface.ADAPTERS:
                return self.adapters
            case PublicationSurface.CLAUDE:
                return self.claude
            case PublicationSurface.CATALOG:
                return self.catalog
            case PublicationSurface.EVIDENCE:
                return self.evidence
        raise AssertionError(f"unsupported publication surface: {surface}")


def live_path(paths: LoadoutPaths, surface: PublicationSurface) -> Path:
    match surface:
        case PublicationSurface.BUNDLES:
            return paths.bundles
        case PublicationSurface.SHARED:
            return paths.shared
        case PublicationSurface.ADAPTERS:
            return paths.adapters
        case PublicationSurface.CLAUDE:
            return paths.claude
        case PublicationSurface.CATALOG:
            return paths.live_catalog
        case PublicationSurface.EVIDENCE:
            return paths.live_evidence
    raise AssertionError(f"unsupported publication surface: {surface}")


def displaced_name(surface: PublicationSurface) -> str:
    return {
        PublicationSurface.BUNDLES: "displaced-skill-bundles",
        PublicationSurface.SHARED: "displaced-skills",
        PublicationSurface.ADAPTERS: "displaced-skill-adapters",
        PublicationSurface.CLAUDE: "displaced-claude-skills",
        PublicationSurface.CATALOG: "displaced-skill-catalog.json",
        PublicationSurface.EVIDENCE: "displaced-skill-evidence.json",
    }[surface]


def new_publication_stage(paths: LoadoutPaths) -> PublicationStage:
    token = uuid.uuid4().hex
    return PublicationStage(
        bundles=paths.agents / f".skill-bundles.stage-{token}",
        shared=paths.agents / f".skills.stage-{token}",
        adapters=paths.agents / f".skill-adapters.stage-{token}",
        claude=paths.claude.parent / f".skills.catalog-stage-{token}",
        catalog=paths.agents / f".skill-catalog.stage-{token}.json",
        evidence=paths.agents / f".skill-evidence.stage-{token}.json",
    )


def stage_publication(
    paths: LoadoutPaths,
    documents: PublicationDocuments,
    stage: PublicationStage,
) -> None:
    _stage_bundles(paths, documents, stage)
    _stage_activation(paths, documents, stage)
    write_bytes(stage.catalog, documents.catalog_bytes)
    write_bytes(stage.evidence, documents.evidence_bytes)
    fsync_directory(paths.agents)
    fsync_directory(paths.claude.parent)


def stage_snapshot(stage: PublicationStage, before: LiveSnapshot) -> LiveSnapshot:
    return LiveSnapshot(
        bundle_tree_sha256=tree_hash(stage.bundles),
        shared_tree_sha256=tree_hash(stage.shared),
        adapter_tree_sha256=tree_hash(stage.adapters),
        claude_tree_sha256=entry_hash(stage.claude),
        catalog_sha256=hashlib.sha256(read_bytes(stage.catalog, "staged catalog")).hexdigest(),
        evidence_sha256=hashlib.sha256(read_bytes(stage.evidence, "staged evidence")).hexdigest(),
        omp_config_sha256=before.omp_config_sha256,
        omp_config=before.omp_config,
    )


def _stage_bundles(
    paths: LoadoutPaths,
    documents: PublicationDocuments,
    stage: PublicationStage,
) -> None:
    make_directory(stage.bundles, 0o755)
    providers = sorted({skill.provider for skill in documents.catalog.skills.values()})
    for provider in providers:
        make_directory(stage.bundles / provider, 0o755)
        make_directory(stage.bundles / provider / "skills", 0o755)

    sources = SkillSources(paths, documents.catalog, documents.evidence)
    for skill in sorted(documents.catalog.skills.values(), key=lambda skill: skill.name):
        destination = stage.bundles / skill.provider / "skills" / skill.name
        sources.stage(skill, destination)
        if tree_hash(destination) != skill.tree_sha256:
            raise LoadoutError(f"staged bundle digest mismatch for {skill.name}")

    for provider in providers:
        fsync_directory(stage.bundles / provider / "skills")
        fsync_directory(stage.bundles / provider)
    fsync_directory(stage.bundles)


def _stage_activation(
    paths: LoadoutPaths,
    documents: PublicationDocuments,
    stage: PublicationStage,
) -> None:
    _build_links(
        paths,
        stage.shared,
        documents.catalog.activation.shared,
        documents,
    )

    make_directory(stage.adapters, 0o755)
    for harness, members in adapter_members(documents.catalog).items():
        _build_links(paths, stage.adapters / harness, members, documents)

    relative_link(stage.claude, paths.adapters / "claude")
    fsync_directory(stage.adapters)


def _build_links(
    paths: LoadoutPaths,
    root: Path,
    members: Iterable[str],
    documents: PublicationDocuments,
) -> None:
    make_directory(root, 0o755, parents=True)
    for skill_name in sorted(members):
        skill = documents.catalog.skills[skill_name]
        target = paths.bundles / skill.provider / "skills" / skill.name
        relative_link(root / skill.name, target)
    fsync_directory(root)
