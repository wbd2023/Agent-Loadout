"""
Checked traversal preserves complete content, descendant safety and consumer failures.
"""

import errno
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from asyncio import CancelledError
from pathlib import Path
from typing import override
from unittest.mock import patch

from agent_loadout.storage.filesystem import (
    UnsafeTreeError,
    UnsupportedRuntimeError,
    inspect_tree,
    open_directory_root,
)

type _TreeSummary = tuple[int, int]


class _FileSummary:
    def __init__(self) -> None:
        self._bytes: int = 0

    def update(self, chunk: bytes) -> None:
        self._bytes += len(chunk)

    def finish(self) -> _TreeSummary:
        return self._bytes, 1


class _DirectorySummary:
    def __init__(self) -> None:
        self._bytes: int = 0
        self._file_count: int = 0

    def add(self, _name: str, value: _TreeSummary) -> None:
        byte_count, file_count = value
        self._bytes += byte_count
        self._file_count += file_count

    def finish(self) -> _TreeSummary:
        return self._bytes, self._file_count


class _IgnoringDirectory:
    def add(self, _name: str, _value: _TreeSummary) -> None:
        return

    def finish(self) -> _TreeSummary:
        return 0, 0


def _file_consumer(_name: str, _mode: int, _is_root_entry: bool) -> _FileSummary:
    return _FileSummary()


def _directory_consumer(_mode: int) -> _DirectorySummary:
    return _DirectorySummary()


def _ignoring_directory_consumer(_mode: int) -> _IgnoringDirectory:
    return _IgnoringDirectory()


class FilesystemTests(unittest.TestCase):
    def test_root_handover_preserves_close_failure_and_closes_new_pin(self) -> None:
        failure = OSError(errno.EINTR, "close failed after releasing the descriptor")
        real_open = os.open
        real_close = os.close
        opened: dict[int, os.stat_result] = {}
        close_attempts: list[int] = []

        def tracked_open(
            path: str, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
        ) -> int:
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
            opened[fd] = os.fstat(fd)
            return fd

        def close_with_failure(fd: int) -> None:
            close_attempts.append(fd)
            real_close(fd)
            if len(close_attempts) == 1:
                raise failure

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "selected"
            root.mkdir()
            try:
                with (
                    patch("os.open", side_effect=tracked_open),
                    patch("os.close", side_effect=close_with_failure),
                    self.assertRaises(OSError) as raised,
                    open_directory_root(str(root)),
                ):
                    self.fail("root acquisition ignored a descriptor close failure")

                self.assertIs(raised.exception, failure)
                for fd in opened:
                    with self.assertRaises(OSError) as closed:
                        os.fstat(fd)
                    self.assertEqual(closed.exception.errno, errno.EBADF)
            finally:
                # Contain a leaked pin even when the regression fails.
                for fd, original in opened.items():
                    try:
                        current = os.fstat(fd)
                    except OSError as exc:
                        if exc.errno != errno.EBADF:
                            raise
                    else:
                        if os.path.samestat(original, current):
                            real_close(fd)

    def test_ascii_runtime_cannot_open_or_traverse_borrowed_roots(self) -> None:
        script = textwrap.dedent(
            """
            import os, sys
            from agent_loadout.storage.filesystem import (
                UnsupportedRuntimeError, inspect_tree, open_directory_root
            )

            assert sys.getfilesystemencoding() == "ascii"
            try:
                with open_directory_root(sys.argv[1] + "/caf\\u00e9"):
                    raise AssertionError("unsupported root opener succeeded")
            except UnsupportedRuntimeError:
                pass

            def unexpected_consumer(*args):
                raise AssertionError("unsupported traversal created a consumer")

            fd = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY)
            try:
                before = os.fstat(fd)
                try:
                    inspect_tree(
                        fd, ".",
                        file_consumer_factory=unexpected_consumer,
                        directory_consumer_factory=unexpected_consumer,
                    )
                except UnsupportedRuntimeError:
                    pass
                else:
                    raise AssertionError("borrowed descriptor bypassed runtime requirement")
                assert os.path.samestat(before, os.fstat(fd))
            finally:
                os.close(fd)
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-c", script, directory],
                env={
                    **os.environ,
                    "LC_ALL": "C",
                    "PYTHONCOERCECLOCALE": "0",
                    "PYTHONUTF8": "0",
                },
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_utf8_encoding_with_an_incompatible_error_handler_is_refused(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("sys.getfilesystemencodeerrors", return_value="strict"),
            self.assertRaises(UnsupportedRuntimeError),
            open_directory_root(directory),
        ):
            self.fail("unsupported filename error handler was accepted")

    def test_parent_selection_cannot_escape_borrowed_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root = parent / "provider"
            root.mkdir()
            outside = parent / "outside"
            outside.mkdir()
            _ = (outside / "payload").write_bytes(b"outside the selected root")

            with open_directory_root(str(root)) as root_fd, self.assertRaises(UnsafeTreeError):
                _ = inspect_tree(
                    root_fd,
                    "../outside",
                    file_consumer_factory=_file_consumer,
                    directory_consumer_factory=_directory_consumer,
                )

    def test_non_hash_consumers_count_binary_empty_and_nested_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "provider"
            selected = root / "selected"
            (selected / "assets").mkdir(parents=True)
            (selected / "vacant").mkdir()
            files = {
                "SKILL.md": bytes(range(256)) * 8193 + b"\x00\xfftail",
                "empty": b"",
                "assets/payload.bin": b"\xff\x00\xfe\nnested payload\r\n",
                "notes": b"A separate file\n",
            }
            for path in (root, selected, selected / "assets", selected / "vacant"):
                path.chmod(0o755)
            for relative_path, content in files.items():
                path = selected / relative_path
                _ = path.write_bytes(content)
                path.chmod(0o644)

            with open_directory_root(str(root)) as root_fd:
                result = inspect_tree(
                    root_fd,
                    "selected",
                    file_consumer_factory=_file_consumer,
                    directory_consumer_factory=_directory_consumer,
                )

            self.assertEqual(result, (2_097_450, 4))

    def test_ignoring_child_values_cannot_hide_an_unsafe_descendant(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            nested = root / "nested" / "deeper"
            nested.mkdir(parents=True)
            _ = (root / "ordinary").write_bytes(b"Consumed but discarded\n")
            (nested / "escape").symlink_to(root, target_is_directory=True)

            with open_directory_root(str(root)) as root_fd, self.assertRaises(UnsafeTreeError):
                _ = inspect_tree(
                    root_fd,
                    ".",
                    file_consumer_factory=_file_consumer,
                    directory_consumer_factory=_ignoring_directory_consumer,
                )

    def test_consumer_recursion_is_not_misreported_as_unsafe_tree_depth(self) -> None:
        failure = RecursionError("consumer recursion")

        class RecursiveFileSummary(_FileSummary):
            @override
            def update(self, chunk: bytes) -> None:
                raise failure

        def recursive_file_consumer(
            _name: str, _mode: int, _is_root_entry: bool
        ) -> RecursiveFileSummary:
            return RecursiveFileSummary()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _ = (root / "payload").write_bytes(b"x")

            with open_directory_root(str(root)) as root_fd:
                with self.assertRaises(RecursionError) as raised:
                    _ = inspect_tree(
                        root_fd,
                        ".",
                        file_consumer_factory=recursive_file_consumer,
                        directory_consumer_factory=_directory_consumer,
                    )

                self.assertIs(raised.exception, failure)
                result = inspect_tree(
                    root_fd,
                    ".",
                    file_consumer_factory=_file_consumer,
                    directory_consumer_factory=_directory_consumer,
                )

                self.assertEqual(result, (1, 1))

    def test_consumer_cancellation_survives_descriptor_close_failures(self) -> None:
        failure = CancelledError("consumer cancelled")
        real_close = os.close
        closed: list[int] = []

        class CancelledFileSummary(_FileSummary):
            @override
            def update(self, chunk: bytes) -> None:
                raise failure

        def cancelled_file_consumer(
            _name: str, _mode: int, _is_root_entry: bool
        ) -> CancelledFileSummary:
            return CancelledFileSummary()

        def fail_after_close(fd: int) -> None:
            real_close(fd)
            closed.append(fd)
            raise OSError(errno.EIO, "close failed after releasing the descriptor")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _ = (root / "payload").write_bytes(b"x")

            with open_directory_root(str(root)) as root_fd:
                before = os.fstat(root_fd)
                with (
                    patch("os.close", side_effect=fail_after_close),
                    self.assertRaises(CancelledError) as raised,
                ):
                    _ = inspect_tree(
                        root_fd,
                        ".",
                        file_consumer_factory=cancelled_file_consumer,
                        directory_consumer_factory=_directory_consumer,
                    )

                self.assertIs(raised.exception, failure)
                self.assertTrue(os.path.samestat(before, os.fstat(root_fd)))
                for fd in closed:
                    with self.assertRaises(OSError) as invalid:
                        os.fstat(fd)
                    self.assertEqual(invalid.exception.errno, errno.EBADF)

    def test_close_failure_refuses_an_otherwise_complete_tree(self) -> None:
        failure = OSError(errno.EIO, "close failed after releasing the descriptor")
        real_close = os.close
        closed: list[int] = []

        def fail_first_close(fd: int) -> None:
            real_close(fd)
            closed.append(fd)
            if len(closed) == 1:
                raise failure

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _ = (root / "payload").write_bytes(b"x")

            with open_directory_root(str(root)) as root_fd:
                before = os.fstat(root_fd)
                with (
                    patch("os.close", side_effect=fail_first_close),
                    self.assertRaises(OSError) as raised,
                ):
                    _ = inspect_tree(
                        root_fd,
                        ".",
                        file_consumer_factory=_file_consumer,
                        directory_consumer_factory=_directory_consumer,
                    )

                self.assertIs(raised.exception, failure)
                self.assertTrue(os.path.samestat(before, os.fstat(root_fd)))
                for fd in closed:
                    with self.assertRaises(OSError) as invalid:
                        os.fstat(fd)
                    self.assertEqual(invalid.exception.errno, errno.EBADF)

    def test_traversal_releases_descriptors_at_recursion_boundaries(self) -> None:
        script = textwrap.dedent(
            """
            import os
            import sys
            from agent_loadout.storage.filesystem import inspect_tree, open_directory_root

            class Consumer:
                def update(self, chunk):
                    pass
                def add(self, name, value):
                    pass
                def finish(self):
                    return None

            def inspect_at_depth(depth, root_fd):
                if depth:
                    return inspect_at_depth(depth - 1, root_fd)
                return inspect_tree(
                    root_fd, ".",
                    file_consumer_factory=lambda *_: Consumer(),
                    directory_consumer_factory=lambda _: Consumer(),
                )

            with open_directory_root(sys.argv[1]) as root_fd:
                root_state = os.fstat(root_fd)
                descriptors = set(os.listdir("/proc/self/fd"))
                original_limit = sys.getrecursionlimit()
                for limit in range(40, 80):
                    for headroom in range(3, 20):
                        sys.setrecursionlimit(limit)
                        try:
                            inspect_at_depth(limit - headroom, root_fd)
                        except RecursionError:
                            pass
                        finally:
                            sys.setrecursionlimit(original_limit)
                        after = set(os.listdir("/proc/self/fd"))
                        assert after == descriptors, (limit, headroom, descriptors, after)
                        assert os.path.samestat(root_state, os.fstat(root_fd))
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            nested = Path(directory)
            for _ in range(30):
                nested /= "nested"
                nested.mkdir()
            result = subprocess.run(
                [sys.executable, "-c", script, directory],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
