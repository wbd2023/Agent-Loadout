from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime

from agent_loadout.config import canonical_desired_bytes, parse_desired_bytes
from agent_loadout.errors import LoadoutError
from agent_loadout.migration import GitMigrationInput, migrate_v04, serialize_receipt
from agent_loadout.model import Harness, LibraryState
from agent_loadout.reviews import parse_review_authority, serialize_review_authority
from agent_loadout.updates import parse_observation_state, serialize_observation_state

_OWNED_TREE = "a" * 64
_GIT_TREE = "b" * 64
_OTHER_TREE = "c" * 64
_REVISION = "d" * 40
_CLOCK = datetime(2026, 9, 16, 12, 0, tzinfo=UTC)


def legacy_documents() -> tuple[bytes, bytes]:
    catalog = {
        "schemaVersion": 3,
        "skills": {
            "owned-tool": {"provider": "william", "treeSha256": _OWNED_TREE, "state": "active"},
            "remote-tool": {"provider": "upstream", "treeSha256": _GIT_TREE, "state": "active"},
            "retired-tool": {"provider": "william", "treeSha256": _OTHER_TREE, "state": "archived"},
        },
        "activation": {
            "shared": ["owned-tool"],
            "adapters": {"omp": ["remote-tool"], "claude": ["remote-tool"]},
        },
    }
    evidence = {
        "schemaVersion": 1,
        "providers": {
            "william": {"kind": "owned"},
            "upstream": {
                "kind": "git",
                "repository": "https://github.com/example/skills.git",
                "revision": _REVISION,
                "checkout": "example-skills",
            },
            "alternative": {"kind": "owned"},
        },
        "skills": {
            "owned-tool": {"reviewStatus": "owned-reviewed", "reviewedTreeSha256": _OWNED_TREE},
            "remote-tool": {
                "reviewStatus": "upstream-exact",
                "reviewedTreeSha256": _GIT_TREE,
                "sourcePath": "skills/remote-tool",
            },
            "retired-tool": {
                "reviewStatus": "archived-incompatible",
                "reviewedTreeSha256": _OTHER_TREE,
                "formerNames": ["old-retired-tool"],
                "archiveReason": "Replaced by remote-tool.",
            },
        },
        "candidates": {
            "owned-tool": [
                {"provider": "alternative", "treeSha256": _OTHER_TREE},
                {"provider": "william", "treeSha256": _OWNED_TREE},
            ]
        },
    }
    return json.dumps(catalog, indent=2).encode(), json.dumps(evidence, indent=2).encode()


def migrate(catalog: bytes | None = None, evidence: bytes | None = None):
    default_catalog, default_evidence = legacy_documents()
    return migrate_v04(
        default_catalog if catalog is None else catalog,
        default_evidence if evidence is None else evidence,
        owned_root="/home/william/skills",
        git_sources={
            "upstream": GitMigrationInput(skill_roots=("skills",), minimum_soak_seconds=604800)
        },
        clock_floor=_CLOCK,
    )


class V04MigrationTests(unittest.TestCase):
    def test_converts_catalog_evidence_and_all_legacy_relationships(self) -> None:
        result = migrate()

        self.assertEqual(result.desired.library["owned-tool"].state, LibraryState.available)
        self.assertEqual(result.desired.library["owned-tool"].path, "owned-tool")
        self.assertEqual(result.desired.library["remote-tool"].revision, _REVISION)
        self.assertEqual(result.desired.library["remote-tool"].path, "skills/remote-tool")
        self.assertEqual(result.desired.library["retired-tool"].state, LibraryState.archived)
        self.assertEqual(result.desired.library["retired-tool"].former_names, ("old-retired-tool",))
        self.assertEqual(
            result.desired.library["retired-tool"].archive_reason, "Replaced by remote-tool."
        )
        self.assertEqual(result.desired.loadout.shared, ("owned-tool",))
        self.assertEqual(result.desired.loadout.additions[Harness.omp], ("remote-tool",))
        self.assertEqual(result.desired.loadout.additions[Harness.claude], ("remote-tool",))
        self.assertEqual(
            result.reviews.approvals[0].baseline_import_id, result.receipt.baseline_import_id
        )
        self.assertTrue(
            all(
                approval.baseline_import_id == result.receipt.baseline_import_id
                for approval in result.reviews.approvals
            )
        )
        self.assertEqual(result.observations.clock_floor, _CLOCK)
        self.assertEqual(result.observations.observations, ())
        self.assertEqual(result.receipt.collisions["owned-tool"].selected_provider, "william")
        self.assertEqual(
            parse_desired_bytes(canonical_desired_bytes(result.desired)), result.desired
        )
        self.assertEqual(
            parse_review_authority(serialize_review_authority(result.reviews)), result.reviews
        )
        self.assertEqual(
            parse_observation_state(serialize_observation_state(result.observations)),
            result.observations,
        )

    def test_is_deterministic_and_idempotent_for_equivalent_documents(self) -> None:
        catalog, evidence = legacy_documents()
        # Key order and whitespace may differ, but semantic receipt and generated states do not.
        equivalent_catalog = json.dumps(
            {
                "activation": json.loads(catalog)["activation"],
                "skills": json.loads(catalog)["skills"],
                "schemaVersion": 3,
            },
            separators=(",", ":"),
        ).encode()

        first = migrate(catalog, evidence)
        second = migrate(equivalent_catalog, evidence)

        self.assertEqual(first, second)
        self.assertEqual(serialize_receipt(first.receipt), serialize_receipt(second.receipt))
        self.assertEqual(
            first.receipt.subjects,
            tuple(sorted(first.receipt.subjects, key=lambda subject: subject.name)),
        )

    def test_accepts_a_v04_archived_git_skill_with_upstream_exact_evidence(self) -> None:
        catalog_bytes, evidence_bytes = legacy_documents()
        catalog = json.loads(catalog_bytes)
        evidence = json.loads(evidence_bytes)
        catalog["skills"]["remote-tool"]["state"] = "archived"
        catalog["activation"]["adapters"]["omp"] = []
        catalog["activation"]["adapters"]["claude"] = []
        evidence["skills"]["remote-tool"]["archiveReason"] = "Temporarily incompatible."

        result = migrate(
            json.dumps(catalog).encode(),
            json.dumps(evidence).encode(),
        )

        self.assertEqual(result.desired.library["remote-tool"].state, LibraryState.archived)
        self.assertEqual(
            result.desired.library["remote-tool"].archive_reason,
            "Temporarily incompatible.",
        )

    def test_requires_all_explicit_migration_inputs(self) -> None:
        catalog, evidence = legacy_documents()
        with self.assertRaises(LoadoutError):
            migrate_v04(
                catalog,
                evidence,
                owned_root="relative",
                git_sources={"upstream": GitMigrationInput(("skills",), 0)},
                clock_floor=_CLOCK,
            )
        with self.assertRaises(LoadoutError):
            migrate_v04(catalog, evidence, owned_root="/owned", git_sources={}, clock_floor=_CLOCK)
        with self.assertRaises(LoadoutError):
            migrate_v04(
                catalog,
                evidence,
                owned_root="/owned",
                git_sources={"upstream": GitMigrationInput(("skills",), -1)},
                clock_floor=_CLOCK,
            )

    def test_refuses_mismatches_unknown_fields_and_unresolved_collisions(self) -> None:
        catalog, evidence = legacy_documents()
        mismatched = json.loads(evidence)
        mismatched["skills"]["remote-tool"]["reviewedTreeSha256"] = _OWNED_TREE
        with self.assertRaises(LoadoutError):
            migrate(catalog, json.dumps(mismatched).encode())

        unknown = json.loads(evidence)
        unknown["providers"]["william"]["ignored"] = True
        with self.assertRaises(LoadoutError):
            migrate(catalog, json.dumps(unknown).encode())
        unknown_catalog = json.loads(catalog)
        unknown_catalog["ignored"] = True
        with self.assertRaises(LoadoutError):
            migrate(json.dumps(unknown_catalog).encode(), evidence)

        malformed_path = json.loads(evidence)
        malformed_path["skills"]["remote-tool"]["sourcePath"] = "../remote-tool"
        with self.assertRaises(LoadoutError):
            migrate(catalog, json.dumps(malformed_path).encode())

        unresolved = json.loads(evidence)
        unresolved["candidates"]["owned-tool"] = [
            {"provider": "alternative", "treeSha256": _OTHER_TREE},
            {"provider": "upstream", "treeSha256": _GIT_TREE},
        ]
        with self.assertRaises(LoadoutError):
            migrate(catalog, json.dumps(unresolved).encode())


if __name__ == "__main__":
    unittest.main()
