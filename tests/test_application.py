from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from agent_loadout.application import validate_foundation
from agent_loadout.config import canonical_desired_bytes, parse_desired_value
from agent_loadout.errors import ErrorCode, LoadoutError
from agent_loadout.model import (
    Approval,
    ApprovalBasis,
    ObservationState,
    ResolvedDirectoryProvenance,
    ReviewAuthority,
    Revocation,
    VersionedTreeIdentity,
)
from agent_loadout.paths import LoadoutPaths
from agent_loadout.reviews import serialize_review_authority
from agent_loadout.updates import serialize_observation_state

TREE = VersionedTreeIdentity(2, "a" * 64)
WHEN = datetime(2026, 9, 16, 12, tzinfo=UTC)


def _write_foundation(root: Path, *, revoked: bool = False) -> LoadoutPaths:
    paths = LoadoutPaths(
        home=root / "home",
        config_home=root / "config",
        state_home=root / "state",
        cache_home=root / "cache",
    )
    paths.config.mkdir(parents=True)
    paths.state.mkdir(parents=True)
    desired = parse_desired_value(
        {
            "schema_version": 1,
            "sources": {"william": {"kind": "directory", "root": "/source"}},
            "library": {
                "demo": {
                    "provider": "william",
                    "path": "demo",
                    "tree_sha256": TREE.tree_sha256,
                    "state": "available",
                }
            },
            "loadout": {
                "shared": ["demo"],
                "additions": {"omp": [], "claude": []},
            },
        }
    )
    approval = Approval(
        name="demo",
        provider="william",
        tree=TREE,
        provenance=ResolvedDirectoryProvenance("/source", "demo"),
        basis=ApprovalBasis.owned_review,
        recorded_at=WHEN,
    )
    revocations = (Revocation(TREE, "unsafe", WHEN),) if revoked else ()
    paths.desired.write_bytes(canonical_desired_bytes(desired))
    paths.reviews.write_bytes(
        serialize_review_authority(ReviewAuthority(1, (approval,), revocations))
    )
    paths.observations.write_bytes(serialize_observation_state(ObservationState(1, WHEN, ())))
    return paths


class FoundationApplicationTests(unittest.TestCase):
    def test_validates_exact_desired_review_and_observation_relationships(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = validate_foundation(_write_foundation(Path(directory)))

        self.assertEqual(result["library"], 1)
        self.assertEqual(result["shared"], 1)
        self.assertEqual(result["omp_effective"], 1)
        self.assertEqual(result["claude_effective"], 1)
        self.assertEqual(len(result["approval_ids"]), 1)

    def test_refuses_revoked_selected_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = _write_foundation(Path(directory), revoked=True)
            with self.assertRaises(LoadoutError) as raised:
                validate_foundation(paths)

        self.assertEqual(raised.exception.code, ErrorCode.revoked_tree)

    def test_refuses_missing_authoritative_record(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = _write_foundation(Path(directory))
            paths.reviews.unlink()
            with self.assertRaises(LoadoutError) as raised:
                validate_foundation(paths)

        self.assertEqual(raised.exception.code, ErrorCode.missing_record)
        self.assertEqual(raised.exception.details["record"], "Review authority")


if __name__ == "__main__":
    unittest.main()
