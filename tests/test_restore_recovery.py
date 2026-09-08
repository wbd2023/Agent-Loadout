from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_loadout import manager as manager_module
from agent_loadout import transactions
from agent_loadout.errors import LoadoutError
from agent_loadout.filesystem import tree_hash
from agent_loadout.manager import LoadoutManager
from agent_loadout.transactions import (
    PublicationTransaction,
    TransactionManifest,
    TransactionState,
)
from tests.support import build_environment


class RestoreRecoveryTests(unittest.TestCase):
    def _failed_transaction(self, manager: LoadoutManager) -> str:
        publication_id = manager.documents().publication_id
        with self.assertRaises(LoadoutError):
            manager.apply(publication_id, fail_phase="adapters")
        transaction_paths = [path for path in manager.paths.transactions.iterdir() if path.is_dir()]
        self.assertEqual(len(transaction_paths), 1)
        return transaction_paths[0].name

    def test_manifest_rejects_noncurrent_tree_hash_versions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                transaction = PublicationTransaction.create(
                    paths, "transaction", manager.runtime.snapshot()
                )
            manifest = transaction.manifest.to_dict()

        for name, version, message in (
            ("missing", None, "treeHashVersion must be an integer"),
            ("old", 1, "treeHashVersion must be 2"),
            ("future", 3, "treeHashVersion must be 2"),
            ("boolean", True, "treeHashVersion must be an integer"),
        ):
            with self.subTest(name=name):
                invalid = dict(manifest)
                if version is None:
                    invalid.pop("treeHashVersion")
                else:
                    invalid["treeHashVersion"] = version

                with self.assertRaisesRegex(LoadoutError, message):
                    TransactionManifest.from_dict(invalid)

    def test_rollback_rejects_noncurrent_after_markers_before_restoration(self) -> None:
        cases = (
            ("old layout", "layoutVersion", 1, "after manifest layoutVersion must be 2"),
            ("missing layout", "layoutVersion", None, "after manifest layoutVersion must be 2"),
            ("old tree hash", "treeHashVersion", 1, "after manifest treeHashVersion must be 2"),
            (
                "missing tree hash",
                "treeHashVersion",
                None,
                "after manifest treeHashVersion must be 2",
            ),
            (
                "future tree hash",
                "treeHashVersion",
                3,
                "after manifest treeHashVersion must be 2",
            ),
            (
                "boolean tree hash",
                "treeHashVersion",
                True,
                "after manifest treeHashVersion must be 2",
            ),
        )
        for name, marker, value, message in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                paths, bin_dir = build_environment(Path(directory))
                manager = LoadoutManager(paths)
                with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                    applied = manager.apply(manager.documents().publication_id)
                    transaction_name = applied["transaction"]
                    self.assertIsInstance(transaction_name, str)
                    transaction = PublicationTransaction.load(paths.transactions / transaction_name)
                    after_path = transaction.path / "after.json"
                    after = json.loads(after_path.read_text())["after"]
                    if value is None:
                        after.pop(marker)
                    else:
                        after[marker] = value
                    after_path.write_text(json.dumps({"after": after}) + "\n")
                    before_rollback = manager.runtime.snapshot()

                    with self.assertRaisesRegex(LoadoutError, message):
                        manager.rollback_last(transaction_name)

                    self.assertEqual(manager.runtime.snapshot(), before_rollback)
                    manifest = PublicationTransaction.load(
                        paths.transactions / transaction_name
                    ).manifest
                    self.assertIsNone(manifest.restore_operation)

    def test_restore_failure_records_prefix_and_retry_finishes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                name = self._failed_transaction(manager)
                original = transactions.restore_publication
                calls = 0

                def fail_after_first_restore(*args: object) -> None:
                    nonlocal calls
                    original(*args)
                    calls += 1
                    if calls == 1:
                        raise LoadoutError("injected restore failure")

                with (
                    patch(
                        "agent_loadout.transactions.restore_publication",
                        side_effect=fail_after_first_restore,
                    ),
                    self.assertRaisesRegex(LoadoutError, "injected restore failure"),
                ):
                    manager.recover(name, name)

                transaction = PublicationTransaction.load(paths.transactions / name)
                self.assertEqual(transaction.manifest.state, TransactionState.RECOVERY_FAILED)
                self.assertEqual(transaction.manifest.restore_progress, ("bundles",))
                self.assertTrue(
                    any(
                        "recovered-post-state-" in path for path in transaction.manifest.stage_paths
                    )
                )

                result = manager.recover(name, name)
                self.assertEqual(result["state"], "recovered")
                manager.verify()

    def test_failed_rollback_can_resume_through_recover(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                result = manager.apply(manager.documents().publication_id)
                name = result["transaction"]
                self.assertIsInstance(name, str)
                original = transactions.restore_publication
                calls = 0

                def fail_after_first_restore(*args: object) -> None:
                    nonlocal calls
                    original(*args)
                    calls += 1
                    if calls == 1:
                        raise LoadoutError("injected rollback failure")

                with (
                    patch(
                        "agent_loadout.transactions.restore_publication",
                        side_effect=fail_after_first_restore,
                    ),
                    self.assertRaisesRegex(LoadoutError, "injected rollback failure"),
                ):
                    manager.rollback_last(name)

                transaction = PublicationTransaction.load(paths.transactions / name)
                self.assertEqual(transaction.manifest.state, TransactionState.ROLLBACK_FAILED)

                resumed = manager.recover(name, name)
                self.assertEqual(resumed["state"], "rolled-back")
                manager.verify()

    def test_interrupted_restore_prefix_can_resume(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                name = self._failed_transaction(manager)
                original = transactions.restore_publication
                calls = 0

                def interrupt_after_first_restore(*args: object) -> None:
                    nonlocal calls
                    original(*args)
                    calls += 1
                    if calls == 1:
                        raise KeyboardInterrupt

                with (
                    patch(
                        "agent_loadout.transactions.restore_publication",
                        side_effect=interrupt_after_first_restore,
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    manager.recover(name, name)

                transaction = PublicationTransaction.load(paths.transactions / name)
                self.assertEqual(transaction.manifest.state, TransactionState.FAILED)
                self.assertEqual(transaction.manifest.restore_progress, ("bundles",))

                result = manager.recover(name, name)
                self.assertEqual(result["state"], "recovered")
                manager.verify()

    def test_interruption_after_exchange_before_completion_record_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                before = manager.runtime.snapshot()
                skill_file = paths.owned / "demo" / "SKILL.md"
                skill_file.write_text("---\nname: demo\n---\nChanged source\n")
                digest = tree_hash(skill_file.parent)
                catalog = json.loads(paths.catalog.read_text())
                evidence = json.loads(paths.evidence.read_text())
                catalog["skills"]["demo"]["treeSha256"] = digest
                evidence["skills"]["demo"]["reviewedTreeSha256"] = digest
                paths.catalog.write_text(json.dumps(catalog) + "\n")
                paths.evidence.write_text(json.dumps(evidence) + "\n")
                publish = manager_module.atomic_publish

                def interrupt_after_exchange(*args: object) -> None:
                    publish(*args)
                    raise KeyboardInterrupt

                with (
                    patch.object(
                        manager_module, "atomic_publish", side_effect=interrupt_after_exchange
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    manager.apply(manager.documents().publication_id)
                self.assertNotEqual(manager.runtime.snapshot(), before)
                transaction = next(paths.transactions.iterdir())
                result = manager.recover(transaction.name, transaction.name)
                self.assertEqual(result["state"], "recovered")
                self.assertEqual(manager.runtime.snapshot(), before)

    def test_recovery_refuses_unrelated_live_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths, bin_dir = build_environment(Path(directory))
            manager = LoadoutManager(paths)
            with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                name = self._failed_transaction(manager)
                paths.live_catalog.write_text("{}\n")

                with self.assertRaises(LoadoutError):
                    manager.recover(name, name)
                self.assertEqual(paths.live_catalog.read_bytes(), b"{}\n")

    def test_restore_refuses_live_edits_during_backup_preflight(self) -> None:
        original = transactions.validate_restore_backups
        for operation in ("recover", "rollback"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                paths, bin_dir = build_environment(Path(directory))
                manager = LoadoutManager(paths)
                with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                    if operation == "recover":
                        name = self._failed_transaction(manager)
                    else:
                        name = manager.apply(manager.documents().publication_id)["transaction"]

                    def edit_during_preflight(*args: object) -> None:
                        original(*args)
                        args[0].live_catalog.write_bytes(b"concurrent live edit\n")

                    with (
                        patch.object(
                            transactions,
                            "validate_restore_backups",
                            side_effect=edit_during_preflight,
                        ),
                        self.assertRaises(LoadoutError),
                    ):
                        if operation == "recover":
                            manager.recover(name, name)
                        else:
                            manager.rollback_last(name)
                    self.assertEqual(paths.live_catalog.read_bytes(), b"concurrent live edit\n")
                    manifest = PublicationTransaction.load(paths.transactions / name).manifest
                    self.assertIsNone(manifest.restore_operation)

    def test_recovery_refuses_invalid_backups_before_restoring(self) -> None:
        for mutation in ("corrupt", "missing"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                paths, bin_dir = build_environment(Path(directory))
                manager = LoadoutManager(paths)
                with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
                    name = self._failed_transaction(manager)
                    transaction = PublicationTransaction.load(paths.transactions / name)
                    backup = transaction.path / "skill-catalog.json"
                    if mutation == "corrupt":
                        backup.write_bytes(b"corrupt")
                    else:
                        backup.unlink()
                    before_recovery = manager.runtime.snapshot()

                    with self.assertRaisesRegex(LoadoutError, "backups do not match"):
                        manager.recover(name, name)

                    self.assertEqual(manager.runtime.snapshot(), before_recovery)


if __name__ == "__main__":
    unittest.main()
