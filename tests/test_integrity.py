"""Tree-hash v2 filename encoding is independent of native filesystem decoding."""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

_MIXED_NAMES_TREE_V2 = "5a219db850d7bfade6a23442b50a7038b1257137561afc7f738e947b1b09f2a7"


class IntegrityTests(unittest.TestCase):
    def test_named_node_hash_is_independent_of_process_filesystem_encoding(self) -> None:
        script = textwrap.dedent(
            """
            import hashlib, sys
            from agent_loadout.core.integrity import directory_node_digest, file_node_digest

            assert sys.getfilesystemencoding() == sys.argv[1]
            children = [
                ("\\U0001f680", file_node_digest(hashlib.sha256(b"emoji").digest(), mode=0o644)),
                ("\\udcff", file_node_digest(hashlib.sha256(b"raw").digest(), mode=0o644)),
            ]
            actual = directory_node_digest(children, mode=0o755).hex()
            assert actual == sys.argv[2], actual
            """
        )
        for utf8, encoding in (("0", "ascii"), ("1", "utf-8")):
            with self.subTest(filesystem_encoding=encoding):
                result = subprocess.run(
                    [sys.executable, "-c", script, encoding, _MIXED_NAMES_TREE_V2],
                    env={
                        **os.environ,
                        "LC_ALL": "C",
                        "PYTHONCOERCECLOCALE": "0",
                        "PYTHONUTF8": utf8,
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_utf8_locale_preserves_v2_without_utf8_mode(self) -> None:
        script = textwrap.dedent(
            """
            import sys
            from agent_loadout.storage.filesystem import inspect_tree, open_directory_root
            from agent_loadout.core.integrity import FileHashConsumer, DirectoryHashConsumer

            assert sys.flags.utf8_mode == 0
            assert sys.getfilesystemencoding() == "utf-8"
            with open_directory_root(sys.argv[1]) as root_fd:
                actual = inspect_tree(
                    root_fd, "skill",
                    file_consumer_factory=lambda name, mode, is_root: FileHashConsumer(mode),
                    directory_consumer_factory=DirectoryHashConsumer,
                )
            assert actual.hex() == sys.argv[2], actual.hex()
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            skill = Path(directory) / "skill"
            skill.mkdir()
            skill.chmod(0o755)
            for name, content in ((b"\xf0\x9f\x9a\x80", b"emoji"), (b"\xff", b"raw")):
                path = os.fsencode(skill) + b"/" + name
                with open(path, "wb") as stream:
                    _ = stream.write(content)
                os.chmod(path, 0o644)

            result = subprocess.run(
                [sys.executable, "-c", script, directory, _MIXED_NAMES_TREE_V2],
                env={
                    **os.environ,
                    "LC_ALL": "C.UTF-8",
                    "PYTHONCOERCECLOCALE": "0",
                    "PYTHONUTF8": "0",
                },
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
