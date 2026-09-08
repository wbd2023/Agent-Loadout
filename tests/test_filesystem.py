from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from agent_loadout.filesystem import copy_tree, tree_hash, write_bytes


class FilesystemTests(unittest.TestCase):
    def test_tree_hash_distinguishes_ambiguous_legacy_structure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first"
            second = root / "second"
            first.mkdir(mode=0o755)
            second.mkdir(mode=0o755)

            mode = (0o644).to_bytes(4, "big")
            injected_record = b"F\0b\0" + mode + b"\0world"
            (first / "a").write_bytes(b"hello" + injected_record)
            (second / "a").write_bytes(b"hello")
            (second / "b").write_bytes(b"world")
            for path in (first / "a", second / "a", second / "b"):
                os.chmod(path, 0o644)

            self.assertNotEqual(tree_hash(first), tree_hash(second))

    def test_write_bytes_preserves_requested_mode_under_restrictive_umask(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "file"
            previous = os.umask(0o077)
            try:
                write_bytes(path, b"data", 0o644)
            finally:
                os.umask(previous)
            self.assertEqual(stat.S_IMODE(os.lstat(path).st_mode), 0o644)

    def test_copy_tree_can_copy_read_only_directories(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            destination = root / "destination"
            source.mkdir(mode=0o755)
            child = source / "child"
            child.mkdir(mode=0o755)
            (child / "file").write_text("data")
            os.chmod(child / "file", 0o444)
            os.chmod(child, 0o555)
            os.chmod(source, 0o555)

            copy_tree(source, destination)

            self.assertEqual((destination / "child" / "file").read_text(), "data")
            self.assertEqual(stat.S_IMODE(os.lstat(destination).st_mode), 0o555)
            self.assertEqual(stat.S_IMODE(os.lstat(destination / "child").st_mode), 0o555)
            self.assertEqual(
                stat.S_IMODE(os.lstat(destination / "child" / "file").st_mode),
                0o444,
            )


if __name__ == "__main__":
    unittest.main()
