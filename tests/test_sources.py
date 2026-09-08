from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from agent_loadout.errors import LoadoutError
from agent_loadout.filesystem import tree_hash
from agent_loadout.model import GitProvider, ReviewStatus, Skill, SkillReview, SkillState
from agent_loadout.sources import GitSource


class GitSourceTests(unittest.TestCase):
    @staticmethod
    def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )

    def _source(self, root: Path) -> tuple[GitSource, Skill, SkillReview, Path]:
        self._git(root, "init", "-q")
        self._git(root, "config", "user.email", "test@example.com")
        self._git(root, "config", "user.name", "Test")
        self._git(root, "remote", "add", "origin", "https://example.invalid/skills.git")
        skill_root = root / "skills" / "demo"
        skill_root.mkdir(parents=True)
        (skill_root / "SKILL.md").write_text("---\nname: demo\n---\ncommitted\n")
        (skill_root / "script.sh").write_text("#!/bin/sh\nexit 0\n")
        (skill_root / "script.sh").chmod(0o755)
        self._git(root, "add", ".")
        self._git(root, "commit", "-qm", "test")
        revision = self._git(root, "rev-parse", "HEAD").stdout.strip()
        provider = GitProvider(
            "upstream",
            "https://example.invalid/skills.git",
            revision,
            "checkout",
        )
        source = GitSource(provider, root)
        digest = tree_hash(skill_root)
        skill = Skill("demo", "upstream", digest, SkillState.ACTIVE)
        review = SkillReview(
            "demo",
            ReviewStatus.UPSTREAM_EXACT,
            digest,
            "skills/demo",
            (),
            None,
        )
        return source, skill, review, skill_root

    def test_git_tree_enumeration_is_recursive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, skill, review, skill_root = self._source(root)
            (skill_root / "references").mkdir()
            (skill_root / "references" / "guide.md").write_text("guide\n")
            self._git(root, "add", ".")
            self._git(root, "commit", "-qm", "nested")
            revision = self._git(root, "rev-parse", "HEAD").stdout.strip()
            source.provider = GitProvider(
                "upstream",
                "https://example.invalid/skills.git",
                revision,
                "checkout",
            )
            tree = source._tree(revision, "skills/demo")

            self.assertIn("references/guide.md", tree.entries)
            skill = Skill("demo", "upstream", tree.sha256, SkillState.ACTIVE)
            review = SkillReview(
                "demo",
                ReviewStatus.UPSTREAM_EXACT,
                tree.sha256,
                "skills/demo",
                (),
                None,
            )
            source.validate(skill, review)

    def test_pinned_tree_ignores_worktree_and_ignored_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, skill, review, skill_root = self._source(root)
            expected = tree_hash(skill_root)
            tree = source._tree(source.provider.revision, review.source_path or "")
            (skill_root / "SKILL.md").write_text("---\nname: demo\n---\nworktree\n")
            (root / ".gitignore").write_text("ignored.txt\n")
            (root / "ignored.txt").write_text("ignored\n")
            destination = root / "published"
            tree.write(destination)

            self.assertEqual(tree.sha256, expected)
            self.assertEqual(tree_hash(destination), expected)
            self.assertIn(b"committed", (destination / "SKILL.md").read_bytes())
            source.validate(skill, review)

    def test_pinned_tree_rejects_symlinked_skill_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, _, review, skill_root = self._source(root)
            os.symlink("../../outside", skill_root / "escape")
            self._git(root, "add", "skills/demo/escape")
            self._git(root, "commit", "-qm", "symlink")
            revision = self._git(root, "rev-parse", "HEAD").stdout.strip()

            with self.assertRaisesRegex(LoadoutError, "link or unsupported"):
                source._tree(revision, review.source_path or "")

    def test_source_validation_rejects_replacement_refs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, _, review, _ = self._source(root)
            original = self._git(
                root,
                "rev-parse",
                f"{source.provider.revision}:{review.source_path}/SKILL.md",
            ).stdout.strip()
            replacement = subprocess.run(
                ["git", "hash-object", "-w", "--stdin"],
                cwd=root,
                check=True,
                input="malicious replacement\n",
                capture_output=True,
                text=True,
            ).stdout.strip()
            self._git(root, "replace", original, replacement)

            with self.assertRaisesRegex(LoadoutError, "replacement refs"):
                source.validate_provider()


if __name__ == "__main__":
    unittest.main()
