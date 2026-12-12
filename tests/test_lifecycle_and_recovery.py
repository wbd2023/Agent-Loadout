"""
Tests for Plans, Publication, Rollback, Revocation blocking, Prune, and SIGKILL Recovery.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

from agent_loadout.core.config import parse_desired, parse_locations
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.model import DesiredPolicy, MachineBindings, TreeIdentity
from agent_loadout.core.paths import ResolvedPaths, resolve_paths
from agent_loadout.lifecycle.plans import (
    Plan,
    build_publish_plan,
    build_rollback_plan,
    encode_plan,
    load_plan,
    parse_plan,
    save_plan,
    summarise_plan,
)
from agent_loadout.lifecycle.publications import load_publication_history
from agent_loadout.lifecycle.publish import PublishResult, execute_plan, find_in_progress_journal
from agent_loadout.lifecycle.recovery import (
    PrunePlan,
    PruneResult,
    RecoveryResult,
    VerificationReport,
    apply_prune,
    plan_prune,
    recover_interrupted,
    verify_installation,
)
from agent_loadout.review.preparations import (
    ApprovalResult,
    Preparation,
    approve_preparation,
    prepare_directory,
)
from agent_loadout.review.reviews import RevocationFact, append_revocation
from agent_loadout.storage.locks import LockGuard, hold_locks

_FAULT_HARNESS = """
import json, os, signal, sys
from pathlib import Path

from agent_loadout.core.config import parse_desired, parse_locations
from agent_loadout.storage.locks import LockGuard, hold_locks
from agent_loadout.core.paths import ResolvedPaths, resolve_paths
from agent_loadout.lifecycle.plans import Plan, load_plan
from agent_loadout.lifecycle.publish import execute_plan

mode = sys.argv[1]
plan_id = sys.argv[2]
killed_after = False

def audit(event, args):
    global killed_after
    if event == "os.rename" and len(args) >= 2 and args[1] in ("current", b"current"):
        if mode == "before":
            os.kill(os.getpid(), signal.SIGKILL)
        elif mode == "after":
            killed_after = True

def profile(_frame, event, func):
    if killed_after and event == "c_return" and func is os.replace:
        os.kill(os.getpid(), signal.SIGKILL)

sys.addaudithook(audit)
if mode == "after":
    sys.setprofile(profile)

paths = resolve_paths()
assert isinstance(paths, ResolvedPaths)
plan = load_plan(paths, plan_id)
assert isinstance(plan, Plan)
with hold_locks(paths) as guard:
    assert isinstance(guard, LockGuard)
    execute_plan(guard, plan)
"""


class LifecycleAndRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        (self.home / ".agents").mkdir(parents=True)
        (self.home / ".claude").mkdir(parents=True)
        self.source = self.root / "source"
        self.source.mkdir()

        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.root / "cfg"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_DATA_HOME": str(self.root / "data"),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        }
        paths = resolve_paths(self.env)
        assert isinstance(paths, ResolvedPaths)
        self.paths = paths
        self.paths.config_root.mkdir(parents=True)

        self._write_config(shared=[], claude=[])

    def _write_config(
        self,
        *,
        shared: list[str],
        claude: list[str],
        extra_bindings: dict[str, object] | None = None,
    ) -> tuple[DesiredPolicy, MachineBindings]:
        desired_doc = {
            "schema_version": 2,
            "sources": {"local": {"kind": "directory"}},
            "library": {},
            "loadout": {"shared": shared, "additions": {"claude": claude}},
        }
        if self.paths.desired_path.exists():
            existing = json.loads(self.paths.desired_path.read_bytes())
            desired_doc["library"] = existing["library"]

        self.paths.desired_path.write_bytes(json.dumps(desired_doc).encode("utf-8"))
        bindings: dict[str, object] = {
            "shared": {
                "path": str(self.home / ".agents" / "skills"),
                "view": {"kind": "shared"},
            },
            "claude": {
                "path": str(self.home / ".claude" / "skills"),
                "view": {"kind": "effective", "addition_set": "claude"},
            },
        }
        if extra_bindings is not None:
            bindings = extra_bindings
        locations_doc = {
            "schema_version": 2,
            "directory_roots": {"local": str(self.source)},
            "harness_bindings": bindings,
        }
        self.paths.locations_path.write_bytes(json.dumps(locations_doc).encode("utf-8"))
        return self._load_config()

    def _load_config(self) -> tuple[DesiredPolicy, MachineBindings]:
        desired = parse_desired(self.paths.desired_path.read_bytes())
        assert isinstance(desired, DesiredPolicy), desired
        locations = parse_locations(self.paths.locations_path.read_bytes(), desired)
        assert isinstance(locations, MachineBindings), locations
        return desired, locations

    def _publish_skill_version(self, body: bytes) -> PublishResult:
        skill_dir = self.source / "alpha"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_bytes(body)

        desired, locations = self._load_config()
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prep = prepare_directory(guard, desired, locations, "local")
            assert isinstance(prep, Preparation), prep
            approved = approve_preparation(
                guard, desired, locations, prep.preparation_id, ["alpha"], write_desired=True
            )
            assert isinstance(approved, ApprovalResult), approved

        desired, locations = self._write_config(shared=["alpha"], claude=[])
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan), plan
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            saved = save_plan(guard, plan)
            assert isinstance(saved, Path), saved
            loaded = load_plan(self.paths, plan.plan_id)
            self.assertEqual(loaded, plan)
            result = execute_plan(guard, plan)
            assert isinstance(result, PublishResult), result
            return result

    def test_empty_first_publish_and_saved_noop_leave_one_verified_publication(self) -> None:
        desired, locations = self._load_config()
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            first = build_publish_plan(self.paths, desired, locations)
            assert isinstance(first, Plan), first
            self.assertIsInstance(execute_plan(guard, first), PublishResult)
            self.assertIsInstance(verify_installation(self.paths), VerificationReport)

            same = build_publish_plan(self.paths, desired, locations)
            assert isinstance(same, Plan), same
            self.assertIsInstance(save_plan(guard, same), Path)
            saved = load_plan(self.paths, same.plan_id)
            assert isinstance(saved, Plan), saved
            previous = self.paths.publications_path.read_bytes()
            self.assertIsNone(execute_plan(guard, saved))
            self.assertEqual(self.paths.publications_path.read_bytes(), previous)

    def test_pruned_rollback_cannot_rebuild_even_if_source_matches(self) -> None:
        old = b"---\nname: alpha\n---\nOld\n"
        first = self._publish_skill_version(old)
        latest = self._publish_skill_version(b"---\nname: alpha\n---\nNew\n")
        plan = build_rollback_plan(self.paths)
        assert isinstance(plan, Plan), plan
        (self.source / "alpha" / "SKILL.md").write_bytes(old)
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prune = plan_prune(self.paths, keep_recent=1)
            assert isinstance(prune, PrunePlan), prune
            self.assertIsInstance(apply_prune(guard, prune), PruneResult)
            self.assertIsInstance(execute_plan(guard, plan), LoadoutError)

        self.assertFalse((self.paths.generations_dir / first.publication.generation_id).exists())
        report = verify_installation(self.paths)
        assert isinstance(report, VerificationReport), report
        self.assertEqual(report.publication_id, latest.publication.publication_id)

    def test_publish_update_rollback_verify_revocation_and_prune(self) -> None:
        first = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")
        second = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 2\n")
        self.assertNotEqual(first.publication.generation_id, second.publication.generation_id)

        report = verify_installation(self.paths)
        assert isinstance(report, VerificationReport), report
        self.assertEqual(report.generation_id, second.publication.generation_id)
        self.assertIn(
            b"Version 2",
            (self.home / ".agents" / "skills" / "alpha" / "SKILL.md").read_bytes(),
        )

        # Rollback back to Version 1 reuses the existing generation with zero copying.
        rollback_plan = build_rollback_plan(self.paths)
        assert isinstance(rollback_plan, Plan), rollback_plan
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            rolled = execute_plan(guard, rollback_plan)
            assert isinstance(rolled, PublishResult), rolled
            self.assertTrue(rolled.reused_generation)
            self.assertEqual(rolled.publication.generation_id, first.publication.generation_id)

        self.assertIn(
            b"Version 1",
            (self.home / ".claude" / "skills" / "alpha" / "SKILL.md").read_bytes(),
        )

        # Revoking Version 2 permanently prevents rolling back to it.
        v2_hash = second.publication.generation_id
        self.assertTrue((self.paths.generations_dir / v2_hash).is_dir())
        v2_desc = json.loads(
            (self.paths.generations_dir / v2_hash / "generation.json").read_bytes()
        )
        v2_tree_sha = v2_desc["library"]["alpha"]["subject"]["tree"]["sha256"]
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            append_revocation(
                guard,
                RevocationFact(
                    tree=TreeIdentity(3, v2_tree_sha),
                    reason="bad update",
                    recorded_at="2026-12-03T12:00:00Z",
                ),
            )

        blocked = build_rollback_plan(self.paths)
        assert isinstance(blocked, LoadoutError)
        self.assertEqual(blocked.code, ErrorCode.REVOKED)

        # Prune removes unreferenced generations and old preparations when confirmed.
        prune = plan_prune(self.paths, keep_recent=1)
        assert isinstance(prune, PrunePlan), prune
        self.assertFalse(prune.is_empty)
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            pruned = apply_prune(guard, prune)
            assert isinstance(pruned, PruneResult), pruned
            self.assertGreaterEqual(len(pruned.removed_preparations), 1)

    def test_sigkill_before_and_after_current_swap_recovers_idempotently(self) -> None:
        first = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")

        # Prepare Version 2 and save its Plan.
        (self.source / "alpha" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nVersion 2\n")
        desired, locations = self._load_config()
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prep = prepare_directory(guard, desired, locations, "local")
            assert isinstance(prep, Preparation)
            approved = approve_preparation(
                guard, desired, locations, prep.preparation_id, ["alpha"], write_desired=True
            )
            assert isinstance(approved, ApprovalResult)
        desired, locations = self._load_config()
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan)
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            save_plan(guard, plan)

        # Crash BEFORE current swap -> recover restores Version 1 cleanly.
        killed_before = subprocess.run(
            [sys.executable, "-c", _FAULT_HARNESS, "before", plan.plan_id],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(killed_before.returncode, 0)
        pending = find_in_progress_journal(self.paths)
        assert pending is not None and not isinstance(pending, LoadoutError)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            restored = recover_interrupted(guard, confirm_attempt_id=pending.attempt_id)
            assert isinstance(restored, RecoveryResult), restored
            self.assertEqual(restored.outcome, "restored")
            self.assertEqual(restored.generation_id, first.publication.generation_id)

        self.assertIsInstance(verify_installation(self.paths), VerificationReport)

        # Crash AFTER current swap -> recover settles Version 2 cleanly.
        killed_after = subprocess.run(
            [sys.executable, "-c", _FAULT_HARNESS, "after", plan.plan_id],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(killed_after.returncode, 0)
        pending_after = find_in_progress_journal(self.paths)
        assert pending_after is not None and not isinstance(pending_after, LoadoutError)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            settled = recover_interrupted(guard, confirm_attempt_id=pending_after.attempt_id)
            assert isinstance(settled, RecoveryResult), settled
            self.assertEqual(settled.outcome, "committed")
            self.assertEqual(settled.generation_id, plan.target_generation_id)

        report = verify_installation(self.paths)
        assert isinstance(report, VerificationReport), report
        self.assertEqual(report.generation_id, plan.target_generation_id)

    def test_binding_only_sigkill_before_and_after_current_swap(self) -> None:
        first = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")
        (self.home / ".omp").mkdir(parents=True)

        # Change ONLY harness bindings (same Generation ID, different Publication ID).
        new_bindings: dict[str, object] = {
            "shared": {
                "path": str(self.home / ".agents" / "skills"),
                "view": {"kind": "shared"},
            },
            "omp": {
                "path": str(self.home / ".omp" / "skills"),
                "view": {"kind": "shared"},
            },
        }
        desired, locations = self._write_config(
            shared=["alpha"], claude=[], extra_bindings=new_bindings
        )
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan), plan
        self.assertEqual(plan.target_generation_id, first.publication.generation_id)
        self.assertFalse(plan.is_noop)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            save_plan(guard, plan)

        # Crash BEFORE current swap -> must restore previous bindings, NOT treat as committed.
        killed_before = subprocess.run(
            [sys.executable, "-c", _FAULT_HARNESS, "before", plan.plan_id],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(killed_before.returncode, 0)
        pending_before = find_in_progress_journal(self.paths)
        assert pending_before is not None and not isinstance(pending_before, LoadoutError)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            restored = recover_interrupted(guard, confirm_attempt_id=pending_before.attempt_id)
            assert isinstance(restored, RecoveryResult), restored
            self.assertEqual(restored.outcome, "restored")
            self.assertEqual(restored.generation_id, first.publication.generation_id)

        self.assertTrue((self.home / ".claude" / "skills").is_symlink())
        self.assertFalse((self.home / ".omp" / "skills").exists())
        history_before = load_publication_history(self.paths)
        assert not isinstance(history_before, LoadoutError)
        self.assertEqual(len(history_before.records), 1)
        self.assertIsInstance(verify_installation(self.paths), VerificationReport)

        # Crash AFTER current swap -> must commit and append new Publication with new bindings.
        killed_after = subprocess.run(
            [sys.executable, "-c", _FAULT_HARNESS, "after", plan.plan_id],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(killed_after.returncode, 0)
        pending_after = find_in_progress_journal(self.paths)
        assert pending_after is not None and not isinstance(pending_after, LoadoutError)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            committed = recover_interrupted(guard, confirm_attempt_id=pending_after.attempt_id)
            assert isinstance(committed, RecoveryResult), committed
            self.assertEqual(committed.outcome, "committed")
            self.assertEqual(committed.generation_id, first.publication.generation_id)

        self.assertTrue((self.home / ".omp" / "skills").is_symlink())
        self.assertFalse((self.home / ".claude" / "skills").exists())
        history_after = load_publication_history(self.paths)
        assert not isinstance(history_after, LoadoutError)
        self.assertEqual(len(history_after.records), 2)
        self.assertNotEqual(
            history_after.records[0].publication_id, history_after.records[1].publication_id
        )
        self.assertEqual(
            history_after.records[0].generation_id, history_after.records[1].generation_id
        )
        report = verify_installation(self.paths)
        assert isinstance(report, VerificationReport), report
        self.assertEqual(report.publication_id, history_after.records[-1].publication_id)

    def test_revoked_predecessor_recovery_escape_hatch_allows_clean_republish(self) -> None:
        first = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")

        # Prepare Version 2 and crash BEFORE current swap.
        (self.source / "alpha" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nVersion 2\n")
        desired, locations = self._load_config()
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prep = prepare_directory(guard, desired, locations, "local")
            assert isinstance(prep, Preparation)
            approved = approve_preparation(
                guard, desired, locations, prep.preparation_id, ["alpha"], write_desired=True
            )
            assert isinstance(approved, ApprovalResult)
        desired, locations = self._load_config()
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan)
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            save_plan(guard, plan)

        killed = subprocess.run(
            [sys.executable, "-c", _FAULT_HARNESS, "before", plan.plan_id],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(killed.returncode, 0)
        pending = find_in_progress_journal(self.paths)
        assert pending is not None and not isinstance(pending, LoadoutError)

        # Revoke Version 1 while journal is still pending.
        v1_desc = json.loads(
            (
                self.paths.generations_dir / first.publication.generation_id / "generation.json"
            ).read_bytes()
        )
        v1_tree_sha = v1_desc["library"]["alpha"]["subject"]["tree"]["sha256"]
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            append_revocation(
                guard,
                RevocationFact(
                    tree=TreeIdentity(3, v1_tree_sha),
                    reason="compromised predecessor",
                    recorded_at="2026-12-04T00:00:00Z",
                ),
            )

        # Ordinary recover refuses REVOKED; abandon without confirm refuses STALE_PLAN.
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            refused = recover_interrupted(guard, confirm_attempt_id=pending.attempt_id)
            assert isinstance(refused, LoadoutError)
            self.assertEqual(refused.code, ErrorCode.REVOKED)

            missing_confirm = recover_interrupted(guard, abandon_revoked=True)
            assert isinstance(missing_confirm, LoadoutError)
            self.assertEqual(missing_confirm.code, ErrorCode.STALE_PLAN)

            abandoned = recover_interrupted(
                guard, confirm_attempt_id=pending.attempt_id, abandon_revoked=True
            )
            assert isinstance(abandoned, RecoveryResult), abandoned
            self.assertEqual(abandoned.outcome, "abandoned")
            self.assertIsNone(abandoned.generation_id)

        self.assertFalse(self.paths.current_path.is_symlink())
        self.assertFalse((self.home / ".agents" / "skills").is_symlink())
        self.assertFalse((self.home / ".claude" / "skills").is_symlink())

        # Now publishing clean Version 2 succeeds cleanly!
        clean_plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(clean_plan, Plan), clean_plan
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            republished = execute_plan(guard, clean_plan)
            assert isinstance(republished, PublishResult), republished
            self.assertEqual(republished.publication.generation_id, clean_plan.target_generation_id)

        verified = verify_installation(self.paths)
        assert isinstance(verified, VerificationReport), verified
        self.assertIn(
            b"Version 2",
            (self.home / ".agents" / "skills" / "alpha" / "SKILL.md").read_bytes(),
        )

    def test_apply_prune_refuses_stale_plan_after_rollback_activates_candidate(self) -> None:
        first = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")
        self._publish_skill_version(b"---\nname: alpha\n---\nVersion 2\n")

        # Plan prune while Version 2 is active (keep_recent=1 marks Version 1 for deletion).
        stale_prune = plan_prune(self.paths, keep_recent=1)
        assert isinstance(stale_prune, PrunePlan), stale_prune
        v1_dir = self.paths.generations_dir / first.publication.generation_id
        self.assertIn(v1_dir, stale_prune.generations)

        # Rollback activates Version 1 before apply_prune runs.
        rollback_plan = build_rollback_plan(self.paths)
        assert isinstance(rollback_plan, Plan), rollback_plan
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            rolled = execute_plan(guard, rollback_plan)
            assert isinstance(rolled, PublishResult), rolled

            refused = apply_prune(guard, stale_prune)
            assert isinstance(refused, LoadoutError)
            self.assertEqual(refused.code, ErrorCode.STALE_PLAN)

        self.assertTrue(v1_dir.is_dir())
        self.assertIsInstance(verify_installation(self.paths), VerificationReport)

    def test_abandon_revoked_is_crash_idempotent_after_current_unlinked(self) -> None:
        first = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")
        (self.source / "alpha" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nVersion 2\n")
        desired, locations = self._load_config()
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prep = prepare_directory(guard, desired, locations, "local")
            assert isinstance(prep, Preparation)
            approve_preparation(
                guard, desired, locations, prep.preparation_id, ["alpha"], write_desired=True
            )
        desired, locations = self._load_config()
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan)
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            save_plan(guard, plan)

        killed = subprocess.run(
            [sys.executable, "-c", _FAULT_HARNESS, "before", plan.plan_id],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(killed.returncode, 0)
        pending = find_in_progress_journal(self.paths)
        assert pending is not None and not isinstance(pending, LoadoutError)

        v1_desc = json.loads(
            (
                self.paths.generations_dir / first.publication.generation_id / "generation.json"
            ).read_bytes()
        )
        v1_tree_sha = v1_desc["library"]["alpha"]["subject"]["tree"]["sha256"]
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            append_revocation(
                guard,
                RevocationFact(
                    tree=TreeIdentity(3, v1_tree_sha),
                    reason="revoked before abandon crash",
                    recorded_at="2026-12-05T00:00:00Z",
                ),
            )

        # Simulate a crash during --abandon-revoked right after current was unlinked.
        self.paths.current_path.unlink()

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            abandoned = recover_interrupted(
                guard, confirm_attempt_id=pending.attempt_id, abandon_revoked=True
            )
            assert isinstance(abandoned, RecoveryResult), abandoned
            self.assertEqual(abandoned.outcome, "abandoned")

        self.assertIsNone(find_in_progress_journal(self.paths))

    def test_apply_prune_protects_full_keep_recent_window_and_read_only_pairing(self) -> None:
        first = self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")
        self._publish_skill_version(b"---\nname: alpha\n---\nVersion 2\n")
        self._publish_skill_version(b"---\nname: alpha\n---\nVersion 3\n")

        # keep_recent=2 marks Version 1 for pruning (retains V2 and V3).
        stale_prune = plan_prune(self.paths, keep_recent=2)
        assert isinstance(stale_prune, PrunePlan), stale_prune
        v1_dir = self.paths.generations_dir / first.publication.generation_id
        self.assertIn(v1_dir, stale_prune.generations)

        # Rollback to V1, then publish V3 again -> now V1 is inside keep_recent=2 (not active,
        # but the 2nd most recent Publication!). apply_prune must still refuse STALE_PLAN.
        rb = build_rollback_plan(self.paths, target_publication_id=first.publication.publication_id)
        assert isinstance(rb, Plan), rb
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            self.assertIsInstance(execute_plan(guard, rb), PublishResult)
        self._publish_skill_version(b"---\nname: alpha\n---\nVersion 3\n")

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            refused = apply_prune(guard, stale_prune)
            assert isinstance(refused, LoadoutError)
            self.assertEqual(refused.code, ErrorCode.STALE_PLAN)
        self.assertTrue(v1_dir.is_dir())

        # Read-only verify_installation & plan_prune refuse a mismatched state_root.
        mismatched = resolve_paths({**self.env, "XDG_STATE_HOME": str(self.root / "other-state")})
        assert isinstance(mismatched, ResolvedPaths)
        v_err = verify_installation(mismatched)
        assert isinstance(v_err, LoadoutError)
        self.assertEqual(v_err.code, ErrorCode.INSTALLATION_CONFLICT)
        p_err = plan_prune(mismatched)
        assert isinstance(p_err, LoadoutError)
        self.assertEqual(p_err.code, ErrorCode.INSTALLATION_CONFLICT)

    def test_summarise_plan_reports_loadout_changed_when_exposure_changes_alone(self) -> None:
        self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")

        # Move alpha from shared to claude addition set with zero library changes.
        desired, locations = self._write_config(shared=[], claude=["alpha"])
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan), plan
        summary = summarise_plan(self.paths, plan)
        assert not isinstance(summary, LoadoutError), summary
        self.assertEqual(summary.added_skills, ())
        self.assertEqual(summary.removed_skills, ())
        self.assertEqual(summary.changed_skills, ())
        self.assertFalse(summary.bindings_changed)
        self.assertTrue(summary.loadout_changed)
        self.assertFalse(summary.is_noop)

    def test_parse_plan_reports_nested_target_generation_diagnostic_path(self) -> None:
        self._publish_skill_version(b"---\nname: alpha\n---\nVersion 1\n")
        desired, locations = self._write_config(shared=["alpha"], claude=[])
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan), plan

        raw = cast(dict[str, object], json.loads(encode_plan(plan).decode("utf-8")))
        target_gen = cast(dict[str, object], raw["target_generation"])
        loadout = cast(dict[str, object], target_gen["loadout"])
        loadout["shared"] = ["absent-skill"]

        err = parse_plan(json.dumps(raw))
        assert isinstance(err, LoadoutError)
        self.assertEqual(err.code, ErrorCode.INVALID_POLICY)
        self.assertEqual(err.path, "plan.target_generation.loadout")

    def test_abandon_revoked_before_harness_retarget_allows_clean_republish(self) -> None:
        self._abandon_revoked_retarget(retargeted=False)

    def test_abandon_revoked_after_harness_retarget_preserves_foreign_symlink(self) -> None:
        self._abandon_revoked_retarget(retargeted=True)

    def test_abandon_revoked_preserves_foreign_file_at_retargeted_path(self) -> None:
        self._abandon_revoked_retarget(retargeted=True, foreign_file=True)

    def _abandon_revoked_retarget(self, *, retargeted: bool, foreign_file: bool = False) -> None:
        from signal import SIGKILL

        first = self._publish_skill_version(b"---\nname: alpha\n---\nRevoked\n")
        managed = self.home / ".agents" / "skills"
        foreign = self.home / ".claude" / "skills"
        before_target = self.paths.current_path / "views" / "shared"
        after_target = self.paths.current_path / "views" / "effective" / "claude"
        bindings: dict[str, object] = {
            "shared": {
                "path": str(managed),
                "view": {"kind": "effective", "addition_set": "claude"},
            },
            "claude": {
                "path": str(foreign),
                "view": {"kind": "shared"},
            },
        }
        desired, locations = self._write_config(
            shared=["alpha"], claude=[], extra_bindings=bindings
        )
        plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(plan, Plan), plan
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            self.assertIsInstance(save_plan(guard, plan), Path)

        fault = _FAULT_HARNESS
        if not retargeted:
            fault = (
                """
import os, signal, sys

def interrupt_retarget(event, args):
    if event == "os.symlink" and args[0] == sys.argv[3]:
        os.kill(os.getpid(), signal.SIGKILL)

sys.addaudithook(interrupt_retarget)
"""
                + fault
            )

        killed = subprocess.run(
            [sys.executable, "-c", fault, "before", plan.plan_id, str(after_target)],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(killed.returncode, -SIGKILL, killed.stderr)
        pending = find_in_progress_journal(self.paths)
        assert pending is not None and not isinstance(pending, LoadoutError), pending
        assert pending.target_publication_id is not None
        self.assertEqual(
            os.readlink(self.paths.current_path), f"publications/{first.publication.publication_id}"
        )
        self.assertEqual(os.readlink(managed), str(after_target if retargeted else before_target))

        foreign.unlink()
        foreign_target = self.root / "unmanaged-skills"
        if foreign_file:
            foreign.write_bytes(b"unmanaged")
        else:
            foreign.symlink_to(foreign_target)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            revoked = append_revocation(
                guard,
                RevocationFact(
                    tree=plan.target_descriptor.subjects["alpha"].tree,
                    reason="compromised predecessor",
                    recorded_at="2026-12-04T00:00:00Z",
                ),
            )
            assert not isinstance(revoked, LoadoutError), revoked
            abandoned = recover_interrupted(
                guard, confirm_attempt_id=pending.attempt_id, abandon_revoked=True
            )
            assert isinstance(abandoned, RecoveryResult), abandoned
            self.assertEqual(abandoned.outcome, "abandoned")

        self.assertFalse(managed.exists(follow_symlinks=False))
        self.assertFalse(self.paths.current_path.exists(follow_symlinks=False))
        self.assertIsNone(find_in_progress_journal(self.paths))
        abandoned_link = self.paths.publications_dir / pending.target_publication_id
        self.assertFalse(abandoned_link.exists(follow_symlinks=False))
        history = load_publication_history(self.paths)
        assert not isinstance(history, LoadoutError), history
        self.assertEqual(history.records, (first.publication,))
        self.assertEqual(history.detached_after, first.publication.publication_id)

        desired_doc = json.loads(self.paths.desired_path.read_bytes())
        desired_doc["library"] = {}
        self.paths.desired_path.write_text(json.dumps(desired_doc), encoding="utf-8")
        desired, locations = self._write_config(
            shared=[], claude=[], extra_bindings={"shared": bindings["shared"]}
        )
        clean_plan = build_publish_plan(self.paths, desired, locations)
        assert isinstance(clean_plan, Plan), clean_plan
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            republished = execute_plan(guard, clean_plan)
            assert isinstance(republished, PublishResult), republished

        self.assertIsInstance(verify_installation(self.paths), VerificationReport)
        self.assertEqual(os.readlink(managed), str(after_target))
        self.assertFalse((managed / "alpha").exists())
        if foreign_file:
            self.assertEqual(foreign.read_bytes(), b"unmanaged")
        else:
            self.assertEqual(os.readlink(foreign), str(foreign_target))
