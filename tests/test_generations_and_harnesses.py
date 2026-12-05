"""
Tests for immutable layout-4 Generations and pure HarnessBinding symlinks.
"""

import json
import os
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
    apply_link_delta,
    check_link_readiness,
    lower_bindings,
    verify_links,
)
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
