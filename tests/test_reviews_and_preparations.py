"""
Tests for Review authority, sticky revocations, Skill diffs, and Preparations.
"""

import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from agent_loadout.core.config import parse_desired, parse_locations
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.model import (
    DesiredPolicy,
    DirectoryProvenance,
    GitProvenance,
    MachineBindings,
    SkillSubject,
    TreeIdentity,
)
from agent_loadout.core.paths import ResolvedPaths, resolve_paths
from agent_loadout.review.diff import diff_skill_trees
from agent_loadout.review.preparations import (
    ApprovalResult,
    Preparation,
    PreparedSkill,
    SkillComparison,
    approve_preparation,
    load_preparation,
    prepare_directory,
    propose_desired,
    resolve_selection,
)
from agent_loadout.review.reviews import (
    ApprovalFact,
    RevocationFact,
    append_approvals,
    append_revocation,
    encode_reviews,
    load_reviews,
    parse_reviews,
)
from agent_loadout.storage.locks import LockGuard, hold_locks


def _isolated_paths(root: Path) -> ResolvedPaths:
    paths = resolve_paths(
        {
            "HOME": str(root / "home"),
            "XDG_CONFIG_HOME": str(root / "cfg"),
            "XDG_STATE_HOME": str(root / "state"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_DATA_HOME": str(root / "data"),
        }
    )
    assert isinstance(paths, ResolvedPaths)
    return paths


class ReviewsTests(unittest.TestCase):
    def test_approvals_roundtrip_and_sticky_revocations_override_approvals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = _isolated_paths(Path(directory).resolve())
            subject = SkillSubject(
                name="alpha",
                provider="local",
                provenance=DirectoryProvenance("/srv/skills", "alpha"),
                tree=TreeIdentity(3, "a" * 64),
            )
            fact = ApprovalFact(
                subject=subject,
                preparation_id="1" * 64,
                recorded_at="2026-12-03T00:00:00Z",
            )

            with hold_locks(paths) as guard:
                assert isinstance(guard, LockGuard)
                added = append_approvals(guard, [fact])
                assert not isinstance(added, LoadoutError)
                authority, pairs = added
                self.assertEqual(pairs, ((subject, fact.approval_id),))

                # Retrying the same approval reuses the original ID without duplicating.
                retried = append_approvals(guard, [fact])
                assert not isinstance(retried, LoadoutError)
                self.assertEqual(retried[1], pairs)
                self.assertEqual(len(retried[0].approvals), 1)

                authorised = authority.authorise({"alpha": subject})
                assert not isinstance(authorised, LoadoutError)
                self.assertEqual(dict(authorised), {"alpha": fact.approval_id})

                # Roundtrip parsing preserves exact facts.
                reparsed = parse_reviews(encode_reviews(authority))
                self.assertEqual(reparsed, authority)

                # Revocation permanently blocks even an already-approved tree.
                revoked_authority = append_revocation(
                    guard,
                    RevocationFact(
                        tree=subject.tree,
                        reason="compromised",
                        recorded_at="2026-12-03T01:00:00Z",
                    ),
                )
                assert not isinstance(revoked_authority, LoadoutError)
                refused = revoked_authority.authorise({"alpha": subject})
                assert isinstance(refused, LoadoutError)
                self.assertEqual(refused.code, ErrorCode.REVOKED)

                loaded = load_reviews(paths.reviews_path)
                self.assertEqual(loaded, revoked_authority)


class DiffAndPreparationTests(unittest.TestCase):
    def test_provenance_compares_every_git_revision_digit_independently_of_content(self) -> None:
        def subject(suffix: str, digest: str) -> SkillSubject:
            return SkillSubject(
                "alpha",
                "upstream",
                GitProvenance("https://example.org/repo", "a" * 39 + suffix, "alpha"),
                TreeIdentity(3, digest * 64),
            )

        installed = subject("1", "b")
        for suffix, digest, status in (
            ("1", "b", "unchanged"),
            ("2", "b", "relocated"),
            ("1", "c", "changed"),
            ("2", "c", "changed+relocated"),
        ):
            candidate = PreparedSkill("alpha", "key", subject(suffix, digest))
            self.assertEqual(SkillComparison(candidate, installed, ()).status, status)

    def test_diff_detects_text_mode_and_binary_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            before = root / "before"
            after = root / "after"
            before.mkdir()
            after.mkdir()

            (before / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nOld line\n")
            (after / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nNew line\n")
            (before / "run.sh").write_bytes(b"echo hi\n")
            (after / "run.sh").write_bytes(b"echo hi\n")
            os.chmod(before / "run.sh", 0o644)
            os.chmod(after / "run.sh", 0o755)
            (after / "blob.bin").write_bytes(b"\x00\xff\xfe")

            changes = {item.path: item for item in diff_skill_trees(before, after)}
            self.assertEqual(changes["SKILL.md"].kind, "modified")
            assert changes["SKILL.md"].text_diff is not None
            self.assertIn("-Old line", changes["SKILL.md"].text_diff)
            self.assertIn("+New line", changes["SKILL.md"].text_diff)
            self.assertEqual(changes["run.sh"].kind, "mode_only")
            self.assertTrue(changes["blob.bin"].binary_or_unsafe)

    def test_prepare_approve_by_name_and_opt_in_write_desired(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = _isolated_paths(root)
            paths.config_root.mkdir(parents=True)

            source = root / "source"
            (source / "alpha").mkdir(parents=True)
            (source / "alpha" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nHello\n")

            desired_doc: dict[str, object] = {
                "schema_version": 2,
                "sources": {"local": {"kind": "directory"}},
                "library": {},
                "loadout": {"shared": [], "additions": {}},
            }
            locations_doc = {
                "schema_version": 2,
                "directory_roots": {"local": str(source)},
                "harness_bindings": {},
            }
            paths.desired_path.write_bytes(json.dumps(desired_doc).encode("utf-8"))
            desired = parse_desired(paths.desired_path.read_bytes())
            assert isinstance(desired, DesiredPolicy)
            locations = parse_locations(json.dumps(locations_doc), desired)
            assert isinstance(locations, MachineBindings)

            fixed_now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)
            with hold_locks(paths) as guard:
                assert isinstance(guard, LockGuard)
                prep = prepare_directory(guard, desired, locations, "local", now=fixed_now)
                assert isinstance(prep, Preparation), prep
                self.assertEqual(len(prep.skills), 1)
                self.assertEqual(prep.skills[0].subject.name, "alpha")

                loaded = load_preparation(paths, prep.preparation_id)
                assert isinstance(loaded, Preparation), loaded
                self.assertEqual(loaded.preparation_id, prep.preparation_id)

                # Approve by clean skill name with opt-in --write-desired.
                approved = approve_preparation(
                    guard,
                    desired,
                    locations,
                    prep.preparation_id,
                    ["alpha"],
                    write_desired=True,
                    now=fixed_now,
                )
                assert isinstance(approved, ApprovalResult), approved
                self.assertTrue(approved.wrote_desired)

                reread = parse_desired(paths.desired_path.read_bytes())
                assert isinstance(reread, DesiredPolicy), reread
                self.assertIn("alpha", reread.providers["local"].entries)

    def test_ambiguous_skill_name_requires_relative_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = _isolated_paths(root)
            source = root / "source"
            for rel in ("one", "two"):
                (source / rel).mkdir(parents=True)
                (source / rel / "SKILL.md").write_bytes(b"---\nname: dup\n---\nSame\n")

            desired = parse_desired(
                json.dumps(
                    {
                        "schema_version": 2,
                        "sources": {"local": {"kind": "directory"}},
                        "library": {},
                        "loadout": {"shared": [], "additions": {}},
                    }
                )
            )
            assert isinstance(desired, DesiredPolicy)
            locations = parse_locations(
                json.dumps(
                    {
                        "schema_version": 2,
                        "directory_roots": {"local": str(source)},
                        "harness_bindings": {},
                    }
                ),
                desired,
            )
            assert isinstance(locations, MachineBindings)

            with hold_locks(paths) as guard:
                assert isinstance(guard, LockGuard)
                prep = prepare_directory(guard, desired, locations, "local")
                assert isinstance(prep, Preparation), prep

                ambiguous = resolve_selection(prep, ["dup"])
                assert isinstance(ambiguous, LoadoutError)
                self.assertEqual(ambiguous.code, ErrorCode.INVALID_POLICY)

                exact = resolve_selection(prep, ["one"])
                assert not isinstance(exact, LoadoutError), exact
                self.assertEqual(exact[0].path, "one")

    def test_cross_match_between_skill_name_and_other_skill_path_is_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = _isolated_paths(root)
            source = root / "source"
            (source / "nested" / "a").mkdir(parents=True)
            (source / "nested" / "a" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nSkill A\n")
            (source / "alpha").mkdir(parents=True)
            (source / "alpha" / "SKILL.md").write_bytes(b"---\nname: beta\n---\nSkill B\n")

            desired = parse_desired(
                json.dumps(
                    {
                        "schema_version": 2,
                        "sources": {"local": {"kind": "directory"}},
                        "library": {},
                        "loadout": {"shared": [], "additions": {}},
                    }
                )
            )
            assert isinstance(desired, DesiredPolicy)
            locations = parse_locations(
                json.dumps(
                    {
                        "schema_version": 2,
                        "directory_roots": {"local": str(source)},
                        "harness_bindings": {},
                    }
                ),
                desired,
            )
            assert isinstance(locations, MachineBindings)

            with hold_locks(paths) as guard:
                assert isinstance(guard, LockGuard)
                prep = prepare_directory(guard, desired, locations, "local")
                assert isinstance(prep, Preparation), prep

                ambiguous = resolve_selection(prep, ["alpha"])
                assert isinstance(ambiguous, LoadoutError)
                self.assertEqual(ambiguous.code, ErrorCode.INVALID_POLICY)

                by_path = resolve_selection(prep, ["nested/a"])
                assert not isinstance(by_path, LoadoutError), by_path
                self.assertEqual(by_path[0].subject.name, "alpha")

                by_name = resolve_selection(prep, ["beta"])
                assert not isinstance(by_name, LoadoutError), by_name
                self.assertEqual(by_name[0].path, "alpha")

                # Explicit ./<path> disambiguates even when path collides with another Skill's name.
                explicit_path = resolve_selection(prep, ["./alpha"])
                assert not isinstance(explicit_path, LoadoutError), explicit_path
                self.assertEqual(explicit_path[0].subject.name, "beta")
                self.assertEqual(explicit_path[0].path, "alpha")

    def test_propose_desired_expose_moves_between_additions_and_shared_and_validates(self) -> None:
        desired = parse_desired(
            json.dumps(
                {
                    "schema_version": 2,
                    "sources": {"local": {"kind": "directory"}},
                    "library": {
                        "alpha": {
                            "provider": "local",
                            "path": "alpha",
                            "tree_sha256": "a" * 64,
                            "state": "available",
                        },
                        "old": {
                            "provider": "local",
                            "path": "old",
                            "tree_sha256": "b" * 64,
                            "state": "archived",
                            "archive_reason": "retired",
                        },
                    },
                    "loadout": {"shared": [], "additions": {"claude": ["alpha"]}},
                }
            )
        )
        assert isinstance(desired, DesiredPolicy)
        alpha_sub = SkillSubject(
            name="alpha",
            provider="local",
            provenance=DirectoryProvenance("/srv/skills", "alpha"),
            tree=TreeIdentity(3, "c" * 64),
        )
        old_sub = SkillSubject(
            name="old",
            provider="local",
            provenance=DirectoryProvenance("/srv/skills", "old"),
            tree=TreeIdentity(3, "b" * 64),
        )

        locations = MachineBindings(directory_roots={"local": "/srv/skills"}, harness_bindings={})

        # Exposing in shared promotes alpha out of additions.claude.
        to_shared = propose_desired(desired, locations, [alpha_sub], expose="shared")
        assert isinstance(to_shared, DesiredPolicy), to_shared
        self.assertEqual(to_shared.loadout.shared, ("alpha",))
        self.assertEqual(to_shared.loadout.additions["claude"], ())

        # Exposing to an already-configured addition set succeeds; unknown group refuses.
        to_claude = propose_desired(desired, locations, [alpha_sub], expose="claude")
        assert isinstance(to_claude, DesiredPolicy), to_claude
        self.assertEqual(to_claude.loadout.additions["claude"], ("alpha",))

        unknown_group = propose_desired(desired, locations, [alpha_sub], expose="omp")
        assert isinstance(unknown_group, LoadoutError)
        self.assertEqual(unknown_group.code, ErrorCode.INVALID_POLICY)

        # Exposing into an addition set when already in shared refuses cleanly.
        overlap = propose_desired(to_shared, locations, [alpha_sub], expose="claude")
        assert isinstance(overlap, LoadoutError)
        self.assertEqual(overlap.code, ErrorCode.INVALID_POLICY)

        # Exposing an archived Skill refuses cleanly.
        archived_err = propose_desired(desired, locations, [old_sub], expose="shared")
        assert isinstance(archived_err, LoadoutError)
        self.assertEqual(archived_err.code, ErrorCode.INVALID_POLICY)
