"""
Tests for XDG path resolution, two-lock exclusion, and checked filesystem operations.
"""

import errno
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.integrity import DirectoryHashConsumer, FileHashConsumer
from agent_loadout.core.paths import ResolvedPaths, resolve_paths
from agent_loadout.storage.filesystem import (
    UnsafeTreeError,
    copy_tree,
    inspect_tree,
    open_directory_root,
    read_bytes_no_follow,
    remove_tree_no_follow,
    replace_symlink_atomic,
    scan_directory_skills,
    write_bytes_atomic,
)
from agent_loadout.storage.locks import LockGuard, hold_locks, parse_installation


class PathsTests(unittest.TestCase):
    def test_defaults_follow_xdg_from_home(self) -> None:
        paths = resolve_paths({"HOME": "/home/example"})

        assert isinstance(paths, ResolvedPaths)
        self.assertEqual(paths.config_root, Path("/home/example/.config/agent-loadout"))
        self.assertEqual(paths.state_root, Path("/home/example/.local/state/agent-loadout"))
        self.assertEqual(paths.cache_root, Path("/home/example/.cache/agent-loadout"))
        self.assertEqual(paths.data_root, Path("/home/example/.local/share/agent-loadout"))

    def test_explicit_xdg_overrides_and_rejects_relative_paths(self) -> None:
        paths = resolve_paths(
            {
                "HOME": "/home/example",
                "XDG_CONFIG_HOME": "/srv/cfg",
                "XDG_STATE_HOME": "/srv/state",
                "XDG_CACHE_HOME": "/srv/cache",
                "XDG_DATA_HOME": "/srv/data",
            }
        )
        assert isinstance(paths, ResolvedPaths)
        self.assertEqual(paths.data_root, Path("/srv/data/agent-loadout"))
        self.assertEqual(paths.current_path, Path("/srv/data/agent-loadout/current"))

        bad_home = resolve_paths({"HOME": "relative"})
        assert isinstance(bad_home, LoadoutError)
        self.assertEqual((bad_home.code, bad_home.path), (ErrorCode.INVALID_POLICY, "HOME"))

        bad_xdg = resolve_paths({"HOME": "/home/example", "XDG_DATA_HOME": "/a/../b"})
        assert isinstance(bad_xdg, LoadoutError)
        self.assertEqual((bad_xdg.code, bad_xdg.path), (ErrorCode.INVALID_POLICY, "XDG_DATA_HOME"))

    def test_overlapping_xdg_roots_are_refused(self) -> None:
        env = {
            "HOME": "/home/example",
            "XDG_CONFIG_HOME": "/srv/config",
            "XDG_STATE_HOME": "/srv/state",
            "XDG_CACHE_HOME": "/srv/cache",
            "XDG_DATA_HOME": "/srv/data",
        }
        paths = resolve_paths(env)
        assert isinstance(paths, ResolvedPaths)

        for var, value in (
            ("XDG_STATE_HOME", str(paths.generations_dir)),
            ("XDG_CACHE_HOME", env["XDG_DATA_HOME"]),
        ):
            with self.subTest(var=var):
                refused = resolve_paths({**env, var: value})
                assert isinstance(refused, LoadoutError)
                self.assertEqual(refused.code, ErrorCode.INVALID_POLICY)


class LocksTests(unittest.TestCase):
    def test_hold_locks_records_installation_and_blocks_concurrent_holder(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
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

            with hold_locks(paths) as guard:
                assert isinstance(guard, LockGuard), guard
                self.assertEqual(stat.S_IMODE(os.lstat(paths.state_root).st_mode), 0o700)
                recorded = parse_installation(read_bytes_no_follow(paths.installation_path))
                self.assertFalse(isinstance(recorded, LoadoutError))

                with hold_locks(paths) as second:
                    assert isinstance(second, LoadoutError)
                    self.assertEqual(second.code, ErrorCode.BUSY_LOCK)

            with hold_locks(paths) as reopened:
                assert isinstance(reopened, LockGuard), reopened

    def test_mismatched_data_root_for_same_state_root_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = resolve_paths(
                {
                    "HOME": str(root / "home"),
                    "XDG_STATE_HOME": str(root / "state"),
                    "XDG_DATA_HOME": str(root / "data-a"),
                }
            )
            second = resolve_paths(
                {
                    "HOME": str(root / "home"),
                    "XDG_STATE_HOME": str(root / "state"),
                    "XDG_DATA_HOME": str(root / "data-b"),
                }
            )
            assert isinstance(first, ResolvedPaths) and isinstance(second, ResolvedPaths)

            with hold_locks(first) as guard:
                assert isinstance(guard, LockGuard), guard

            with hold_locks(second) as refused:
                assert isinstance(refused, LoadoutError)
                self.assertEqual(refused.code, ErrorCode.INSTALLATION_CONFLICT)

    def test_mismatched_state_root_for_same_data_root_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = resolve_paths(
                {
                    "HOME": str(root / "home"),
                    "XDG_STATE_HOME": str(root / "state-a"),
                    "XDG_DATA_HOME": str(root / "data"),
                }
            )
            second = resolve_paths(
                {
                    "HOME": str(root / "home"),
                    "XDG_STATE_HOME": str(root / "state-b"),
                    "XDG_DATA_HOME": str(root / "data"),
                }
            )
            assert isinstance(first, ResolvedPaths) and isinstance(second, ResolvedPaths)

            with hold_locks(first) as guard:
                assert isinstance(guard, LockGuard), guard
                self.assertTrue(first.data_installation_path.is_file())

            with hold_locks(second) as refused:
                assert isinstance(refused, LoadoutError)
                self.assertEqual(refused.code, ErrorCode.INSTALLATION_CONFLICT)

    def test_unpaired_populated_data_root_refuses_fresh_state_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = resolve_paths(
                {
                    "HOME": str(root / "home"),
                    "XDG_STATE_HOME": str(root / "state-fresh"),
                    "XDG_DATA_HOME": str(root / "data-existing"),
                }
            )
            assert isinstance(paths, ResolvedPaths)
            (paths.generations_dir / "existing-gen").mkdir(parents=True)

            with hold_locks(paths) as refused:
                assert isinstance(refused, LoadoutError)
                self.assertEqual(refused.code, ErrorCode.INSTALLATION_CONFLICT)


class FilesystemPrimitivesTests(unittest.TestCase):
    def test_copy_tree_preserves_v2_hash_and_remove_tree_cleans_readonly_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            src = root / "src"
            skill = src / "alpha"
            (skill / "scripts").mkdir(parents=True)
            (skill / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nBody\n")
            (skill / "scripts" / "run.sh").write_bytes(b"#!/bin/sh\necho hi\n")
            os.chmod(skill / "scripts" / "run.sh", 0o755)
            os.chmod(skill / "SKILL.md", 0o444)
            os.chmod(skill / "scripts", 0o555)
            os.chmod(skill, 0o555)

            dest = root / "copied" / "alpha"
            dest.parent.mkdir()
            with open_directory_root(str(src)) as root_fd:
                copied_digest = copy_tree(
                    root_fd,
                    "alpha",
                    dest,
                    file_consumer_factory=lambda _n, mode, _r: FileHashConsumer(mode),
                    directory_consumer_factory=DirectoryHashConsumer,
                )

            with open_directory_root(str(dest.parent)) as dest_root_fd:
                verified_digest = inspect_tree(
                    dest_root_fd,
                    "alpha",
                    file_consumer_factory=lambda _n, mode, _r: FileHashConsumer(mode),
                    directory_consumer_factory=DirectoryHashConsumer,
                )

            self.assertEqual(copied_digest, verified_digest)
            remove_tree_no_follow(dest)
            self.assertFalse(dest.exists())
            remove_tree_no_follow(skill)

    def test_remove_tree_closes_descriptors_when_listing_fails(self) -> None:
        real_listdir = os.listdir

        def check_failure(tree: Path, fail_at: Path) -> None:
            failure = OSError(errno.EIO, "directory listing failed")
            listed: list[int] = []
            leaked: list[int] = []
            failed_directory = fail_at.stat()

            def fail_listing(fd: int) -> list[str]:
                listed.append(fd)
                if os.path.samestat(os.fstat(fd), failed_directory):
                    raise failure
                return real_listdir(fd)

            try:
                with (
                    patch("os.listdir", side_effect=fail_listing),
                    self.assertRaises(OSError) as raised,
                ):
                    remove_tree_no_follow(tree)
            finally:
                for fd in listed:
                    try:
                        os.fstat(fd)
                    except OSError as exc:
                        if exc.errno != errno.EBADF:
                            raise
                    else:
                        os.close(fd)
                        leaked.append(fd)

            self.assertIs(raised.exception, failure)
            self.assertEqual(leaked, [])

        for fail_nested in (False, True):
            with self.subTest(fail_nested=fail_nested), tempfile.TemporaryDirectory() as directory:
                tree = Path(directory) / "tree"
                child = tree / "child"
                child.mkdir(parents=True)
                check_failure(tree, child if fail_nested else tree)
                self.assertTrue(child.is_dir())
                remove_tree_no_follow(tree)
                self.assertFalse(tree.exists())

    def test_scan_directory_skills_stops_at_skill_roots_and_refuses_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "one" / "nested").mkdir(parents=True)
            (root / "one" / "SKILL.md").write_bytes(b"---\nname: one\n---\n")
            (root / "one" / "nested" / "SKILL.md").write_bytes(b"nested payload")
            (root / "group" / "two").mkdir(parents=True)
            (root / "group" / "two" / "SKILL.md").write_bytes(b"---\nname: two\n---\n")

            with open_directory_root(str(root)) as root_fd:
                self.assertEqual(scan_directory_skills(root_fd), ("group/two", "one"))

            (root / "escape").symlink_to("/tmp")
            with open_directory_root(str(root)) as root_fd, self.assertRaises(UnsafeTreeError):
                scan_directory_skills(root_fd)

    def test_atomic_file_and_symlink_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target_file = root / "record.json"
            write_bytes_atomic(target_file, b'{"a":1}', mode=0o600)
            self.assertEqual(read_bytes_no_follow(target_file), b'{"a":1}')
            self.assertEqual(stat.S_IMODE(os.lstat(target_file).st_mode), 0o600)

            write_bytes_atomic(target_file, b'{"a":2}', mode=0o600)
            self.assertEqual(read_bytes_no_follow(target_file), b'{"a":2}')

            link = root / "current"
            replace_symlink_atomic(link, "generations/first")
            self.assertEqual(os.readlink(link), "generations/first")
            replace_symlink_atomic(link, "generations/second")
            self.assertEqual(os.readlink(link), "generations/second")
