from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_loadout import catalog  # noqa: E402


class FakeOMP:
    def __init__(self, paths: catalog.Paths) -> None:
        self.paths = paths
        self.values = [str(paths.adapters / "omp")]

    def run(self, arguments: list[str], **kwargs: object) -> object:
        environment = kwargs["env"]  # type: ignore[index]
        assert environment["HOME"] == str(self.paths.home)
        assert environment["PI_CODING_AGENT_DIR"] == str(self.paths.omp_config.parent)
        assert "OMP_PROFILE" not in environment
        assert "PI_PROFILE" not in environment
        command = arguments[2:]
        if command == ["get", catalog.OMP_KEY, "--json"]:
            return catalog.subprocess.CompletedProcess(
                arguments,
                0,
                json.dumps({"value": self.values}),
                "",
            )
        return catalog.subprocess.CompletedProcess(arguments, 1, "", "unsupported command")


class CatalogLifecycleTest(unittest.TestCase):
    claude_root_target = "../.agents/skill-adapters/claude"

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.paths = catalog.Paths(
            self.home,
            self.root / "config",
            self.root / "state",
            self.root / "cache",
        )
        self.paths.config.mkdir(parents=True)
        self.paths.agents.mkdir(parents=True)
        self.paths.omp_config.parent.mkdir(parents=True)
        self.paths.omp_config.write_bytes(b"original OMP config\n")
        self.paths.claude.parent.mkdir(parents=True)
        for skill_name, body in (
            ("shared-alpha", "shared source"),
            ("extra-beta", "extra source"),
            ("archived-gamma", "archived source"),
        ):
            self.create_skill(self.paths.owned / skill_name, skill_name, body)
        self.desired = {
            "schemaVersion": 3,
            "skills": {
                skill_name: {
                    "provider": "william",
                    "treeSha256": catalog.tree_hash(self.paths.owned / skill_name),
                    "state": "archived" if skill_name == "archived-gamma" else "active",
                }
                for skill_name in ("shared-alpha", "extra-beta", "archived-gamma")
            },
            "activation": {
                "shared": ["shared-alpha"],
                "adapters": {
                    "omp": ["extra-beta"],
                    "claude": ["extra-beta"],
                },
            },
        }
        self.evidence = {
            "schemaVersion": 1,
            "providers": {"william": {"kind": "owned"}},
            "skills": {
                skill_name: {
                    "reviewStatus": (
                        "archived-incompatible"
                        if skill_name == "archived-gamma"
                        else "owned-reviewed"
                    ),
                    "reviewedTreeSha256": self.desired["skills"][skill_name]["treeSha256"],
                    **(
                        {"archiveReason": "synthetic archived skill"}
                        if skill_name == "archived-gamma"
                        else {}
                    ),
                }
                for skill_name in self.desired["skills"]
            },
            "candidates": {},
        }
        self.write_documents()
        self.paths.bundles.mkdir()
        provider = self.paths.bundles / "william" / "skills"
        provider.mkdir(parents=True)
        catalog.copy_tree(self.paths.owned / "shared-alpha", provider / "shared-alpha")
        os.symlink(self.paths.owned / "extra-beta", provider / "extra-beta")
        catalog.copy_tree(self.paths.owned / "archived-gamma", provider / "archived-gamma")
        self.paths.shared.mkdir()
        catalog.relative_link(
            self.paths.shared / "shared-alpha",
            provider / "shared-alpha",
        )
        (self.paths.adapters / "omp").mkdir(parents=True)
        catalog.relative_link(
            self.paths.adapters / "omp" / "extra-beta",
            provider / "extra-beta",
        )
        catalog.relative_link(
            self.paths.adapters / "omp" / "archived-gamma",
            provider / "archived-gamma",
        )
        self.paths.claude.mkdir()
        catalog.relative_link(
            self.paths.claude / "extra-beta",
            provider / "extra-beta",
        )
        self.paths.live_catalog.write_text('{"schemaVersion":2}\n')
        self.omp = FakeOMP(self.paths)

    def tearDown(self) -> None:
        self.temp.cleanup()

    @staticmethod
    def create_skill(root: Path, skill_name: str, body: str) -> None:
        root.mkdir(parents=True)
        (root / "SKILL.md").write_text(f"---\nname: {skill_name}\n---\n{body}\n")

    def write_documents(self) -> None:
        self.paths.catalog.write_text(json.dumps(self.desired, indent=2) + "\n")
        self.paths.evidence.write_text(json.dumps(self.evidence, indent=2) + "\n")

    def cli_patch(self) -> object:
        return patch.object(catalog.subprocess, "run", side_effect=self.omp.run)

    def apply(self, fail_phase: str | None = None) -> dict:
        identity = catalog.publication_id(self.desired, self.evidence)
        with self.cli_patch():
            return catalog.apply(identity, self.paths, fail_phase)

    def assert_native_claude_root_link(self) -> None:
        self.assertTrue(self.paths.claude.is_symlink())
        self.assertEqual(self.claude_root_target, os.readlink(self.paths.claude))

    def test_validate_and_plan_are_read_only(self) -> None:
        before = catalog.tree_hash(self.paths.agents)
        with self.cli_patch():
            result = catalog.plan(self.paths)
        self.assertEqual(before, catalog.tree_hash(self.paths.agents))
        self.assertEqual(["archived-gamma"], result["changes"]["omp"]["remove"])
        self.assertEqual(["shared-alpha"], result["changes"]["claude"]["add"])
        self.assertTrue(result["changes"]["runtimeLayout"])
        self.assertEqual(
            ["skill-catalog schema 2 -> 3", "create skill-evidence.json"],
            result["changes"]["documents"],
        )

    def test_plan_reports_new_and_removed_bundle_names(self) -> None:
        self.create_skill(
            self.paths.owned / "new-delta",
            "new-delta",
            "new source",
        )
        new_hash = catalog.tree_hash(self.paths.owned / "new-delta")
        self.desired["skills"]["new-delta"] = {
            "provider": "william",
            "treeSha256": new_hash,
            "state": "active",
        }
        self.desired["activation"]["adapters"]["omp"].append("new-delta")
        self.evidence["skills"]["new-delta"] = {
            "reviewStatus": "owned-reviewed",
            "reviewedTreeSha256": new_hash,
        }
        del self.desired["skills"]["archived-gamma"]
        del self.evidence["skills"]["archived-gamma"]
        self.write_documents()
        with self.cli_patch():
            result = catalog.plan(self.paths)
        self.assertIn("new-delta", result["changes"]["bundleContent"])
        self.assertEqual(
            ["archived-gamma"],
            result["changes"]["bundleRemove"],
        )
        self.assertEqual(["new-delta"], result["changes"]["omp"]["add"])

    def test_apply_publishes_exact_effective_sets_and_real_bundles(self) -> None:
        result = self.apply()
        self.assertEqual(
            {"shared-alpha"},
            catalog.runtime_names(self.paths.shared, "shared"),
        )
        self.assertEqual(
            {"extra-beta"},
            catalog.runtime_names(self.paths.adapters / "omp", "omp"),
        )
        self.assertEqual(
            {"shared-alpha", "extra-beta"},
            catalog.runtime_names(self.paths.adapters / "claude", "claude"),
        )
        self.assert_native_claude_root_link()
        self.assertEqual(
            self.paths.adapters / "claude",
            self.paths.claude.resolve(),
        )
        self.assertTrue(
            (self.paths.bundles / "william" / "skills" / "extra-beta").is_dir()
        )
        self.assertFalse(
            (self.paths.bundles / "william" / "skills" / "extra-beta").is_symlink()
        )
        transaction = self.paths.backups / result["transaction"]
        manifest = catalog.transaction_manifest(transaction)
        self.assertEqual("complete", manifest["state"])

    def test_verify_matches_completed_publication(self) -> None:
        result = self.apply()
        with self.cli_patch():
            verified = catalog.verify(self.paths)
        self.assertEqual(result["publicationId"], verified["publicationId"])
        self.assertEqual(result["after"], verified)

    def test_verify_rejects_unexpected_bundle_skill(self) -> None:
        self.apply()
        self.create_skill(
            self.paths.bundles / "william" / "skills" / "unexpected",
            "unexpected",
            "unexpected",
        )
        with self.cli_patch():
            with self.assertRaisesRegex(
                catalog.CatalogError,
                "bundle skills differ",
            ):
                catalog.verify(self.paths)

    def test_verify_rejects_symlinked_provider_directory(self) -> None:
        self.apply()
        provider = self.paths.bundles / "william"
        external = self.paths.agents / "external-provider"
        provider.rename(external)
        os.symlink(external, provider)
        with self.cli_patch():
            with self.assertRaisesRegex(
                catalog.CatalogError,
                "must be a real directory",
            ):
                catalog.verify(self.paths)

    def test_rollback_restores_first_legacy_claude_directory_and_reapply_works(self) -> None:
        result = self.apply()
        self.assert_native_claude_root_link()
        with self.cli_patch():
            rolled_back = catalog.rollback_last(result["transaction"], self.paths)
        self.assertEqual("rolled-back", rolled_back["state"])
        self.assertFalse(self.paths.claude.is_symlink())
        self.assertTrue(self.paths.claude.is_dir())
        self.assertEqual(
            {"extra-beta"},
            catalog.runtime_names(self.paths.claude, "legacy Claude skills"),
        )
        self.assertFalse(self.paths.live_evidence.exists())
        self.assertEqual(b'{"schemaVersion":2}\n', self.paths.live_catalog.read_bytes())
        self.assertTrue(
            (self.paths.bundles / "william" / "skills" / "extra-beta").is_symlink()
        )
        reapplied = self.apply()
        self.assertNotEqual(result["transaction"], reapplied["transaction"])
        self.assert_native_claude_root_link()

    def test_second_apply_accepts_linked_claude_root(self) -> None:
        first = self.apply()
        self.assert_native_claude_root_link()
        second = self.apply()
        self.assertNotEqual(first["transaction"], second["transaction"])
        self.assertEqual(first["publicationId"], second["publicationId"])
        self.assert_native_claude_root_link()
        self.assertEqual(
            {"shared-alpha", "extra-beta"},
            catalog.runtime_names(self.paths.adapters / "claude", "Claude adapter"),
        )

    def test_rollback_from_second_publication_restores_dangling_backup_link(self) -> None:
        self.apply()
        second = self.apply()
        transaction = self.paths.backups / second["transaction"]
        backup_root = transaction / "claude-skills"
        self.assertTrue(os.path.lexists(backup_root))
        self.assertTrue(backup_root.is_symlink())
        self.assertFalse(backup_root.exists())
        self.assertEqual(self.claude_root_target, os.readlink(backup_root))
        with self.cli_patch():
            rolled_back = catalog.rollback_last(second["transaction"], self.paths)
        self.assertEqual("rolled-back", rolled_back["state"])
        self.assert_native_claude_root_link()
        self.assertEqual(
            self.paths.adapters / "claude",
            self.paths.claude.resolve(),
        )

    def test_validate_live_rejects_wrong_or_escaping_claude_root_link(self) -> None:
        for target in (
            "../.agents/skill-adapters/omp",
            "../../outside",
        ):
            with self.subTest(target=target):
                self.apply()
                self.paths.claude.unlink()
                os.symlink(target, self.paths.claude)
                with self.cli_patch():
                    with self.assertRaises(catalog.CatalogError):
                        catalog.validate_live(self.paths, self.desired, self.evidence)
                self.paths.claude.unlink()
                os.symlink(self.claude_root_target, self.paths.claude)

    def test_publication_identity_distinguishes_layout_versions(self) -> None:
        legacy = catalog.publication_id(
            self.desired,
            self.evidence,
            layout_version=1,
        )
        current = catalog.publication_id(self.desired, self.evidence)
        self.assertEqual(
            catalog.digest({"catalog": self.desired, "evidence": self.evidence}),
            legacy,
        )
        self.assertNotEqual(legacy, current)

    def test_rollback_accepts_legacy_after_manifest(self) -> None:
        transaction = self.paths.backups / "legacy-after-manifest"
        with self.cli_patch():
            before = catalog.preimage(self.paths)
            manifest = catalog.backup(self.paths, before, transaction)
        (self.paths.bundles / "william" / "skills" / "extra-beta").unlink()
        catalog.copy_tree(
            self.paths.owned / "extra-beta",
            self.paths.bundles / "william" / "skills" / "extra-beta",
        )
        (self.paths.adapters / "omp" / "archived-gamma").unlink()
        catalog.relative_link(
            self.paths.claude / "shared-alpha",
            self.paths.bundles / "william" / "skills" / "shared-alpha",
        )
        catalog.replace_bytes(
            self.paths.live_catalog,
            catalog.read_bytes(self.paths.catalog, "desired catalog"),
        )
        catalog.write_bytes(
            self.paths.live_evidence,
            catalog.read_bytes(self.paths.evidence, "catalog evidence"),
        )
        catalog.build_links(
            self.paths.adapters / "claude",
            self.desired["activation"]["adapters"]["claude"],
            self.desired,
            self.paths.bundles,
        )
        with self.cli_patch():
            legacy_after = catalog.validate_live(
                self.paths,
                self.desired,
                self.evidence,
                layout_version=1,
            )
        self.assertNotIn("layoutVersion", legacy_after)
        catalog.write_bytes(
            transaction / "published-skill-catalog.json",
            catalog.read_bytes(self.paths.catalog, "desired catalog"),
        )
        catalog.write_bytes(
            transaction / "published-skill-evidence.json",
            catalog.read_bytes(self.paths.evidence, "catalog evidence"),
        )
        catalog.write_bytes(
            transaction / "after.json",
            catalog.canonical({"after": legacy_after}) + b"\n",
        )
        catalog.record(transaction, manifest, "complete", state="complete")
        with self.cli_patch():
            rolled_back = catalog.rollback_last(transaction.name, self.paths)
        self.assertEqual("rolled-back", rolled_back["state"])
        self.assertFalse(self.paths.claude.is_symlink())
        self.assertEqual(
            {"extra-beta"},
            catalog.runtime_names(self.paths.claude, "legacy Claude skills"),
        )

    def test_failure_retains_transaction_and_refuses_rollback(self) -> None:
        with self.assertRaisesRegex(catalog.CatalogError, "recovery retained"):
            self.apply("shared")
        transaction = next(self.paths.backups.iterdir())
        self.assertEqual("failed", catalog.transaction_manifest(transaction)["state"])
        with self.cli_patch():
            with self.assertRaisesRegex(catalog.CatalogError, "no complete"):
                catalog.rollback_last(transaction.name, self.paths)

    def test_rollback_refuses_live_drift(self) -> None:
        result = self.apply()
        self.paths.live_catalog.write_text("{}\n")
        with self.cli_patch():
            with self.assertRaisesRegex(catalog.CatalogError, "live catalog differs"):
                catalog.rollback_last(result["transaction"], self.paths)

    def test_rollback_uses_transaction_docs_after_desired_changes(self) -> None:
        result = self.apply()
        self.paths.catalog.write_text("{}\n")
        self.paths.evidence.write_text("{}\n")
        with self.cli_patch():
            rolled_back = catalog.rollback_last(
                result["transaction"],
                self.paths,
            )
        self.assertEqual("rolled-back", rolled_back["state"])
        self.assertEqual(b'{"schemaVersion":2}\n', self.paths.live_catalog.read_bytes())

    def test_apply_rejects_desired_document_change_during_staging(self) -> None:
        original = catalog.build_staged

        def changing_build(*args: object, **kwargs: object) -> None:
            original(*args, **kwargs)
            self.paths.catalog.write_text("{}\n")

        identity = catalog.publication_id(self.desired, self.evidence)
        with (
            self.cli_patch(),
            patch.object(catalog, "build_staged", side_effect=changing_build),
        ):
            with self.assertRaisesRegex(
                catalog.CatalogError,
                "desired publication changed",
            ):
                catalog.apply(identity, self.paths)
        self.assertEqual(b'{"schemaVersion\":2}\n', self.paths.live_catalog.read_bytes())

    def test_apply_rejects_unexpected_omp_configuration(self) -> None:
        self.omp.values = [str(self.paths.shared)]
        identity = catalog.publication_id(self.desired, self.evidence)
        with self.cli_patch():
            with self.assertRaisesRegex(
                catalog.CatalogError,
                "must equal",
            ):
                catalog.apply(identity, self.paths)
        self.assertFalse(self.paths.backups.exists())

    def test_lifecycle_lock_rejects_concurrent_publication(self) -> None:
        lock = catalog.acquire_lock(self.paths)
        try:
            identity = catalog.publication_id(self.desired, self.evidence)
            with self.cli_patch():
                with self.assertRaisesRegex(
                    catalog.CatalogError,
                    "another catalog lifecycle operation",
                ):
                    catalog.apply(identity, self.paths)
        finally:
            catalog.release_lock(lock)

    def test_archived_skill_cannot_be_active(self) -> None:
        self.desired["activation"]["adapters"]["omp"].append("archived-gamma")
        self.write_documents()
        with self.assertRaisesRegex(catalog.CatalogError, "state and activation disagree"):
            catalog.validate_documents(self.paths)

    def test_shared_and_adapter_overlap_is_rejected(self) -> None:
        self.desired["activation"]["adapters"]["omp"].append("shared-alpha")
        self.write_documents()
        with self.assertRaisesRegex(catalog.CatalogError, "membership overlap"):
            catalog.validate_documents(self.paths)

    def test_review_must_bind_to_catalog_digest(self) -> None:
        self.evidence["skills"]["extra-beta"]["reviewedTreeSha256"] = "0" * 64
        self.write_documents()
        with self.assertRaisesRegex(catalog.CatalogError, "review evidence digest"):
            catalog.validate_documents(self.paths)

    def test_former_name_collision_is_rejected(self) -> None:
        self.evidence["skills"]["extra-beta"]["formerNames"] = ["shared-alpha"]
        self.write_documents()
        with self.assertRaisesRegex(catalog.CatalogError, "former name collision"):
            catalog.validate_documents(self.paths)

    def test_apply_requires_exact_publication_identity(self) -> None:
        with self.assertRaisesRegex(catalog.CatalogError, "exact publication identity"):
            catalog.apply("wrong", self.paths)

class GitTreeSourceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paths = catalog.Paths(
            self.root / "home",
            self.root / "config",
            self.root / "state",
            self.root / "cache",
        )
        self.repository = self.paths.sources / "upstream"
        self.repository.mkdir(parents=True)
        self.git("init")
        self.git("config", "user.name", "Catalog Test")
        self.git("config", "user.email", "catalog@example.invalid")
        self.git("remote", "add", "origin", "https://example.invalid/skills.git")
        self.skill = self.repository / "skills" / "sample"
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text(
            "---\nname: sample\n---\ncommitted\n"
        )
        (self.skill / "script.sh").write_text("#!/bin/sh\nexit 0\n")
        (self.skill / "script.sh").chmod(0o755)
        self.git("add", ".")
        self.git("commit", "-m", "source")
        self.revision = self.git("rev-parse", "HEAD").stdout.strip()
        self.expected_hash = catalog.tree_hash(self.skill)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.repository,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def test_pinned_tree_ignores_worktree_and_ignored_changes(self) -> None:
        (self.skill / "SKILL.md").write_text(
            "---\nname: sample\n---\nworktree change\n"
        )
        (self.repository / ".gitignore").write_text("ignored.txt\n")
        (self.repository / "ignored.txt").write_text("ignored change\n")
        entries = catalog.git_tree_entries(
            self.repository,
            self.revision,
            "skills/sample",
        )
        self.assertEqual(self.expected_hash, catalog.entries_hash(entries))
        destination = self.root / "published"
        catalog.write_entries(entries, destination)
        self.assertEqual(self.expected_hash, catalog.tree_hash(destination))
        self.assertIn(b"committed", (destination / "SKILL.md").read_bytes())

    def test_pinned_tree_rejects_symlinked_skill_content(self) -> None:
        os.symlink("../../outside", self.skill / "escape")
        self.git("add", "skills/sample/escape")
        self.git("commit", "-m", "symlink")
        revision = self.git("rev-parse", "HEAD").stdout.strip()
        with self.assertRaisesRegex(catalog.CatalogError, "link or unsupported"):
            catalog.git_tree_entries(
                self.repository,
                revision,
                "skills/sample",
            )

    def test_source_validation_rejects_replacement_refs(self) -> None:
        original = self.git(
            "rev-parse",
            f"{self.revision}:skills/sample/SKILL.md",
        ).stdout.strip()
        replacement = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=self.repository,
            check=True,
            input="malicious replacement\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        self.git("replace", original, replacement)
        source_catalog = {
            "skills": {
                "sample": {
                    "provider": "upstream",
                    "treeSha256": self.expected_hash,
                }
            }
        }
        source_evidence = {
            "providers": {
                "upstream": {
                    "kind": "git",
                    "repository": "https://example.invalid/skills.git",
                    "revision": self.revision,
                    "checkout": "upstream",
                }
            },
            "skills": {
                "sample": {
                    "sourcePath": "skills/sample",
                }
            },
        }
        with self.assertRaisesRegex(catalog.CatalogError, "replacement refs"):
            catalog.validate_sources(
                self.paths,
                source_catalog,
                source_evidence,
            )


class PackagingTest(unittest.TestCase):
    def test_relative_xdg_value_uses_default(self) -> None:
        default = Path("/home/test/.config")
        with patch.dict(
            catalog.os.environ,
            {"XDG_CONFIG_HOME": "relative/config"},
        ):
            self.assertEqual(
                default,
                catalog.xdg_path("XDG_CONFIG_HOME", default),
            )

    def test_absolute_xdg_value_is_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.dict(
                catalog.os.environ,
                {"XDG_CONFIG_HOME": str(root)},
            ):
                self.assertEqual(
                    root.resolve(),
                    catalog.xdg_path("XDG_CONFIG_HOME", Path("/fallback")),
                )

    def test_installed_schemas_are_package_resources(self) -> None:
        for kind in ("catalog", "evidence"):
            document = json.loads(catalog.schema_bytes(kind))
            self.assertEqual(
                "https://json-schema.org/draft/2020-12/schema",
                document["$schema"],
            )

    def test_cli_exposes_apply_command(self) -> None:
        result = {
            "publicationId": "test",
            "transaction": "test-transaction",
        }
        with (
            patch.object(catalog, "apply", return_value=result) as applied,
            patch("builtins.print"),
        ):
            self.assertEqual(
                0,
                catalog.main(["apply", "--confirm", "test"]),
            )
        applied.assert_called_once_with("test")



if __name__ == "__main__":
    unittest.main()
