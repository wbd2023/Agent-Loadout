"""Selected Directory Skills are read safely and checked against tree-hash v2."""

import errno
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_loadout.core.config import (
    encode_desired,
    encode_locations,
    parse_desired,
    parse_locations,
)
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.model import (
    DesiredPolicy,
    DirectoryProvenance,
    MachineBindings,
    SkillInspection,
    SkillSubject,
    TreeIdentity,
)
from agent_loadout.sources.reader import inspect_skill

_TREE_V2 = "ea1cbc8442a03209bf8428c3ad534b26f9ff46fd6c666b474defb9524d6d984a"
_ROOT_TREE_V2 = "de1369629f11a84305943dda266c58ac73c3281e1dca8c615c2646aa7d844553"
_NESTED_BINARY_TREE_V2 = "473d4918c20a7510e2b0bf06b2dc45b0dd8078dc1c8d28c2b00c6711c42b49bc"
_SPLIT_UTF8_TREE_V2 = "5a9fc9ed850a27583eed8629e4d71de647cef78baa488167bb0d6b2cc0bcf4c3"
_MULTIBYTE_PREFIX_TREE_V2 = "3c203273306d8f31fee065b7d58340f40ab0cbfb4ff687ced7e4e24ff7d13a44"


def write_skill_tree(parent: Path) -> tuple[Path, Path]:
    root = parent / "provider"
    skill = root / "skills" / "reviewer"
    (skill / "docs").mkdir(parents=True)
    _ = (skill / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n\nInstructions\n")
    _ = (skill / "docs" / "guide.txt").write_bytes(b"Guide\n")
    _ = (skill / "run.sh").write_bytes(b"echo hello\n")
    for path, mode in (
        (skill, 0o755),
        (skill / "docs", 0o755),
        (skill / "SKILL.md", 0o644),
        (skill / "docs" / "guide.txt", 0o644),
        (skill / "run.sh", 0o755),
    ):
        os.chmod(path, mode)
    return root, skill


def selected_directory_config(
    root: Path, expected: str = _TREE_V2, *, relative_path: str = "skills/reviewer"
) -> tuple[DesiredPolicy, MachineBindings]:
    desired_record: dict[str, object] = {
        "schema_version": 2,
        "sources": {"local": {"kind": "directory"}},
        "library": {
            "reviewer": {
                "provider": "local",
                "path": relative_path,
                "tree_sha256": expected,
                "state": "available",
            }
        },
        "loadout": {"shared": ["reviewer"], "additions": {}},
    }
    desired = parse_desired(json.dumps(desired_record))
    assert isinstance(desired, DesiredPolicy), desired
    locations = parse_locations(
        json.dumps(
            {
                "schema_version": 2,
                "directory_roots": {"local": str(root)},
                "harness_bindings": {},
            }
        ),
        desired,
    )
    assert isinstance(locations, MachineBindings), locations
    return desired, locations


class DirectorySourceTests(unittest.TestCase):
    def test_selected_nested_skill_matches_legacy_v2_hash_and_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)

            result = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(result, SkillInspection), result
            self.assertEqual(
                result.subject,
                SkillSubject(
                    name="reviewer",
                    provider="local",
                    provenance=DirectoryProvenance(str(root), "skills/reviewer"),
                    tree=TreeIdentity(2, _TREE_V2),
                ),
            )
            self.assertEqual((skill / "docs" / "guide.txt").read_bytes(), b"Guide\n")

    def test_root_skill_selection_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "provider"
            root.mkdir()
            _ = (root / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n")
            os.chmod(root, 0o755)
            os.chmod(root / "SKILL.md", 0o644)
            desired, locations = selected_directory_config(root, _ROOT_TREE_V2, relative_path=".")

            result = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(result, SkillInspection), result
            self.assertEqual(
                (result.subject.provenance, result.subject.tree.sha256),
                (DirectoryProvenance(str(root), "."), _ROOT_TREE_V2),
            )

    def test_machine_root_can_contain_a_literal_posix_backslash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "provider\\literal"
            root.mkdir()
            _ = (root / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n")
            os.chmod(root, 0o755)
            os.chmod(root / "SKILL.md", 0o644)
            desired, locations = selected_directory_config(root, _ROOT_TREE_V2, relative_path=".")

            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, SkillInspection), result
            self.assertEqual(
                (result.subject.provenance, result.subject.tree.sha256),
                (DirectoryProvenance(str(root), "."), _ROOT_TREE_V2),
            )

    def test_content_and_mode_changes_refuse_the_selected_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            guide = skill / "docs" / "guide.txt"
            _ = guide.write_bytes(b"Changed\n")

            changed = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(changed, LoadoutError)
            self.assertEqual(
                (changed.code, changed.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.tree_sha256"),
            )

            _ = guide.write_bytes(b"Guide\n")
            os.chmod(skill / "run.sh", 0o644)

            changed_mode = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(changed_mode, LoadoutError)
            self.assertEqual(
                (changed_mode.code, changed_mode.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.tree_sha256"),
            )

    def test_nested_binary_skill_markdown_is_ordinary_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            nested = skill / "docs" / "SKILL.md"
            _ = nested.write_bytes(b"\xff\x00binary\nname: other\n")
            os.chmod(nested, 0o644)
            desired, locations = selected_directory_config(root, _NESTED_BINARY_TREE_V2)

            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, SkillInspection), result
            self.assertEqual(
                (result.subject.name, result.subject.tree.sha256),
                ("reviewer", _NESTED_BINARY_TREE_V2),
            )

    def test_root_markdown_hashes_suffix_and_decodes_across_chunk_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "provider"
            root.mkdir()
            header = b"---\nname: reviewer\n---\n"
            payload = (
                header + b"x" * (1_048_576 - len(header) - 1) + "\u00e9".encode("utf-8") + b"\n"
            )
            _ = (root / "SKILL.md").write_bytes(payload)
            os.chmod(root, 0o755)
            os.chmod(root / "SKILL.md", 0o644)
            desired, locations = selected_directory_config(
                root, _SPLIT_UTF8_TREE_V2, relative_path="."
            )

            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, SkillInspection), result
            self.assertEqual(result.subject.tree.sha256, _SPLIT_UTF8_TREE_V2)

            _ = (root / "SKILL.md").write_bytes(payload[:-1] + b"Z")
            changed = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(changed, LoadoutError), changed
            self.assertEqual(
                (changed.code, changed.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.tree_sha256"),
            )

    def test_git_inspection_requires_cache_paths(self) -> None:
        record: dict[str, object] = {
            "schema_version": 2,
            "sources": {
                "upstream": {
                    "kind": "git",
                    "repository": "https://example.org/skills.git",
                    "skill_roots": ["skills"],
                    "minimum_soak_seconds": 0,
                }
            },
            "library": {},
            "loadout": {"shared": [], "additions": {}},
        }
        desired = parse_desired(json.dumps(record))
        assert isinstance(desired, DesiredPolicy)
        locations = parse_locations(None, desired)
        assert isinstance(locations, MachineBindings)

        result = inspect_skill(desired, locations, "upstream", "reviewer")

        assert isinstance(result, LoadoutError)
        self.assertEqual((result.code, result.path), (ErrorCode.INVALID_POLICY, "sources.upstream"))

    def test_unselected_name_precedes_missing_machine_binding(self) -> None:
        desired, _ = selected_directory_config(Path("/not-opened"))

        result = inspect_skill(desired, MachineBindings({}, {}), "local", "absent")

        assert isinstance(result, LoadoutError), result
        self.assertEqual((result.code, result.path), (ErrorCode.INVALID_POLICY, "library.absent"))

    def test_missing_roots_paths_and_wrong_provider_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root, _ = write_skill_tree(parent)
            desired, locations = selected_directory_config(parent / "absent")

            missing_root = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(missing_root, LoadoutError)
            self.assertEqual(
                (missing_root.code, missing_root.path),
                (ErrorCode.IO_FAILURE, "directory_roots.local"),
            )

            not_directory = parent / "plain"
            _ = not_directory.write_bytes(b"ordinary file")
            desired, locations = selected_directory_config(not_directory)

            wrong_root = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(wrong_root, LoadoutError)
            self.assertEqual(
                (wrong_root.code, wrong_root.path), (ErrorCode.UNSAFE_TREE, "directory_roots.local")
            )

            desired, locations = selected_directory_config(root, relative_path="missing/reviewer")

            missing_path = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(missing_path, LoadoutError)
            self.assertEqual(
                (missing_path.code, missing_path.path),
                (ErrorCode.IO_FAILURE, "library.reviewer.path"),
            )

            not_selected = inspect_skill(desired, locations, "local", "other")

            assert isinstance(not_selected, LoadoutError)
            self.assertEqual(
                (not_selected.code, not_selected.path), (ErrorCode.INVALID_POLICY, "library.other")
            )

    def test_unknown_source_selectors_have_safe_diagnostic_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, _ = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            for provider, name, path in (
                ("\ud800", "reviewer", "sources.'\\ud800'"),
                ("local", "bad\nname", "library.'bad\\nname'"),
            ):
                with self.subTest(path=path):
                    result = inspect_skill(desired, locations, provider, name)
                    assert isinstance(result, LoadoutError), result
                    self.assertEqual((result.code, result.path), (ErrorCode.INVALID_POLICY, path))
                    self.assertEqual(result.path.encode("utf-8").decode("utf-8"), path)

    def test_unsupported_filesystem_runtime_is_a_global_refusal(self) -> None:
        script = textwrap.dedent(
            """
            import sys
            from agent_loadout.core.config import parse_desired, parse_locations
            from agent_loadout.core.errors import LoadoutError
            from agent_loadout.core.model import DesiredPolicy, MachineBindings
            from agent_loadout.sources.reader import inspect_skill

            desired = parse_desired(sys.argv[1])
            assert isinstance(desired, DesiredPolicy), desired
            locations = parse_locations(sys.argv[2], desired)
            assert isinstance(locations, MachineBindings), locations
            assert sys.getfilesystemencoding() == "ascii"
            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError), result
            assert (result.code.value, result.path) == ("unsupported-runtime", "$"), result
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            root, _ = write_skill_tree(Path(directory) / "caf\u00e9")
            desired, locations = selected_directory_config(root)
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    encode_desired(desired).decode("utf-8"),
                    json.dumps(json.loads(encode_locations(locations))),
                ],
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

    def test_root_selection_and_payload_links_are_unsafe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root, skill = write_skill_tree(parent)
            alias = parent / "alias"
            alias.symlink_to(root, target_is_directory=True)
            desired, locations = selected_directory_config(alias)
            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "directory_roots.local")
            )

            linked = root / "linked"
            linked.symlink_to(root / "skills", target_is_directory=True)
            desired, locations = selected_directory_config(root, relative_path="linked/reviewer")
            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

            desired, locations = selected_directory_config(root)
            (skill / "escape").symlink_to(parent, target_is_directory=True)
            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

    def test_unsafe_filename_refusal_escapes_non_utf8_and_newline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            os.symlink(b"outside", os.fsencode(skill) + b"/\xff\n")

            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )
            message = result.message.encode("utf-8")
            self.assertIn(b"\\udcff", message)
            self.assertIn(b"\\n", message)
            self.assertNotIn(b"\n", message)

    def test_fifo_special_bits_and_non_utf8_skill_markdown_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            fifo = skill / "pipe"
            os.mkfifo(fifo)
            unsafe = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(unsafe, LoadoutError)
            self.assertEqual(unsafe.code, ErrorCode.UNSAFE_TREE)
            fifo.unlink()

            os.chmod(skill / "run.sh", 0o4644)
            unsafe_mode = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(unsafe_mode, LoadoutError)
            self.assertEqual(unsafe_mode.code, ErrorCode.UNSAFE_TREE)
            os.chmod(skill / "run.sh", 0o755)

            _ = (skill / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n\xff")
            invalid_utf8 = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(invalid_utf8, LoadoutError)
            self.assertEqual(
                (invalid_utf8.code, invalid_utf8.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

    def test_deep_tree_returns_structured_unsafe_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            child = skill
            for _ in range(110):
                child /= "d"
                child.mkdir()
            desired, locations = selected_directory_config(root)

            previous_limit = sys.getrecursionlimit()
            try:
                sys.setrecursionlimit(120)
                result = inspect_skill(desired, locations, "local", "reviewer")
            finally:
                sys.setrecursionlimit(previous_limit)

            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

    def test_frontmatter_is_required_and_must_match_the_selected_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            _ = (skill / "SKILL.md").write_bytes(b"---\nname: other\n---\n")

            wrong_name = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(wrong_name, LoadoutError)
            self.assertEqual(
                (wrong_name.code, wrong_name.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

            (skill / "SKILL.md").unlink()

            missing = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(missing, LoadoutError)
            self.assertEqual(
                (missing.code, missing.path), (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path")
            )

    def test_root_markdown_validates_utf8_beyond_retained_prefix_and_at_eof(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            header = b"---\nname: reviewer\n---\n"
            for suffix in (b"\xff", b"\xc3"):
                with self.subTest(suffix=suffix):
                    _ = (skill / "SKILL.md").write_bytes(header + b"x" * 65_536 + suffix)
                    result = inspect_skill(desired, locations, "local", "reviewer")
                    assert isinstance(result, LoadoutError), result
                    self.assertEqual(
                        (result.code, result.path),
                        (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
                    )

    def test_prefix_limit_counts_characters_and_requires_the_closing_delimiter(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "provider"
            root.mkdir()
            header = "---\nname: reviewer\nnote: "
            tail = "\n---\n"
            padding = "\u00e9" * (65_536 - len(header) - len(tail))
            markdown = root / "SKILL.md"
            _ = markdown.write_bytes((header + padding + tail).encode("utf-8"))
            os.chmod(root, 0o755)
            os.chmod(markdown, 0o644)
            desired, locations = selected_directory_config(
                root, _MULTIBYTE_PREFIX_TREE_V2, relative_path="."
            )

            accepted = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(accepted, SkillInspection), accepted
            self.assertEqual(accepted.subject.tree.sha256, _MULTIBYTE_PREFIX_TREE_V2)

            _ = markdown.write_bytes((header + padding + "\u00e9\u00e9" + tail).encode("utf-8"))
            refused = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(refused, LoadoutError), refused
            self.assertEqual(
                (refused.code, refused.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

    def test_prefix_limit_counts_crlf_without_newline_translation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)

            # Normalizing CRLF would move the closing delimiter inside the limit.
            header = "---\r\nname: reviewer\r\nnote: "
            closing = "\r\n---"
            padding = "x" * (65_537 - len(header) - len(closing))
            _ = (skill / "SKILL.md").write_bytes(
                (header + padding + closing + "\r\n").encode("utf-8")
            )

            result = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

    def test_retained_delimiter_requires_a_real_line_boundary(self) -> None:
        cases = (
            ("", "0bb91e43c5791ddd12b147cebd8a6e4bebf2d0f306722be4a22fa735e46ec1a6", True),
            ("\n", "706166393be3bcc72f7cf5c7d81c1c114c82282465f47f170a98314684ccccea", True),
            ("\r\n", "d286804a01223b043c1d1815cbf9a0eb7342a6803d2b3af3fa0b9560667a10db", True),
            ("\u2028", "74c633dde74fe0f72dd77b093b0157dd7ceae73dab352785e37b81db9e6d3249", True),
            (
                "not-a-delimiter\n",
                "2160b5c668353c7a13563aee6ca03c6f6eae7a1ab6f3f549ee7999497c74da69",
                False,
            ),
            ("\t\n", "a0f3bd406eeb62746f75bf341068d610baf8efbb01cc5ff8616b359dedfd9efb", False),
        )
        header = "---\nname: reviewer\nnote: "
        prefix = header + "x" * (65_536 - len(header) - len("\n---")) + "\n---"
        original_read = os.read

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "provider"
            root.mkdir()
            os.chmod(root, 0o755)
            markdown = root / "SKILL.md"
            for read_limit in (1_048_576, 65_536):
                for suffix, expected, accepted in cases:
                    with self.subTest(read_limit=read_limit, suffix=suffix):
                        _ = markdown.write_bytes((prefix + suffix).encode("utf-8"))
                        os.chmod(markdown, 0o644)
                        desired, locations = selected_directory_config(
                            root, expected, relative_path="."
                        )

                        def read_partition(fd: int, size: int, *, limit: int = read_limit) -> bytes:
                            return original_read(fd, min(size, limit))

                        with patch("os.read", side_effect=read_partition):
                            result = inspect_skill(desired, locations, "local", "reviewer")

                        if accepted:
                            assert isinstance(result, SkillInspection), result
                            self.assertEqual(result.subject.tree.sha256, expected)
                        else:
                            assert isinstance(result, LoadoutError), result
                            self.assertEqual(
                                (result.code, result.path),
                                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
                            )

    def test_in_read_markdown_mutation_is_refused_before_returning_a_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            markdown = skill / "SKILL.md"
            original_read = os.read

            def read_and_truncate(fd: int, size: int) -> bytes:
                chunk = original_read(fd, size)
                if chunk and os.readlink(f"/proc/self/fd/{fd}") == str(markdown):
                    _ = markdown.write_bytes(b"---\nname: reviewer\n---\n")
                return chunk

            with patch("os.read", side_effect=read_and_truncate):
                result = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

    def test_final_root_rebinding_refusal_precedes_metadata_and_hash_mismatch(self) -> None:
        def assert_rebinding(replacement: str, code: ErrorCode) -> None:
            with tempfile.TemporaryDirectory() as directory:
                parent = Path(directory)
                root, skill = write_skill_tree(parent)
                desired, locations = selected_directory_config(root)
                markdown = skill / "SKILL.md"
                _ = markdown.write_bytes(b"---\nname: other\n---\n")
                original_read = os.read
                rebound = False

                def rebind_after_read(fd: int, size: int) -> bytes:
                    nonlocal rebound
                    chunk = original_read(fd, size)
                    if (
                        chunk
                        and not rebound
                        and os.readlink(f"/proc/self/fd/{fd}") == str(markdown)
                    ):
                        original = parent / "prior-provider"
                        _ = root.rename(original)
                        if replacement == "directory":
                            root.mkdir()
                        elif replacement == "symlink":
                            root.symlink_to(original, target_is_directory=True)
                        rebound = True
                    return chunk

                with patch("os.read", side_effect=rebind_after_read):
                    result = inspect_skill(desired, locations, "local", "reviewer")

                assert isinstance(result, LoadoutError), result
                self.assertEqual((result.code, result.path), (code, "directory_roots.local"))

        for replacement, code in (
            ("directory", ErrorCode.SOURCE_MISMATCH),
            ("missing", ErrorCode.IO_FAILURE),
            ("symlink", ErrorCode.UNSAFE_TREE),
        ):
            with self.subTest(replacement=replacement):
                assert_rebinding(replacement, code)

    def test_markdown_eof_refusal_precedes_an_unsafe_later_sibling(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            _ = (skill / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n\xc3")
            (skill / "later").symlink_to(root)
            original_listdir = os.listdir

            def metadata_first(fd: int) -> list[str]:
                names = original_listdir(fd)
                if os.readlink(f"/proc/self/fd/{fd}") == str(skill):
                    return ["SKILL.md", *(name for name in names if name != "SKILL.md")]
                return names

            with patch("os.listdir", side_effect=metadata_first):
                result = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

    def test_read_failure_is_not_replaced_by_pending_utf8_eof_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            markdown = skill / "SKILL.md"
            _ = markdown.write_bytes(b"---\nname: reviewer\n---\n\xc3")
            original_read = os.read
            read_metadata = False

            def fail_after_metadata_chunk(fd: int, size: int) -> bytes:
                nonlocal read_metadata
                if os.readlink(f"/proc/self/fd/{fd}") != str(markdown):
                    return original_read(fd, size)
                if read_metadata:
                    raise OSError(errno.EIO, "read failed")
                read_metadata = True
                return original_read(fd, size)

            with patch("os.read", side_effect=fail_after_metadata_chunk):
                result = inspect_skill(desired, locations, "local", "reviewer")

            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path), (ErrorCode.IO_FAILURE, "library.reviewer.path")
            )

    def test_root_markdown_directory_is_walked_before_missing_metadata_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            markdown = skill / "SKILL.md"
            markdown.unlink()
            markdown.mkdir()
            missing = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(missing, LoadoutError), missing
            self.assertEqual(
                (missing.code, missing.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

            (markdown / "escape").symlink_to(root)
            unsafe = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(unsafe, LoadoutError), unsafe
            self.assertEqual(
                (unsafe.code, unsafe.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

    def test_missing_markdown_does_not_hide_an_unsafe_descendant(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            (skill / "SKILL.md").unlink()
            (skill / "docs" / "escape").symlink_to(root)

            result = inspect_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

    def test_failures_release_descriptors_for_later_inspections(self) -> None:
        script = textwrap.dedent(
            """
            import errno, os, resource, sys
            from pathlib import Path
            from unittest.mock import patch
            from agent_loadout.core.config import parse_desired, parse_locations
            from agent_loadout.core.errors import ErrorCode, LoadoutError
            from agent_loadout.core.model import DesiredPolicy, MachineBindings, SkillInspection
            from agent_loadout.sources.reader import inspect_skill

            desired = parse_desired(sys.argv[1])
            assert isinstance(desired, DesiredPolicy), desired
            locations = parse_locations(sys.argv[2], desired)
            assert isinstance(locations, MachineBindings), locations
            root = Path(locations.directory_roots["local"])
            markdown = root / "skills/reviewer/SKILL.md"
            original = markdown.read_bytes()
            escape = markdown.parent / "escape"
            original_read = os.read
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            budget = 64 if soft == resource.RLIM_INFINITY else min(64, soft)
            resource.setrlimit(resource.RLIMIT_NOFILE, (budget, hard))

            def inspect():
                return inspect_skill(desired, locations, "local", "reviewer")

            def fail_read(fd, size):
                if os.readlink(f"/proc/self/fd/{fd}") == str(markdown):
                    raise OSError(errno.EIO, "read failed")
                return original_read(fd, size)

            for _ in range(80):
                escape.symlink_to(root)
                refused = inspect()
                assert isinstance(refused, LoadoutError) and refused.code is ErrorCode.UNSAFE_TREE
                escape.unlink()
                markdown.write_bytes(b"---\\nname: reviewer\\n---\\n\\xc3")
                refused = inspect()
                assert isinstance(refused, LoadoutError)
                assert refused.code is ErrorCode.SOURCE_MISMATCH
                markdown.write_bytes(original)
                with patch("os.read", fail_read):
                    refused = inspect()
                assert isinstance(refused, LoadoutError) and refused.code is ErrorCode.IO_FAILURE
                accepted = inspect()
                assert isinstance(accepted, SkillInspection), accepted
                assert accepted.subject.tree.sha256 == (
                    desired.providers["local"].entries["reviewer"].tree_sha256
                )
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            root, _ = write_skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    encode_desired(desired).decode("utf-8"),
                    encode_locations(locations).decode("utf-8"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
