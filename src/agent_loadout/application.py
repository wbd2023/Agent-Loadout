from __future__ import annotations

from pathlib import Path

from .config import desired_state_id, parse_desired_bytes
from .errors import ErrorCode, LoadoutError
from .model import (
    DirectorySource,
    GitSource,
    Harness,
    ResolvedDirectoryProvenance,
    ResolvedGitProvenance,
    VersionedTreeIdentity,
)
from .paths import LoadoutPaths
from .reviews import is_revoked, parse_review_authority, required_approval_id
from .updates import parse_observation_state


def _read(path: Path, description: str) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as error:
        raise LoadoutError(
            ErrorCode.missing_record,
            {"record": description, "path": str(path)},
        ) from error
    except OSError as error:
        raise LoadoutError(
            ErrorCode.io,
            {"record": description, "path": str(path), "reason": str(error)},
        ) from error


def validate_foundation(paths: LoadoutPaths) -> dict[str, object]:
    """Validate the three authoritative foundation records and their trust relationships."""

    desired = parse_desired_bytes(_read(paths.desired, "desired configuration"))
    reviews = parse_review_authority(_read(paths.reviews, "Review authority"))
    observations = parse_observation_state(_read(paths.observations, "observation state"))

    approval_ids: dict[str, str] = {}
    for name, entry in desired.library.items():
        source = desired.sources[entry.provider]
        tree = VersionedTreeIdentity(tree_hash_version=2, tree_sha256=entry.tree_sha256)
        if isinstance(source, DirectorySource):
            provenance = ResolvedDirectoryProvenance(root=source.root, path=entry.path)
        elif isinstance(source, GitSource):
            if entry.revision is None:
                raise AssertionError("validated Git Library entry lacks a revision")
            provenance = ResolvedGitProvenance(
                repository=source.repository,
                revision=entry.revision,
                path=entry.path,
            )
        else:
            raise AssertionError(f"unsupported Source type: {type(source)!r}")

        if is_revoked(reviews, tree):
            raise LoadoutError(
                ErrorCode.revoked_tree,
                {"skill": name, "tree_sha256": entry.tree_sha256},
            )
        approval = required_approval_id(
            reviews,
            name=name,
            provider=entry.provider,
            tree=tree,
            provenance=provenance,
        )
        if approval is None:
            raise LoadoutError(
                ErrorCode.unapproved_tree,
                {"skill": name, "tree_sha256": entry.tree_sha256},
            )
        approval_ids[name] = approval

    return {
        "desired_id": desired_state_id(desired),
        "sources": len(desired.sources),
        "library": len(desired.library),
        "shared": len(desired.loadout.shared),
        "omp_effective": len(
            set(desired.loadout.shared) | set(desired.loadout.additions[Harness.omp])
        ),
        "claude_effective": len(
            set(desired.loadout.shared) | set(desired.loadout.additions[Harness.claude])
        ),
        "approval_ids": dict(sorted(approval_ids.items())),
        "approvals": len(reviews.approvals),
        "revocations": len(reviews.revocations),
        "observations": len(observations.observations),
        "clock_floor": observations.clock_floor.isoformat().replace("+00:00", "Z"),
    }
