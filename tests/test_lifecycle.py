from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_loadout import manager as manager_module
from agent_loadout.documents import read_documents
from agent_loadout.errors import LoadoutError
from agent_loadout.filesystem import copy_tree, relative_link, tree_hash, write_bytes
from agent_loadout.legacy import legacy_snapshot, legacy_tree_hash
from agent_loadout.manager import LoadoutManager
from agent_loadout.model import publication_id
from agent_loadout.paths import LoadoutPaths
from agent_loadout.staging import PublicationSurface
from agent_loadout.transactions import (
    LifecycleLock,
    PublicationTransaction,
    backup_live_state,
)
from tests.support import build_environment, write_json


class LifecycleTests(unittest.TestCase):
    @staticmethod
    def _documents(paths: LoadoutPaths) -> tuple[dict[str, object], dict[str, object]]:
        catalog = json.loads(paths.catalog.read_text())
        evidence = json.loads(paths.evidence.read_text())
        return catalog, evidence

    @staticmethod
    def _write_documents(
        paths: LoadoutPaths, catalog: dict[str, object], evidence: dict[str, object]
    ) -> None:
        write_json(paths.catalog, catalog)
        write_json(paths.evidence, evidence)

    @staticmethod
    def _add_owned_skill(
        paths: LoadoutPaths,
        catalog: dict[str, object],
        evidence: dict[str, object],
        name: str,
        *,
        state: str,
        body: str,
    ) -> None:
        skill = paths.owned / name
        skill.mkdir()
        (skill / "SKILL.md").write_text(f"---\nname: {name}\n---\n\n{body}\n")
        digest = tree_hash(skill)
        catalog["skills"][name] = {
            "provider": "william",
            "treeSha256": digest,
            "state": state,
        }
        evidence["skills"][name] = {
            "reviewStatus": ("archived-incompatible" if state == "archived" else "owned-reviewed"),
            "reviewedTreeSha256": digest,
            **({"archiveReason": "retired"} if state == "archived" else {}),
        }

    @staticmethod
    def _native_claude_root(paths: LoadoutPaths) -> None:
        paths.claude.unlink()
        paths.claude.mkdir()
        relative_link(
            paths.claude / "demo",
            paths.bundles / "william" / "skills" / "demo",
        )

    def test_plan_reports_candidate_evidence_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory), candidate_drift=True)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                plan = LoadoutManager(paths).plan().to_dict()

            changes = plan["changes"]
            self.assertIsInstance(changes, dict)
            self.assertEqual(changes["candidateEvidence"], ["demo"])

    def test_plan_reports_noop_additions_and_removals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            before = tree_hash(paths.agents)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                initial = manager.plan().to_dict()["changes"]
                self.assertIsInstance(initial, dict)
                self.assertEqual(initial["bundleContent"], [])
                self.assertEqual(initial["bundleRemove"], [])
                self.assertEqual(tree_hash(paths.agents), before)

                catalog, evidence = self._documents(paths)
                self._add_owned_skill(
                    paths, catalog, evidence, "new-delta", state="active", body="new"
                )
                catalog["activation"]["adapters"]["omp"].append("new-delta")
                self._write_documents(paths, catalog, evidence)
                copy_tree(
                    paths.owned / "demo",
                    paths.bundles / "william" / "skills" / "retired",
                )

                changes = manager.plan().to_dict()["changes"]

            self.assertIsInstance(changes, dict)
            self.assertEqual(changes["bundleContent"], ["new-delta"])
            self.assertEqual(changes["bundleRemove"], ["retired"])
            self.assertEqual(changes["omp"], {"add": ["new-delta"], "remove": []})

    def test_apply_publishes_archived_bundles_and_effective_activation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            catalog, evidence = self._documents(paths)
            self._add_owned_skill(
                paths,
                catalog,
                evidence,
                "archived-gamma",
                state="archived",
                body="archived",
            )
            self._write_documents(paths, catalog, evidence)
            os.symlink(
                paths.owned / "archived-gamma",
                paths.bundles / "william" / "skills" / "archived-gamma",
            )
            manager = LoadoutManager(paths)

            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                result = manager.apply(manager.documents().publication_id)
                manager.verify()

            provider = paths.bundles / "william" / "skills"
            self.assertEqual(set(os.listdir(provider)), {"demo", "archived-gamma"})
            self.assertFalse((provider / "archived-gamma").is_symlink())
            self.assertEqual(manager.runtime.names(paths.shared, "shared"), frozenset({"demo"}))
            self.assertEqual(
                manager.runtime.names(paths.adapters / "omp", "OMP"),
                frozenset(),
            )
            self.assertEqual(
                manager.runtime.names(paths.adapters / "claude", "Claude"),
                frozenset({"demo"}),
            )
            self.assertIsInstance(result["transaction"], str)

    def test_hash_report_uses_structural_hash_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                manager = LoadoutManager(paths)
                report = manager.hashes()
                configured = manager.documents().catalog.skills["demo"].tree_sha256

            self.assertEqual(report.tree_hash_version, 2)
            self.assertEqual(report.skills, {"demo": configured})

    def test_each_partial_publication_can_recover_exact_preimage(self) -> None:
        surfaces = (
            PublicationSurface.BUNDLES,
            PublicationSurface.ADAPTERS,
            PublicationSurface.EVIDENCE,
        )
        for surface in surfaces:
            with self.subTest(surface=surface.value), tempfile.TemporaryDirectory() as directory:
                paths, bin_dir = build_environment(Path(directory))
                manager = LoadoutManager(paths)
                with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                    before = manager.runtime.snapshot()
                    publication_id = manager.documents().publication_id
                    with self.assertRaises(LoadoutError):
                        manager.apply(publication_id, fail_phase=surface.value)

                    transactions = [path for path in paths.transactions.iterdir() if path.is_dir()]
                    self.assertEqual(len(transactions), 1)
                    name = transactions[0].name
                    with self.assertRaisesRegex(LoadoutError, "no complete"):
                        manager.rollback_last(name)
                    result = manager.recover(name, name)

                    self.assertEqual(result["state"], "recovered")
                    self.assertEqual(manager.runtime.snapshot(), before)
                    manager.verify()

    def test_verify_rejects_unexpected_provider_and_wrong_claude_link(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                manager.apply(manager.documents().publication_id)
                provider = paths.bundles / "william"
                external = paths.agents / "external-provider"
                provider.rename(external)
                os.symlink(external, provider)
                with self.assertRaisesRegex(LoadoutError, "must be a real directory"):
                    manager.verify()

                provider.unlink()
                external.rename(provider)
                paths.claude.unlink()
                os.symlink("../.agents/skill-adapters/omp", paths.claude)
                with self.assertRaisesRegex(LoadoutError, "must link exactly"):
                    manager.verify()

    def test_apply_requires_exact_confirmation_expected_omp_and_exclusive_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                with self.assertRaisesRegex(LoadoutError, "exact publication identity"):
                    manager.apply("wrong")

                with (
                    LifecycleLock(paths),
                    self.assertRaisesRegex(LoadoutError, "another catalog lifecycle operation"),
                ):
                    manager.apply(manager.documents().publication_id)

                (bin_dir / "omp").write_text(
                    "#!/usr/bin/env python3\n"
                    "import json\n"
                    "print(json.dumps({'value': ['/wrong']}))\n"
                )
                with self.assertRaisesRegex(LoadoutError, "must equal"):
                    manager.apply(manager.documents().publication_id)

            self.assertFalse(paths.transactions.exists())

    def test_apply_rejects_desired_document_drift_during_staging(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            before = paths.live_catalog.read_bytes()
            original = manager_module.stage_publication

            def change_documents(*args: object, **kwargs: object) -> object:
                stage = original(*args, **kwargs)
                paths.catalog.write_text("{}\n")
                return stage

            with (
                patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}),
                patch.object(manager_module, "stage_publication", side_effect=change_documents),
                self.assertRaises(LoadoutError),
            ):
                manager.apply(manager.documents().publication_id)

            self.assertEqual(paths.live_catalog.read_bytes(), before)

    def test_rollback_uses_transaction_documents_after_desired_documents_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                before = manager.runtime.snapshot()
                applied = manager.apply(manager.documents().publication_id)
                transaction = applied["transaction"]
                self.assertIsInstance(transaction, str)
                paths.catalog.write_text("{}\n")
                paths.evidence.write_text("{}\n")
                rollback = manager.rollback_last(transaction)

                self.assertEqual(manager.runtime.snapshot(), before)

            self.assertEqual(rollback["state"], "rolled-back")

    def test_rollback_refuses_live_post_state_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                applied = manager.apply(manager.documents().publication_id)
                transaction = applied["transaction"]
                self.assertIsInstance(transaction, str)
                paths.live_catalog.write_text("{}\n")
                with self.assertRaises(LoadoutError):
                    manager.rollback_last(transaction)
                self.assertEqual(paths.live_catalog.read_bytes(), b"{}\n")

    def test_rollback_restores_native_claude_directory_and_second_apply_link_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            self._native_claude_root(paths)
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                before = manager.runtime.snapshot()
                first = manager.apply(manager.documents().publication_id)
                first_transaction = first["transaction"]
                self.assertIsInstance(first_transaction, str)
                self.assertTrue(paths.claude.is_symlink())
                manager.rollback_last(first_transaction)
                self.assertTrue(paths.claude.is_dir())
                self.assertEqual(
                    manager.runtime.names(paths.claude, "legacy Claude"),
                    frozenset({"demo"}),
                )
                self.assertEqual(manager.runtime.snapshot(), before)

                first = manager.apply(manager.documents().publication_id)
                second = manager.apply(manager.documents().publication_id)
                first_name = first["transaction"]
                second_name = second["transaction"]
                self.assertIsInstance(first_name, str)
                self.assertIsInstance(second_name, str)
                self.assertNotEqual(first_name, second_name)
                backup = paths.transactions / second_name / "claude-skills"
                self.assertTrue(os.path.lexists(backup))
                self.assertTrue(backup.is_symlink())
                self.assertFalse(backup.exists())
                manager.rollback_last(second_name)

            self.assertTrue(paths.claude.is_symlink())
            self.assertEqual(os.readlink(paths.claude), "../.agents/skill-adapters/claude")

    def test_legacy_complete_transaction_verifies_historical_hashes_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            self._native_claude_root(paths)
            (paths.adapters / "claude" / "demo").unlink()
            catalog, evidence = self._documents(paths)
            digest = legacy_tree_hash(paths.owned / "demo")
            catalog["skills"]["demo"]["treeSha256"] = digest
            evidence["skills"]["demo"]["reviewedTreeSha256"] = digest
            self._write_documents(paths, catalog, evidence)
            write_json(paths.live_catalog, catalog)
            write_json(paths.live_evidence, evidence)
            manager = LoadoutManager(paths)

            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                documents = read_documents(
                    paths.catalog,
                    paths.evidence,
                    catalog_description="legacy catalog",
                    evidence_description="legacy evidence",
                )
                before = legacy_snapshot(paths, manager.runtime)
                legacy_id = publication_id(
                    catalog,
                    evidence,
                    layout_version=1,
                    tree_hash_version=1,
                )
                transaction = PublicationTransaction.create(paths, legacy_id, before)
                backup_live_state(paths, transaction)
                write_bytes(
                    transaction.path / "published-skill-catalog.json",
                    documents.catalog_bytes,
                )
                write_bytes(
                    transaction.path / "published-skill-evidence.json",
                    documents.evidence_bytes,
                )
                verification = manager.runtime.verify(
                    documents,
                    catalog_bytes=documents.catalog_bytes,
                    evidence_bytes=documents.evidence_bytes,
                    layout_version=1,
                    tree_hash_version=1,
                ).to_dict()
                self.assertEqual(verification["publicationId"], legacy_id)
                self.assertNotIn("layoutVersion", verification)
                self.assertNotIn("treeHashVersion", verification)
                write_bytes(
                    transaction.path / "after.json",
                    (json.dumps({"after": verification}, sort_keys=True) + "\n").encode(),
                )
                transaction.manifest.tree_hash_version = None
                transaction.complete()

                result = manager.rollback_last(transaction.name)
                restored = legacy_snapshot(paths, manager.runtime)

            self.assertEqual(result["state"], "rolled-back")
            self.assertEqual(restored, before)

    def test_document_validation_preserves_activation_review_and_archive_invariants(self) -> None:
        cases = (
            (
                "archived activation",
                lambda catalog, evidence: catalog["skills"]["demo"].update({"state": "archived"}),
                "state and activation disagree",
            ),
            (
                "shared adapter overlap",
                lambda catalog, evidence: catalog["activation"]["adapters"]["omp"].append("demo"),
                "membership overlap",
            ),
            (
                "review digest",
                lambda catalog, evidence: evidence["skills"]["demo"].update(
                    {"reviewedTreeSha256": "0" * 64}
                ),
                "review evidence digest",
            ),
            (
                "former name collision",
                lambda catalog, evidence: evidence["skills"]["demo"].update(
                    {"formerNames": ["demo"]}
                ),
                "former name collision",
            ),
        )
        for name, mutate, message in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                paths, _ = build_environment(Path(directory))
                catalog, evidence = self._documents(paths)
                mutate(catalog, evidence)
                self._write_documents(paths, catalog, evidence)
                with self.assertRaisesRegex(LoadoutError, message):
                    LoadoutManager(paths).documents()


if __name__ == "__main__":
    unittest.main()
