"""
Tests for immutable layout-4 Generations and pure HarnessBinding symlinks.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from agent_loadout.core.config import parse_desired, parse_locations
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.integrity import DirectoryHashConsumer, FileHashConsumer
from agent_loadout.core.model import DesiredPolicy, MachineBindings
from agent_loadout.core.paths import ResolvedPaths, resolve_paths
from agent_loadout.lifecycle.generations import (
    GenerationDescriptor,
    build_or_reuse_generation,
    measure_generation,
    parse_generation,
    verify_generation,
)
from agent_loadout.lifecycle.harnesses import (
    AttachResult,
    DetachResult,
    apply_link_delta,
    attach_project_group,
    check_link_readiness,
    detach_project_group,
    lower_bindings,
    verify_links,
)
from agent_loadout.lifecycle.plans import build_publish_plan
from agent_loadout.lifecycle.publish import execute_plan
from agent_loadout.review.preparations import Preparation, approve_preparation, prepare_directory
from agent_loadout.storage.filesystem import inspect_tree, open_directory_root
from agent_loadout.storage.locks import LockGuard, hold_locks


def _paths(root: Path) -> ResolvedPaths:
    resolved = resolve_paths(
        {
            "HOME": str(root / "home"),
            "XDG_CONFIG_HOME": str(root / "cfg"),
            "XDG_STATE_HOME": str(root / "state"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_DATA_HOME": str(root / "data"),
        }
    )
    assert isinstance(resolved, ResolvedPaths)
    return resolved


def _write_skill(root: Path, name: str, body: bytes) -> str:
    skill = root / name
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_bytes(body)
    with open_directory_root(str(root)) as fd:
        return inspect_tree(
            fd,
            name,
            file_consumer_factory=lambda _n, mode, _r: FileHashConsumer(mode),
            directory_consumer_factory=DirectoryHashConsumer,
        ).hex()


class GenerationsAndHarnessesTests(unittest.TestCase):
    def test_build_reuse_and_verify_layout4_generation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = _paths(root)
            source = root / "source"
            alpha_hash = _write_skill(source, "alpha", b"---\nname: alpha\n---\nAlpha\n")
            beta_hash = _write_skill(source, "beta", b"---\nname: beta\n---\nBeta\n")

            desired = parse_desired(
                json.dumps(
                    {
                        "schema_version": 2,
                        "sources": {"local": {"kind": "directory"}},
                        "library": {
                            "alpha": {
                                "provider": "local",
                                "path": "alpha",
                                "tree_sha256": alpha_hash,
                                "state": "available",
                            },
                            "beta": {
                                "provider": "local",
                                "path": "beta",
                                "tree_sha256": beta_hash,
                                "state": "available",
                            },
                        },
                        "loadout": {"shared": ["alpha"], "additions": {"claude": ["beta"]}},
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

            descriptor = measure_generation(desired, locations)
            assert isinstance(descriptor, GenerationDescriptor), descriptor
            self.assertEqual(parse_generation(descriptor.encode()), descriptor)

            with hold_locks(paths) as guard:
                assert isinstance(guard, LockGuard)
                gen_dir = build_or_reuse_generation(guard, descriptor)
                assert isinstance(gen_dir, Path), gen_dir

                self.assertEqual(
                    os.readlink(gen_dir / "views" / "shared" / "alpha"),
                    "../../library/alpha",
                )
                self.assertEqual(
                    os.readlink(gen_dir / "views" / "additions" / "claude" / "beta"),
                    "../../../library/beta",
                )
                self.assertEqual(
                    sorted(os.listdir(gen_dir / "views" / "effective" / "claude")),
                    ["alpha", "beta"],
                )

                # Rebuilding reuses the existing verified directory cleanly.
                reused = build_or_reuse_generation(guard, descriptor)
                self.assertEqual(reused, gen_dir)

                # Installed Generations are truly read-only across dirs, files, views, and record.
                skill_file = gen_dir / "library" / "alpha" / "SKILL.md"
                for check_path in (
                    gen_dir,
                    gen_dir / "generation.json",
                    gen_dir / "library",
                    gen_dir / "library" / "alpha",
                    skill_file,
                    gen_dir / "views" / "shared",
                ):
                    self.assertEqual(os.lstat(check_path).st_mode & 0o222, 0, check_path)

                with self.assertRaises(PermissionError):
                    skill_file.write_bytes(b"---\nname: alpha\n---\nTampered\n")

                # Restoring a write bit alone is refused as UNSAFE_TREE.
                os.chmod(skill_file, 0o644)
                writable_err = verify_generation(gen_dir)
                assert isinstance(writable_err, LoadoutError)
                self.assertEqual(writable_err.code, ErrorCode.UNSAFE_TREE)

                # Tampering bytes and re-freezing is caught by installed_tree hash verification.
                skill_file.write_bytes(b"---\nname: alpha\n---\nTampered\n")
                os.chmod(skill_file, 0o444)
                refused = verify_generation(gen_dir)
                assert isinstance(refused, LoadoutError)
                self.assertEqual(refused.code, ErrorCode.SOURCE_MISMATCH)

    def test_harness_lowering_conflict_checks_and_link_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = _paths(root)
            home = root / "home"
            (home / ".agents").mkdir(parents=True)
            (home / ".claude").mkdir(parents=True)

            desired = parse_desired(
                json.dumps(
                    {
                        "schema_version": 2,
                        "sources": {},
                        "library": {},
                        "loadout": {"shared": [], "additions": {"claude": []}},
                    }
                )
            )
            assert isinstance(desired, DesiredPolicy)
            locations = parse_locations(
                json.dumps(
                    {
                        "schema_version": 2,
                        "directory_roots": {},
                        "harness_bindings": {
                            "shared": {
                                "path": str(home / ".agents" / "skills"),
                                "view": {"kind": "shared"},
                            },
                            "claude": {
                                "path": str(home / ".claude" / "skills"),
                                "view": {"kind": "effective", "addition_set": "claude"},
                            },
                        },
                    }
                ),
                desired,
            )
            assert isinstance(locations, MachineBindings)

            links = lower_bindings(locations.harness_bindings, paths)
            assert not isinstance(links, LoadoutError), links
            self.assertIsNone(check_link_readiness(links))

            apply_link_delta((), links)
            self.assertIsNone(verify_links(links))

            # Removing claude binding cleans only the retired symlink.
            remaining = (links[0],)
            apply_link_delta(links, remaining)
            self.assertFalse((home / ".claude" / "skills").exists())
            self.assertIsNone(verify_links(remaining))

            # Conflicting views at the same destination refuse.
            conflicting = parse_locations(
                json.dumps(
                    {
                        "schema_version": 2,
                        "directory_roots": {},
                        "harness_bindings": {
                            "a": {
                                "path": str(home / ".agents" / "skills"),
                                "view": {"kind": "shared"},
                            },
                            "b": {
                                "path": str(home / ".agents" / "skills"),
                                "view": {"kind": "effective", "addition_set": "claude"},
                            },
                        },
                    }
                ),
                desired,
            )
            assert isinstance(conflicting, MachineBindings)
            refused = lower_bindings(conflicting.harness_bindings, paths)
            assert isinstance(refused, LoadoutError)
            self.assertEqual(refused.code, ErrorCode.TOPOLOGY_CONFLICT)

    def _publish_groups(
        self, root: Path, paths: ResolvedPaths, groups: dict[str, list[str]]
    ) -> None:
        source = root / "source"
        library: dict[str, dict[str, object]] = {}
        for skills in groups.values():
            for name in skills:
                if name not in library:
                    tree_hash = _write_skill(
                        source, name, f"---\nname: {name}\n---\n{name}\n".encode()
                    )
                    library[name] = {
                        "provider": "local",
                        "path": name,
                        "tree_sha256": tree_hash,
                        "state": "available",
                    }

        desired = parse_desired(
            json.dumps(
                {
                    "schema_version": 2,
                    "sources": {"local": {"kind": "directory"}},
                    "library": library,
                    "loadout": {"shared": [], "additions": groups},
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
            approved = approve_preparation(
                guard,
                desired,
                locations,
                prep.preparation_id,
                tuple(library),
                write_desired=False,
            )
            assert not isinstance(approved, LoadoutError), approved

            plan = build_publish_plan(paths, desired, locations)
            assert not isinstance(plan, LoadoutError), plan
            published = execute_plan(guard, plan)
            assert not isinstance(published, LoadoutError), published

    def test_project_attach_detach_refusals_and_git_exclude(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = _paths(root)
            project = root / "project"
            project.mkdir()

            # 1. Missing active Publication refuses cleanly.
            no_pub = attach_project_group(paths, "golang", project)
            assert isinstance(no_pub, LoadoutError)
            self.assertEqual(no_pub.code, ErrorCode.NOT_FOUND)

            self._publish_groups(root, paths, {"golang": ["alpha"], "rust": ["beta"]})

            # 2. Unknown addition group and invalid targets/group names refuse cleanly.
            unknown = attach_project_group(paths, "java", project)
            assert isinstance(unknown, LoadoutError)
            self.assertEqual(unknown.code, ErrorCode.NOT_FOUND)
            self.assertIn("golang", unknown.message)

            bad_group = attach_project_group(paths, "../escape", project)
            assert isinstance(bad_group, LoadoutError)
            self.assertEqual(bad_group.code, ErrorCode.INVALID_POLICY)

            for bad_target in (".", "../escape", "/abs/path", ".agents/skills/"):
                bad_rel = attach_project_group(paths, "golang", project, target_rel=bad_target)
                assert isinstance(bad_rel, LoadoutError), bad_target
                self.assertEqual(bad_rel.code, ErrorCode.INVALID_POLICY)

            # 3. Overlapping tool root refuses.
            overlap = attach_project_group(paths, "golang", paths.data_root)
            assert isinstance(overlap, LoadoutError)
            self.assertEqual(overlap.code, ErrorCode.TOPOLOGY_CONFLICT)

            # 4. Non-Git directory attach, idempotent re-attach, and detach work cleanly.
            res1 = attach_project_group(paths, "golang", project)
            assert isinstance(res1, AttachResult), res1
            self.assertTrue(res1.changed)
            self.assertEqual(res1.path, project / ".agents" / "skills")
            self.assertEqual(
                os.readlink(res1.path), str(paths.current_path / "views/additions/golang")
            )
            self.assertIsNone(res1.git_exclude_path)
            self.assertFalse(res1.git_exclude_updated)

            res_again = attach_project_group(paths, "golang", project)
            assert isinstance(res_again, AttachResult), res_again
            self.assertFalse(res_again.changed)

            # Switching directly to another group refuses with TOPOLOGY_CONFLICT.
            conflict_group = attach_project_group(paths, "rust", project)
            assert isinstance(conflict_group, LoadoutError)
            self.assertEqual(conflict_group.code, ErrorCode.TOPOLOGY_CONFLICT)

            # Custom target attaches independently.
            claude_res = attach_project_group(
                paths, "rust", project, target_rel=".claude/skills", update_git_exclude=False
            )
            assert isinstance(claude_res, AttachResult), claude_res
            self.assertTrue(claude_res.changed)

            # Detach removes only the attached link and is idempotent.
            det1 = detach_project_group(paths, project)
            assert isinstance(det1, DetachResult), det1
            self.assertTrue(det1.removed)
            self.assertEqual(det1.group, "golang")
            self.assertFalse((project / ".agents" / "skills").exists())

            det_again = detach_project_group(paths, project)
            assert isinstance(det_again, DetachResult), det_again
            self.assertFalse(det_again.removed)
            self.assertIsNone(det_again.group)

            # 5. Refusals for unmanaged directory, file, foreign symlink, and symlinked parent.
            (project / ".agents" / "skills").mkdir(parents=True)
            occ_dir = attach_project_group(paths, "golang", project)
            assert isinstance(occ_dir, LoadoutError)
            self.assertEqual(occ_dir.code, ErrorCode.UNMANAGED_STATE)
            self.assertIn("--target .omp/skills", occ_dir.message)
            det_dir = detach_project_group(paths, project)
            assert isinstance(det_dir, LoadoutError)
            self.assertEqual(det_dir.code, ErrorCode.UNMANAGED_STATE)
            (project / ".agents" / "skills").rmdir()

            (project / ".agents" / "skills").write_bytes(b"occupied")
            occ_file = attach_project_group(paths, "golang", project)
            assert isinstance(occ_file, LoadoutError)
            self.assertEqual(occ_file.code, ErrorCode.UNMANAGED_STATE)
            (project / ".agents" / "skills").unlink()

            (project / ".agents" / "skills").symlink_to("/tmp/foreign")
            occ_link = attach_project_group(paths, "golang", project)
            assert isinstance(occ_link, LoadoutError)
            self.assertEqual(occ_link.code, ErrorCode.UNMANAGED_STATE)
            det_link = detach_project_group(paths, project)
            assert isinstance(det_link, LoadoutError)
            self.assertEqual(det_link.code, ErrorCode.UNMANAGED_STATE)
            (project / ".agents" / "skills").unlink()

            outside = root / "outside"
            outside.mkdir()
            (outside / "skills").symlink_to(paths.current_path / "views" / "additions" / "golang")
            (project / "link-parent").symlink_to(outside)
            sym_parent = attach_project_group(
                paths, "golang", project, target_rel="link-parent/skills"
            )
            assert isinstance(sym_parent, LoadoutError)
            self.assertEqual(sym_parent.code, ErrorCode.UNMANAGED_STATE)
            sym_parent_det = detach_project_group(paths, project, target_rel="link-parent/skills")
            assert isinstance(sym_parent_det, LoadoutError)
            self.assertEqual(sym_parent_det.code, ErrorCode.UNMANAGED_STATE)
            self.assertTrue((outside / "skills").is_symlink())

            # 6. Normal Git repo updates info/exclude on attach and removes it on detach.
            repo = root / "git-repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            git_res = attach_project_group(paths, "golang", repo)
            assert isinstance(git_res, AttachResult), git_res
            self.assertTrue(git_res.git_exclude_updated)
            exclude_file = repo / ".git" / "info" / "exclude"
            self.assertEqual(git_res.git_exclude_path, exclude_file)
            self.assertIn("/.agents/skills", exclude_file.read_text(encoding="utf-8").splitlines())

            git_again = attach_project_group(paths, "golang", repo)
            assert isinstance(git_again, AttachResult), git_again
            self.assertFalse(git_again.git_exclude_updated)

            git_det = detach_project_group(paths, repo)
            assert isinstance(git_det, DetachResult), git_det
            self.assertTrue(git_det.removed)
            self.assertTrue(git_det.git_exclude_updated)
            self.assertNotIn(
                "/.agents/skills", exclude_file.read_text(encoding="utf-8").splitlines()
            )

            # Subdirectory attachment in a normal Git repo still removes its exclude on detach.
            sub = repo / "sub"
            sub.mkdir()
            sub_att = attach_project_group(paths, "golang", sub)
            assert isinstance(sub_att, AttachResult), sub_att
            self.assertTrue(sub_att.git_exclude_updated)
            self.assertIn(
                "/sub/.agents/skills", exclude_file.read_text(encoding="utf-8").splitlines()
            )
            sub_det = detach_project_group(paths, sub)
            assert isinstance(sub_det, DetachResult), sub_det
            self.assertTrue(sub_det.removed)
            self.assertTrue(sub_det.git_exclude_updated)
            self.assertNotIn(
                "/sub/.agents/skills", exclude_file.read_text(encoding="utf-8").splitlines()
            )

            # 7. Bare repo + linked worktree adds exclude on attach, preserves on detach.
            bare = root / "bare.git"
            subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "commit",
                    "--allow-empty",
                    "-m",
                    "init",
                    "-q",
                ],
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(repo), "push", "-q", str(bare), "HEAD:refs/heads/main"],
                check=True,
            )
            wt = root / "worktree-main"
            subprocess.run(
                ["git", "-C", str(bare), "worktree", "add", "-q", str(wt), "main"], check=True
            )

            wt_att = attach_project_group(paths, "golang", wt)
            assert isinstance(wt_att, AttachResult), wt_att
            bare_exclude = bare / "info" / "exclude"
            self.assertEqual(wt_att.git_exclude_path, bare_exclude)
            self.assertTrue(wt_att.git_exclude_updated)
            self.assertIn("/.agents/skills", bare_exclude.read_text(encoding="utf-8").splitlines())

            wt_det = detach_project_group(paths, wt)
            assert isinstance(wt_det, DetachResult), wt_det
            self.assertTrue(wt_det.removed)
            self.assertFalse(wt_det.git_exclude_updated)
            self.assertIn("/.agents/skills", bare_exclude.read_text(encoding="utf-8").splitlines())
