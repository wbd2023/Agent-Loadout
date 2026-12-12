"""
Tests for review/observations.py soak ledger, sources/git.py streaming, and Git lifecycle.
"""

import io
import json
import os
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import chdir
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from unittest.mock import patch

from agent_loadout.cli import main
from agent_loadout.cli.output import CheckedPayload
from agent_loadout.core.config import desired_document, parse_desired, parse_locations
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.model import (
    DesiredPolicy,
    GitPolicy,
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
    propose_desired,
)
from agent_loadout.review.reviews import RevocationFact, append_revocation
from agent_loadout.sources.git import (
    build_hardened_git_env,
    extract_git_skill,
    observe_git_skill,
    repo_cache_path,
    resolve_remote_head,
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

    def test_remote_head_ignores_caller_git_config_and_preserves_path_lookup(self) -> None:
        revision = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"skills/reviewer/SKILL.md": (b"---\nname: reviewer\n---\n", 0o644)},
        )
        _git(self.cache_dir, "symbolic-ref", "HEAD", "refs/heads/main")
        repository = self.cache_dir.as_uri()
        redirect = (self.root / "missing.git").as_uri()
        _git(self.work_dir, "config", f"url.{redirect}.insteadOf", repository)

        # Run real Git; the shim allows only file transport so no network is possible.
        git = shutil.which("git")
        assert git is not None
        tools = self.root / "tools"
        (tools / "alias-target").mkdir(parents=True)
        (tools / "bin").mkdir()
        shim = tools / "bin" / "git"
        git = shlex.quote(os.path.join(os.getcwd(), git))
        shim.write_text(f'#!/bin/sh\nexport GIT_ALLOW_PROTOCOL=file\nexec {git} "$@"\n')
        shim.chmod(0o755)
        (self.work_dir / "alias").symlink_to(tools / "alias-target")
        (self.work_dir / "git").symlink_to(shim)

        caller = self.work_dir.rename(self.root / "caller:repository")
        with chdir(caller):
            for path in ("alias/../bin", ""):
                with self.subTest(path=path), patch.dict(os.environ, {"PATH": path}):
                    self.assertEqual(resolve_remote_head(repository), revision)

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

    def _check(self, *args: str) -> tuple[int, dict[str, object]]:
        out = io.StringIO()
        code = main(["--json", "check", *args], env=self.env, stdout=out, stderr=io.StringIO())
        return code, cast(dict[str, object], json.loads(out.getvalue()))

    def _checked(self, *args: str) -> CheckedPayload:
        code, payload = self._check(*args)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["output_version"], 1)
        return cast(CheckedPayload, payload["result"])

    def _select(self, revision: str) -> None:
        desired, locations = self._write_configs(minimum_soak_seconds=0)
        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prep = prepare_git(guard, desired, "upstream", revision)
            assert isinstance(prep, Preparation), prep
            approved = approve_preparation(
                guard,
                desired,
                locations,
                prep.preparation_id,
                [s.path for s in prep.skills],
                write_desired=True,
            )
            assert isinstance(approved, ApprovalResult), approved

    def test_check_classifies_exact_trees_moves_renames_removals_and_holds(self) -> None:
        def skill(name: str) -> tuple[bytes, int]:
            return f"---\nname: {name}\n---\n".encode(), 0o644

        files = {
            f"skills/{name}/SKILL.md": skill(name)
            for name in ("changed", "gone", "held", "moved", "old", "previous", "stable")
        }
        files["skills/changed/examples/demo"] = (b"example", 0o644)
        first = _seed_bare_repo(self.cache_dir, self.work_dir, files)
        self._select(first)
        config = json.loads(self.paths.desired_path.read_bytes())
        config["library"]["held"]["retain_reason"] = "Incompatible workflow"
        config["library"]["previous"]["renamed_to"] = "successor"
        self.paths.desired_path.write_text(json.dumps(config))

        files["skills/changed/examples/demo"] = (b"example", 0o755)
        files["skills/held/new"] = (b"new", 0o644)
        files["other/gone/SKILL.md"] = files.pop("skills/gone/SKILL.md")
        files["skills/group/moved/SKILL.md"] = files.pop("skills/moved/SKILL.md")
        files["skills/old/SKILL.md"] = skill("new")
        del files["skills/previous/SKILL.md"]
        files["skills/elsewhere/SKILL.md"] = skill("successor")
        files["skills/extra/SKILL.md"] = skill("extra")
        head = _seed_bare_repo(self.cache_dir, self.work_dir, files)

        def snapshot() -> dict[Path, bytes]:
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = snapshot()
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=head):
            provider = self._checked("upstream")["providers"][0]
            out = io.StringIO()
            self.assertEqual(main(["check"], env=self.env, stdout=out), 0)
        self.assertEqual(before, snapshot())
        self.assertEqual(provider["pinned_revisions"], [first])
        self.assertTrue(provider["update_available"])
        self.assertIsNone(provider["observed_at"])
        rows = {row["name"]: row for row in provider["skills"]}
        self.assertEqual(
            {n: row["status"] for n, row in rows.items()},
            {
                "changed": "changed",
                "gone": "removed",
                "held": "changed",
                "moved": "moved",
                "old": "renamed",
                "previous": "renamed",
                "stable": "unchanged",
            },
        )
        self.assertEqual(rows["held"]["retain_reason"], "Incompatible workflow")
        self.assertIsNone(rows["changed"]["retain_reason"])
        self.assertIsNone(rows["gone"]["content_changed"])
        self.assertIs(rows["moved"]["content_changed"], False)
        for old, new in (("previous", "successor"), ("old", "new")):
            successor = rows[old]["upstream"]
            assert successor is not None
            self.assertEqual(successor["name"], new)
        unselected = provider["unselected"]
        assert unselected is not None
        self.assertEqual([s["name"] for s in unselected], ["extra"])
        for text in (
            "retained",
            "Incompatible workflow",
            "removed",
            "-> successor",
            "-> new",
            "skills/group/moved",
        ):
            self.assertIn(text, out.getvalue())

    def test_check_never_guesses_when_a_successor_is_missing_or_ambiguous(self) -> None:
        first = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {
                f"skills/{name}/SKILL.md": (f"---\nname: {name}\n---\n".encode(), 0o644)
                for name in ("alpha", "beta", "gamma", "gone")
            },
        )
        self._select(first)
        config = json.loads(self.paths.desired_path.read_bytes())
        config["library"]["alpha"]["renamed_to"] = "new"
        config["library"]["gone"]["renamed_to"] = "missing"
        self.paths.desired_path.write_text(json.dumps(config))
        head = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {
                "skills/beta/SKILL.md": (b"---\nname: new\n---\n", 0o644),
                "skills/a/SKILL.md": (b"---\nname: gamma\n---\n", 0o644),
                "skills/b/SKILL.md": (b"---\nname: gamma\n---\n", 0o644),
            },
        )
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=head):
            rows = self._checked()["providers"][0]["skills"]
        self.assertEqual([r["status"] for r in rows], ["ambiguous"] * 3 + ["removed"])
        self.assertEqual(
            [s["path"] for s in rows[2]["alternatives"]],
            ["skills/a", "skills/b"],
        )
        self.assertEqual(rows[3]["renamed_to"], "missing")
        self.assertIsNone(rows[3]["upstream"])

    def test_check_handles_stale_and_competing_rename_evidence(self) -> None:
        first = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"skills/a/SKILL.md": (b"---\nname: a\n---\n", 0o644)},
        )
        self._select(first)
        config = json.loads(self.paths.desired_path.read_bytes())
        config["library"]["a"]["renamed_to"] = "b"
        self.paths.desired_path.write_text(json.dumps(config))
        files = {"skills/a/SKILL.md": (b"---\nname: c\n---\n", 0o644)}
        head = _seed_bare_repo(self.cache_dir, self.work_dir, files)
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=head):
            row = self._checked()["providers"][0]["skills"][0]
        self.assertEqual(row["status"], "renamed")
        candidate = row["upstream"]
        assert candidate is not None
        self.assertEqual(candidate["name"], "c")
        self.assertEqual(row["renamed_to"], "b")

        files["skills/b/SKILL.md"] = (b"---\nname: b\n---\n", 0o644)
        head = _seed_bare_repo(self.cache_dir, self.work_dir, files)
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=head):
            row = self._checked()["providers"][0]["skills"][0]
        self.assertEqual(row["status"], "ambiguous")
        self.assertEqual([s["name"] for s in row["alternatives"]], ["b", "c"])

    def test_check_distinguishes_revision_drift_from_a_skill_change(self) -> None:
        files = {"skills/a/SKILL.md": (b"---\nname: a\n---\n", 0o644)}
        first = _seed_bare_repo(self.cache_dir, self.work_dir, files)
        self._select(first)
        files["docs/README"] = (b"unrelated", 0o644)
        head = _seed_bare_repo(self.cache_dir, self.work_dir, files)

        for revision, drift in ((first, False), (head, True)):
            with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=revision):
                provider = self._checked()["providers"][0]
                out = io.StringIO()
                self.assertEqual(main(["check"], env=self.env, stdout=out), 0)
            self.assertEqual(provider["update_available"], drift)
            self.assertEqual(provider["skills"][0]["status"], "unchanged")
            self.assertEqual("revision differs" in out.getvalue(), drift)
            self.assertNotIn("agent-loadout prepare", out.getvalue())

    def test_check_fetch_inspects_only_the_advertised_commit_without_persistent_writes(
        self,
    ) -> None:
        remote = self.root / "remote.git"
        first = _seed_bare_repo(
            remote, self.work_dir, {"skills/a/SKILL.md": (b"---\nname: a\n---\n", 0o644)}
        )
        _git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
        self._write_configs(minimum_soak_seconds=3600)
        doc = json.loads(self.paths.desired_path.read_bytes())
        doc["library"]["a"] = {
            "provider": "upstream",
            "revision": "a" * 40,
            "state": "available",
            "path": "skills/a",
            "tree_sha256": "b" * 64,
            "retain_reason": "Waiting for review",
        }
        self.paths.desired_path.write_text(json.dumps(doc))
        env = build_hardened_git_env()
        env.update(
            GIT_ALLOW_PROTOCOL="file",
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{remote.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0=_REPO_URL,
        )
        scratch = self.root / "temporary"
        scratch.mkdir()
        with (
            patch("agent_loadout.sources.git.build_hardened_git_env", return_value=env),
            patch.object(tempfile, "tempdir", str(scratch)),
        ):
            provider = self._checked()["providers"][0]
            self.assertEqual(provider["upstream_head"], first)
            self.assertIsNone(provider["unselected"])
            row = provider["skills"][0]
            self.assertEqual(row["status"], "not_inspected")
            self.assertEqual(row["retain_reason"], "Waiting for review")

            _seed_bare_repo(remote, self.work_dir, {"README": (b"moved HEAD", 0o644)})
            with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=first):
                provider = self._checked("upstream", "--fetch")["providers"][0]
            self.assertEqual(provider["skills"][0]["status"], "changed")
            self.assertIsNone(provider["observed_at"])
            with patch("agent_loadout.cli.commands.resolve_remote_head", return_value="c" * 40):
                code, refused = self._check("--fetch")
            self.assertEqual(code, 1, refused)

        self.assertEqual(list(scratch.iterdir()), [])
        for path in (self.paths.state_root, self.paths.data_root, self.paths.cache_root):
            self.assertFalse(path.exists())
        self.assertEqual(json.loads(self.paths.desired_path.read_bytes()), doc)

    def test_unreadable_head_is_not_reported_as_removal(self) -> None:
        first = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"skills/a/SKILL.md": (b"---\nname: a\n---\n", 0o644)},
        )
        self._select(first)
        head = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"other": (b"file", 0o644)},
            symlinks={"skills/a/SKILL.md": "../../other"},
        )
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=head):
            code, refused = self._check()
        self.assertEqual(code, 1)
        self.assertEqual(cast(dict[str, object], refused["error"])["code"], "unsafe-tree")
        self.assertNotIn("result", refused)

    def test_discovery_rejects_invalid_markers_only_inside_configured_roots(self) -> None:
        files = {
            "skills/a/SKILL.md": (b"---\nname: a\n---\n", 0o644),
            "other/\udcff/SKILL.md": (b"outside", 0o644),
            "skills/\udcff/not-SKILL.md": (b"not a marker", 0o644),
        }
        head = _seed_bare_repo(self.cache_dir, self.work_dir, files)
        self._write_configs(minimum_soak_seconds=0)
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=head):
            items = self._checked()["providers"][0]["unselected"]
            assert items is not None
            self.assertEqual([s["name"] for s in items], ["a"])

        for path in ("skills/b/SKILL.md/body", "skills/\udcff/SKILL.md"):
            with self.subTest(path=path):
                head = _seed_bare_repo(
                    self.cache_dir, self.work_dir, {**files, path: (b"invalid", 0o644)}
                )
                with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=head):
                    code, refused = self._check()
                self.assertEqual(code, 1)
                self.assertEqual(cast(dict[str, object], refused["error"])["code"], "unsafe-tree")

    def test_check_distinguishes_an_absent_cache_from_a_broken_one(self) -> None:
        self._write_configs(minimum_soak_seconds=0)
        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value="d" * 40):
            self.assertIsNone(self._checked()["providers"][0]["unselected"])
            self.paths.cache_root.mkdir(parents=True)
            self.paths.git_cache_dir.write_text("not a directory")
            code, refused = self._check()
        self.assertEqual(code, 1)
        self.assertEqual(cast(dict[str, object], refused["error"])["code"], "io-failure")

    def test_update_notes_survive_reexposure_but_not_a_new_revision(self) -> None:
        rev = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {"skills/a/SKILL.md": (b"---\nname: a\n---\n", 0o644)},
        )
        self._select(rev)
        doc = json.loads(self.paths.desired_path.read_bytes())
        original_plan = build_publish_plan(self.paths, *self._load_selected_config(doc))
        assert isinstance(original_plan, Plan), original_plan
        doc["library"]["a"].update(retain_reason="Stay here", renamed_to="b")
        desired, locations = self._load_selected_config(doc)
        plan = build_publish_plan(self.paths, desired, locations)
        self.assertEqual(plan, original_plan)
        policy = desired.providers["upstream"]
        assert isinstance(policy, GitPolicy)
        subject = original_plan.target_descriptor.subjects["a"]
        same = propose_desired(desired, locations, [subject], expose="shared")
        assert isinstance(same, DesiredPolicy), same
        self.assertEqual(same.providers["upstream"], policy)
        new = SkillSubject(
            "a", "upstream", GitProvenance(_REPO_URL, "f" * 40, "skills/a"), subject.tree
        )
        updated = propose_desired(desired, locations, [new])
        assert isinstance(updated, DesiredPolicy), updated
        library = cast(dict[str, dict[str, object]], desired_document(updated)["library"])
        self.assertNotIn("retain_reason", library["a"])
        self.assertNotIn("renamed_to", library["a"])

    def _load_selected_config(
        self, doc: dict[str, object]
    ) -> tuple[DesiredPolicy, MachineBindings]:
        desired = parse_desired(json.dumps(doc))
        assert isinstance(desired, DesiredPolicy), desired
        locations = parse_locations(self.paths.locations_path.read_bytes(), desired)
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

    def test_git_approval_durably_advances_clock_floor(self) -> None:
        revision = _seed_bare_repo(
            self.cache_dir,
            self.work_dir,
            {
                "skills/alpha/SKILL.md": (b"---\nname: alpha\n---\n", 0o644),
                "skills/beta/SKILL.md": (b"---\nname: beta\n---\n", 0o644),
            },
        )
        desired, locations = self._write_configs(minimum_soak_seconds=3600)
        observed_at = datetime(2026, 7, 1, tzinfo=UTC)
        rolled_back_at = observed_at + timedelta(hours=1)
        approved_at = observed_at + timedelta(hours=2)

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            prep = prepare_git(guard, desired, "upstream", revision, now=observed_at)
            assert isinstance(prep, Preparation), prep
            first = approve_preparation(
                guard, desired, locations, prep.preparation_id, ("alpha",), now=approved_at
            )
            assert isinstance(first, ApprovalResult), first

        ledger = load_observations(self.paths.observations_path)
        assert isinstance(ledger, ObservationLedger), ledger
        observation = ledger.get(_REPO_URL, revision)
        assert observation is not None
        self.assertEqual(observation.first_observed_at, "2026-07-01T00:00:00Z")

        with hold_locks(self.paths) as guard:
            assert isinstance(guard, LockGuard)
            blocked = approve_preparation(
                guard, desired, locations, prep.preparation_id, ("beta",), now=rolled_back_at
            )
            assert isinstance(blocked, LoadoutError), blocked
            self.assertEqual(blocked.code, ErrorCode.SOAK_NOT_MET)

            accepted = approve_preparation(
                guard, desired, locations, prep.preparation_id, ("beta",), now=approved_at
            )
            assert isinstance(accepted, ApprovalResult), accepted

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
        self.assertIn("agent-loadout check upstream --fetch", out_human.getvalue())
        self.assertIn(newer, out_human.getvalue())

        cfg_doc["library"]["other"] = {
            **cfg_doc["library"]["helper"],
            "path": "skills/other",
            "revision": newer,
        }
        (self.cfg / "desired.json").write_bytes(json.dumps(cfg_doc).encode("utf-8"))

        with patch("agent_loadout.cli.commands.resolve_remote_head", return_value=newer):
            code, checked_mixed = run_cli("check", "upstream")
        self.assertEqual(code, 0, checked_mixed)
        items = cast(
            list[dict[str, object]], cast(dict[str, object], checked_mixed["result"])["providers"]
        )
        self.assertEqual(items[0]["pinned_revisions"], sorted([rev, newer]))
        self.assertTrue(items[0]["update_available"])
