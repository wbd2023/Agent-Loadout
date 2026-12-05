"""
Tests for review/observations.py soak ledger, sources/git.py streaming, and Git lifecycle.
"""

import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from unittest.mock import patch

from agent_loadout.cli import main
from agent_loadout.core.config import parse_desired, parse_locations
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.model import (
    DesiredPolicy,
    GitProvenance,
    MachineBindings,
    SkillInspection,
    SkillSubject,
    TreeIdentity,
)
from agent_loadout.core.paths import ResolvedPaths, resolve_paths
from agent_loadout.lifecycle.plans import Plan, build_publish_plan
from agent_loadout.lifecycle.publish import PublishResult, execute_plan
from agent_loadout.lifecycle.recovery import VerificationReport, verify_installation
from agent_loadout.review.observations import (
    ObservationLedger,
    check_soak,
    encode_observations,
    load_observations,
    parse_observations,
    record_observation,
    remaining_soak,
)
from agent_loadout.review.preparations import (
    ApprovalResult,
    Preparation,
    approve_preparation,
    prepare_directory,
    prepare_git,
)
from agent_loadout.review.reviews import RevocationFact, append_revocation
from agent_loadout.sources.git import (
    build_hardened_git_env,
    extract_git_skill,
    observe_git_skill,
    repo_cache_path,
    scan_git_skills,
)
from agent_loadout.sources.reader import inspect_skill, observe_directory_skill
from agent_loadout.storage.filesystem import open_directory_root
from agent_loadout.storage.locks import LockGuard, hold_locks

_REPO_URL = "https://github.com/example/skills.git"
_TREE_V3_REVIEWER = "8c8d28e43e9a066d3a4fe1c733f4bd8cf21d7cc03fc12d624a337e87ea93d16e"


def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    proc = subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


def _seed_bare_repo(
    cache_dir: Path,
    work_dir: Path,
    files: dict[str, tuple[bytes, int]],
    *,
    symlinks: dict[str, str] | None = None,
) -> str:
    """
    Create or update a working repo, commit exact files/symlinks, push into bare cache_dir.
    """
    if not cache_dir.exists():
        cache_dir.parent.mkdir(parents=True, exist_ok=True)
        _git(cache_dir.parent, "init", "--bare", "--quiet", str(cache_dir))

    if not (work_dir / ".git").exists():
        work_dir.mkdir(parents=True, exist_ok=True)
        _git(work_dir, "init", "--quiet")
        _git(work_dir, "remote", "add", "origin", str(cache_dir))

    for child in list(work_dir.iterdir()):
        if child.name == ".git":
            continue
        if child.is_symlink() or child.is_file():
            child.unlink()
        else:
            for sub in sorted(child.rglob("*"), reverse=True):
                if sub.is_symlink() or sub.is_file():
                    sub.unlink()
                else:
                    sub.rmdir()
            child.rmdir()

    for rel, (content, mode) in files.items():
        target = work_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        os.chmod(target, mode)

    for rel, link_target in (symlinks or {}).items():
        target = work_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(link_target, target)

    _git(work_dir, "add", "-A")
    _git(work_dir, "commit", "--quiet", "-m", "snapshot")
    rev = _git(work_dir, "rev-parse", "HEAD")
    _git(work_dir, "push", "--quiet", "--force", "origin", "HEAD:refs/heads/main")
    return rev


class ObservationLedgerTests(unittest.TestCase):
    def _make_paths(self) -> ResolvedPaths:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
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

    def test_observations_roundtrip_and_strict_rejection(self) -> None:
        rev = "a" * 40
        paths = self._make_paths()
        t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)

        with hold_locks(paths) as guard:
            assert isinstance(guard, LockGuard)
            recorded = record_observation(guard, _REPO_URL, rev, now=t0)
            assert not isinstance(recorded, LoadoutError), recorded
            ledger, obs = recorded
            self.assertEqual(obs.first_observed_at, "2026-06-01T12:00:00Z")
            self.assertEqual(ledger.clock_floor, "2026-06-01T12:00:00Z")

        reparsed = parse_observations(encode_observations(ledger))
        self.assertEqual(reparsed, ledger)

        # Reject duplicate (repository, revision)
        raw = json.loads(encode_observations(ledger))
        raw["observations"].append(raw["observations"][0])
        dup = parse_observations(json.dumps(raw))
        assert isinstance(dup, LoadoutError)
        self.assertEqual(dup.code, ErrorCode.INVALID_RECORD)

        # Reject unsupported schema version
        bad_ver = json.loads(encode_observations(ledger))
        bad_ver["schema_version"] = 2
        unsupported = parse_observations(json.dumps(bad_ver))
        assert isinstance(unsupported, LoadoutError)
        self.assertEqual(unsupported.code, ErrorCode.UNSUPPORTED_RECORD)

    def test_clock_floor_rollback_fails_closed_and_soak_boundary_is_exact(self) -> None:
        rev = "b" * 40
        paths = self._make_paths()
        t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
        t1 = t0 + timedelta(days=3)
        t_back = t0 + timedelta(days=2)
        t_ready = t0 + timedelta(days=7)

        with hold_locks(paths) as guard:
            assert isinstance(guard, LockGuard)
            first = record_observation(guard, _REPO_URL, rev, now=t0)
            assert not isinstance(first, LoadoutError)

            # Re-observing at t1 preserves first_observed_at while advancing clock_floor.
            second = record_observation(guard, _REPO_URL, rev, now=t1)
            assert not isinstance(second, LoadoutError)
            ledger, obs = second
            self.assertEqual(obs.first_observed_at, "2026-06-01T12:00:00Z")
            self.assertEqual(ledger.clock_floor, "2026-06-04T12:00:00Z")

            # Clock rollback before clock_floor refuses both recording and soak check.
            rollback = record_observation(guard, _REPO_URL, rev, now=t_back)
            assert isinstance(rollback, LoadoutError)
            self.assertEqual(rollback.code, ErrorCode.SOAK_NOT_MET)

        loaded = load_observations(paths.observations_path)
        assert isinstance(loaded, ObservationLedger)

        soak_back = check_soak(loaded, _REPO_URL, rev, timedelta(days=7), now=t_back)
        assert isinstance(soak_back, LoadoutError)
        self.assertEqual(soak_back.code, ErrorCode.SOAK_NOT_MET)

        # Still soaking at t1 (4 days left)
        rem = remaining_soak(loaded, _REPO_URL, rev, timedelta(days=7), now=t1)
        self.assertEqual(rem, timedelta(days=4))
        soak_early = check_soak(loaded, _REPO_URL, rev, timedelta(days=7), now=t1)
        assert isinstance(soak_early, LoadoutError)
        self.assertEqual(soak_early.code, ErrorCode.SOAK_NOT_MET)

        # Exact 7-day boundary passes
        soak_ok = check_soak(loaded, _REPO_URL, rev, timedelta(days=7), now=t_ready)
        assert not isinstance(soak_ok, LoadoutError), soak_ok
        self.assertEqual(soak_ok.first_observed_at, "2026-06-01T12:00:00Z")


class GitSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        paths = resolve_paths(
            {
                "HOME": str(self.root / "home"),
                "XDG_CONFIG_HOME": str(self.root / "cfg"),
                "XDG_STATE_HOME": str(self.root / "state"),
                "XDG_CACHE_HOME": str(self.root / "cache"),
                "XDG_DATA_HOME": str(self.root / "data"),
            }
        )
        assert isinstance(paths, ResolvedPaths)
        self.paths = paths
        self.cache_dir = repo_cache_path(paths, _REPO_URL)
        self.work_dir = self.root / "work"

    def test_hardened_git_env_blocks_non_https_and_global_config(self) -> None:
        env = build_hardened_git_env()
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/dev/null")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["HOME"], "/nonexistent")

    def test_git_tree_hash_matches_legacy_directory_v2_and_extraction_parity(self) -> None:
        rev = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {
                "skills/reviewer/SKILL.md": (b"---\nname: reviewer\n---\n\nInstructions\n", 0o644),
                "skills/reviewer/docs/guide.txt": (b"Guide\n", 0o644),
                "skills/reviewer/run.sh": (b"echo hello\n", 0o755),
                "outside/ignored/SKILL.md": (b"---\nname: ignored\n---\n", 0o644),
            },
        )

        # Discovery respects skill_roots strictly.
        discovered = scan_git_skills(
            self.cache_dir, rev, ("skills",), diagnostic_path="sources.upstream"
        )
        self.assertEqual(discovered, ("skills/reviewer",))

        # Direct object streaming produces the exact same tree-hash v2 as filesystem.py!
        observed = observe_git_skill(
            self.cache_dir, rev, "skills/reviewer", diagnostic_path="skills/reviewer"
        )
        assert not isinstance(observed, LoadoutError), observed
        name, tree = observed
        self.assertEqual(name, "reviewer")
        self.assertEqual(tree, TreeIdentity(3, _TREE_V3_REVIEWER))

        # Extracting to disk preserves 0755/0644 modes and hashes identically offline!
        extract_root = self.root / "extracted"
        extract_dest = extract_root / "reviewer"
        extracted = extract_git_skill(
            self.cache_dir, rev, "skills/reviewer", extract_dest, diagnostic_path="skills/reviewer"
        )
        assert not isinstance(extracted, LoadoutError), extracted
        self.assertEqual(extracted, observed)
        self.assertEqual(stat.S_IMODE(os.stat(extract_dest / "run.sh").st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(extract_dest / "SKILL.md").st_mode), 0o644)

        with open_directory_root(str(extract_root)) as root_fd:
            disk_observed = observe_directory_skill(
                root_fd, "reviewer", diagnostic_path="extracted/reviewer"
            )
        self.assertEqual(disk_observed, observed)

        # sources.inspect_skill verifies GitPolicy selections end-to-end.
        desired = parse_desired(
            json.dumps(
                {
                    "schema_version": 2,
                    "sources": {
                        "upstream": {
                            "kind": "git",
                            "repository": _REPO_URL,
                            "skill_roots": ["skills"],
                            "minimum_soak_seconds": 0,
                        }
                    },
                    "library": {
                        "reviewer": {
                            "provider": "upstream",
                            "revision": rev,
                            "path": "skills/reviewer",
                            "tree_sha256": _TREE_V3_REVIEWER,
                            "state": "available",
                        }
                    },
                    "loadout": {"shared": ["reviewer"], "additions": {}},
                }
            )
        )
        assert isinstance(desired, DesiredPolicy), desired
        locations = parse_locations(None, desired)
        assert isinstance(locations, MachineBindings)

        inspected = inspect_skill(desired, locations, "upstream", "reviewer", paths=self.paths)
        assert isinstance(inspected, SkillInspection), inspected
        self.assertEqual(
            inspected.subject,
            SkillSubject(
                name="reviewer",
                provider="upstream",
                provenance=GitProvenance(_REPO_URL, rev, "skills/reviewer"),
                tree=TreeIdentity(3, _TREE_V3_REVIEWER),
            ),
        )

    def test_symlink_inside_git_skill_is_refused(self) -> None:
        rev = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"skills/bad/SKILL.md": (b"---\nname: bad\n---\n", 0o644)},
            symlinks={"skills/bad/link": "../outside"},
        )
        observed = observe_git_skill(
            self.cache_dir, rev, "skills/bad", diagnostic_path="skills/bad"
        )
        assert isinstance(observed, LoadoutError)
        self.assertEqual(observed.code, ErrorCode.UNSAFE_TREE)

    def test_non_commit_oid_is_refused(self) -> None:
        rev = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"skills/alpha/SKILL.md": (b"---\nname: alpha\n---\n", 0o644)},
        )
        tree_oid = _git(self.work_dir, "rev-parse", f"{rev}^{{tree}}")
        observed = observe_git_skill(
            self.cache_dir, tree_oid, "skills/alpha", diagnostic_path="skills/alpha"
        )
        assert isinstance(observed, LoadoutError)
        self.assertEqual(observed.code, ErrorCode.SOURCE_MISMATCH)


class GitLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        (self.home / ".agents").mkdir(parents=True)
        self.cfg = self.root / "cfg" / "agent-loadout"
        self.cfg.mkdir(parents=True)
        self.local_source = self.root / "local-source"
        self.local_source.mkdir(parents=True)
        self.env = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.root / "cfg"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_DATA_HOME": str(self.root / "data"),
        }
        paths = resolve_paths(self.env)
        assert isinstance(paths, ResolvedPaths)
        self.paths = paths
        self.cache_dir = repo_cache_path(paths, _REPO_URL)
        self.work_dir = self.root / "git-work"

    def _write_configs(self, minimum_soak_seconds: int) -> tuple[DesiredPolicy, MachineBindings]:
        desired_doc: dict[str, object] = {
            "schema_version": 2,
            "sources": {
                "local": {"kind": "directory"},
                "upstream": {
                    "kind": "git",
                    "repository": _REPO_URL,
                    "skill_roots": ["skills"],
                    "minimum_soak_seconds": minimum_soak_seconds,
                },
            },
            "library": {},
            "loadout": {"shared": [], "additions": {}},
        }
        locations_doc = {
            "schema_version": 2,
            "directory_roots": {"local": str(self.local_source)},
            "harness_bindings": {
                "shared": {
                    "path": str(self.home / ".agents" / "skills"),
                    "view": {"kind": "shared"},
                }
            },
        }
        (self.cfg / "desired.json").write_bytes(json.dumps(desired_doc).encode("utf-8"))
        (self.cfg / "locations.json").write_bytes(json.dumps(locations_doc).encode("utf-8"))
        desired = parse_desired(json.dumps(desired_doc))
        assert isinstance(desired, DesiredPolicy), desired
        locations = parse_locations(json.dumps(locations_doc), desired)
        assert isinstance(locations, MachineBindings), locations
        return desired, locations

    def test_soak_blocks_early_approval_then_publishes_and_verifies_after_soak(self) -> None:
        rev = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {
                "skills/reviewer/SKILL.md": (b"---\nname: reviewer\n---\n\nInstructions\n", 0o644),
                "skills/reviewer/docs/guide.txt": (b"Guide\n", 0o644),
                "skills/reviewer/run.sh": (b"echo hello\n", 0o755),
            },
        )
        desired, locations = self._write_configs(minimum_soak_seconds=7 * 86400)
        t0 = datetime(2026, 7, 1, 0, 0, 0, tzinfo=UTC)
        t_early = t0 + timedelta(days=3)
        t_ready = t0 + timedelta(days=7)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prep = prepare_git(guard, desired, "upstream", rev, now=t0)
            assert isinstance(prep, Preparation), prep
            self.assertEqual(len(prep.skills), 1)
            self.assertEqual(prep.skills[0].subject.tree.sha256, _TREE_V3_REVIEWER)

            # Approval refused before 7-day soak elapses.
            early = approve_preparation(
                guard, desired, locations, prep.preparation_id, ("reviewer",), now=t_early
            )
            assert isinstance(early, LoadoutError)
            self.assertEqual(early.code, ErrorCode.SOAK_NOT_MET)

            # Approval succeeds once soak is met and writes desired.json.
            approved = approve_preparation(
                guard,
                desired,
                locations,
                prep.preparation_id,
                ("reviewer",),
                write_desired=True,
                now=t_ready,
            )
            assert isinstance(approved, ApprovalResult), approved

        # Expose reviewer in shared loadout and publish.
        updated_raw = json.loads((self.cfg / "desired.json").read_bytes())
        updated_raw["loadout"]["shared"] = ["reviewer"]
        updated_desired = parse_desired(json.dumps(updated_raw))
        assert isinstance(updated_desired, DesiredPolicy), updated_desired

        plan = build_publish_plan(self.paths, updated_desired, locations)
        assert isinstance(plan, Plan), plan
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            published = execute_plan(guard, plan, now=t_ready)
            assert isinstance(published, PublishResult), published

        report = verify_installation(self.paths)
        assert isinstance(report, VerificationReport), report
        self.assertEqual(report.skill_count, 1)
        installed_script = self.home / ".agents" / "skills" / "reviewer" / "run.sh"
        self.assertEqual(installed_script.read_bytes(), b"echo hello\n")
        self.assertEqual(stat.S_IMODE(os.stat(installed_script).st_mode), 0o555)
        self.assertTrue(os.access(installed_script, os.X_OK))
        with self.assertRaises(PermissionError):
            installed_script.write_bytes(b"echo tampered\n")

        # Provenance relocation (identical content moved from Git -> Directory) needs fresh review.
        local_skill = self.local_source / "reviewer"
        (local_skill / "docs").mkdir(parents=True)
        (local_skill / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n\nInstructions\n")
        (local_skill / "docs" / "guide.txt").write_bytes(b"Guide\n")
        (local_skill / "run.sh").write_bytes(b"echo hello\n")
        for p, mode in (
            (local_skill, 0o755),
            (local_skill / "docs", 0o755),
            (local_skill / "SKILL.md", 0o644),
            (local_skill / "docs" / "guide.txt", 0o644),
            (local_skill / "run.sh", 0o755),
        ):
            os.chmod(p, mode)

        moved_desired = parse_desired(
            json.dumps(
                {
                    "schema_version": 2,
                    "sources": updated_raw["sources"],
                    "library": {
                        "reviewer": {
                            "provider": "local",
                            "path": "reviewer",
                            "tree_sha256": _TREE_V3_REVIEWER,
                            "state": "available",
                        }
                    },
                    "loadout": {"shared": ["reviewer"], "additions": {}},
                }
            )
        )
        assert isinstance(moved_desired, DesiredPolicy), moved_desired
        unapproved_move = build_publish_plan(self.paths, moved_desired, locations)
        assert isinstance(unapproved_move, LoadoutError)
        self.assertEqual(unapproved_move.code, ErrorCode.UNAPPROVED)

        # Sticky revocation of the tree hash blocks local re-approval too.
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            dir_prep = prepare_directory(guard, updated_desired, locations, "local", now=t_ready)
            assert isinstance(dir_prep, Preparation), dir_prep
            revoked = append_revocation(
                guard,
                RevocationFact(
                    tree=TreeIdentity(3, _TREE_V3_REVIEWER),
                    reason="compromised upstream",
                    recorded_at="2026-07-08T00:00:00Z",
                ),
            )
            assert not isinstance(revoked, LoadoutError)
            blocked = approve_preparation(
                guard,
                updated_desired,
                locations,
                dir_prep.preparation_id,
                ("reviewer",),
                now=t_ready,
            )
            assert isinstance(blocked, LoadoutError)
            self.assertEqual(blocked.code, ErrorCode.REVOKED)

    def test_cli_git_prepare_status_soak_and_publish(self) -> None:
        rev = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"skills/helper/SKILL.md": (b"---\nname: helper\n---\nGit v1\n", 0o644)},
        )
        self._write_configs(minimum_soak_seconds=3600)

        def run_cli(*argv: str) -> tuple[int, dict[str, object]]:
            out = io.StringIO()
            err = io.StringIO()
            code = main(
                ["--json", *argv], env=self.env, stdout=out, stderr=err, prompt=lambda _: "y"
            )
            return code, cast(dict[str, object], json.loads(out.getvalue()))

        code, prepared = run_cli("prepare", "upstream", "--revision", rev)
        self.assertEqual(code, 0, prepared)
        res = cast(dict[str, object], prepared["result"])
        prep_id = str(res["preparation_id"])
        self.assertGreater(cast(int, res["remaining_soak_seconds"]), 0)

        code, status = run_cli("status")
        self.assertEqual(code, 0, status)
        status_res = cast(dict[str, object], status["result"])
        pending = cast(list[dict[str, object]], status_res["pending_soaks"])
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["revision"], rev)

        # Approval blocked while soaking.
        code, blocked = run_cli(
            "review", prep_id, "--approve", "helper", "--confirm", prep_id, "--write-desired"
        )
        self.assertEqual(code, 1)
        self.assertEqual(cast(dict[str, object], blocked["error"])["code"], "soak-not-met")

        # Set minimum_soak_seconds = 0 and complete the full CLI publish + verify flow.
        cfg_doc = json.loads((self.cfg / "desired.json").read_bytes())
        cfg_doc["sources"]["upstream"]["minimum_soak_seconds"] = 0
        (self.cfg / "desired.json").write_bytes(json.dumps(cfg_doc).encode("utf-8"))

        code, approved = run_cli(
            "review", prep_id, "--approve", "helper", "--confirm", prep_id, "--write-desired"
        )
        self.assertEqual(code, 0, approved)

        cfg_doc = json.loads((self.cfg / "desired.json").read_bytes())
        cfg_doc["loadout"]["shared"] = ["helper"]
        (self.cfg / "desired.json").write_bytes(json.dumps(cfg_doc).encode("utf-8"))

        code, applied = run_cli("apply")
        self.assertEqual(code, 0, applied)
        code, verified = run_cli("verify")
        self.assertEqual(code, 0, verified)
        self.assertIn(
            b"Git v1",
            (self.home / ".agents" / "skills" / "helper" / "SKILL.md").read_bytes(),
        )

        # Once active in desired.json, raising minimum_soak does not flag the active commit.
        cfg_doc["sources"]["upstream"]["minimum_soak_seconds"] = 3600
        (self.cfg / "desired.json").write_bytes(json.dumps(cfg_doc).encode("utf-8"))
        code, status_active = run_cli("status")
        self.assertEqual(code, 0, status_active)
        self.assertEqual(cast(dict[str, object], status_active["result"])["pending_soaks"], [])

        # `check` reports up-to-date when remote HEAD matches pinned revision, and update otherwise.
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=rev):
            code, checked_same = run_cli("check")
        self.assertEqual(code, 0, checked_same)
        items = cast(
            list[dict[str, object]], cast(dict[str, object], checked_same["result"])["providers"]
        )
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0]["update_available"])

        newer = "f" * 40
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=newer):
            out_human = io.StringIO()
            code = main(["check", "upstream"], env=self.env, stdout=out_human, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertIn("update", out_human.getvalue())
        self.assertIn(newer, out_human.getvalue())
