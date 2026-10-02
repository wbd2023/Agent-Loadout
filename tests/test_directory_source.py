"""Selected Directory Skills are read safely and checked against tree-hash v2."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_loadout.config import parse_desired, parse_locations
from agent_loadout.errors import ErrorCode, LoadoutError
from agent_loadout.model import DesiredPolicy, DirectoryInspection, DirectoryLocations
from agent_loadout.sources import inspect_directory_skill

_TREE_V2 = "ea1cbc8442a03209bf8428c3ad534b26f9ff46fd6c666b474defb9524d6d984a"
_ROOT_TREE_V2 = "de1369629f11a84305943dda266c58ac73c3281e1dca8c615c2646aa7d844553"
_NESTED_BINARY_TREE_V2 = "473d4918c20a7510e2b0bf06b2dc45b0dd8078dc1c8d28c2b00c6711c42b49bc"
_SPLIT_UTF8_TREE_V2 = "5a9fc9ed850a27583eed8629e4d71de647cef78baa488167bb0d6b2cc0bcf4c3"


def skill_tree(parent: Path) -> tuple[Path, Path]:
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
) -> tuple[DesiredPolicy, DirectoryLocations]:
    desired_record: dict[str, object] = {
        "schema_version": 1,
        "sources": {"local": {"kind": "directory"}},
        "library": {
            "reviewer": {
                "provider": "local",
                "path": relative_path,
                "tree_sha256": expected,
                "state": "available",
            }
        },
        "loadout": {"shared": ["reviewer"], "additions": {"omp": [], "claude": []}},
    }
    desired = parse_desired(json.dumps(desired_record))
    assert isinstance(desired, DesiredPolicy), desired
    locations = parse_locations(
        json.dumps({"schema_version": 1, "directory_roots": {"local": str(root)}}), desired
    )
    assert isinstance(locations, DirectoryLocations), locations
    return desired, locations


class DirectorySourceTests(unittest.TestCase):
    def test_selected_nested_skill_matches_legacy_v2_hash_and_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, DirectoryInspection), result
            self.assertEqual(result.provider, "local")
            self.assertEqual(result.name, "reviewer")
            self.assertEqual(result.root, str(root))
            self.assertEqual(result.path, "skills/reviewer")
            self.assertEqual(result.tree_hash_version, 2)
            self.assertEqual(result.tree_sha256, _TREE_V2)
            self.assertEqual((skill / "docs" / "guide.txt").read_bytes(), b"Guide\n")

    def test_root_skill_selection_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "provider"
            root.mkdir()
            _ = (root / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n")
            os.chmod(root, 0o755)
            os.chmod(root / "SKILL.md", 0o644)
            desired, locations = selected_directory_config(root, _ROOT_TREE_V2, relative_path=".")
            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, DirectoryInspection), result
            self.assertEqual(
                (result.root, result.path, result.tree_sha256), (str(root), ".", _ROOT_TREE_V2)
            )

    def test_content_and_mode_changes_refuse_the_selected_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            guide = skill / "docs" / "guide.txt"
            _ = guide.write_bytes(b"Changed\n")
            changed = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(changed, LoadoutError)
            self.assertEqual(
                (changed.code, changed.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.tree_sha256"),
            )

            _ = guide.write_bytes(b"Guide\n")
            os.chmod(skill / "run.sh", 0o644)
            changed_mode = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(changed_mode, LoadoutError)
            self.assertEqual(
                (changed_mode.code, changed_mode.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.tree_sha256"),
            )

    def test_in_read_markdown_mutation_is_refused_before_returning_a_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            markdown = skill / "SKILL.md"
            original_read = os.read

            def read_and_truncate(fd: int, size: int) -> bytes:
                chunk = original_read(fd, size)
                if chunk and os.readlink(f"/proc/self/fd/{fd}") == str(markdown):
                    _ = markdown.write_bytes(b"---\nname: reviewer\n---\n")
                return chunk

            with patch("os.read", side_effect=read_and_truncate):
                result = inspect_directory_skill(desired, locations, "local", "reviewer")

            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

    def test_root_selection_and_payload_links_are_unsafe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root, skill = skill_tree(parent)
            alias = parent / "alias"
            alias.symlink_to(root, target_is_directory=True)
            desired, locations = selected_directory_config(alias)
            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "directory_roots.local")
            )

            linked = root / "linked"
            linked.symlink_to(root / "skills", target_is_directory=True)
            desired, locations = selected_directory_config(root, relative_path="linked/reviewer")
            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

            desired, locations = selected_directory_config(root)
            (skill / "escape").symlink_to(parent, target_is_directory=True)
            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

    def test_unsafe_filename_refusal_escapes_non_utf8_and_newline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            os.symlink(b"outside", os.fsencode(skill) + b"/\xff\n")

            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, LoadoutError)
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )
            message = result.message.encode("utf-8")
            self.assertIn(b"\\udcff", message)
            self.assertIn(b"\\n", message)
            self.assertNotIn(b"\n", message)

    def test_missing_roots_paths_and_wrong_provider_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root, _ = skill_tree(parent)
            desired, locations = selected_directory_config(parent / "absent")
            missing_root = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(missing_root, LoadoutError)
            self.assertEqual(
                (missing_root.code, missing_root.path),
                (ErrorCode.IO_FAILURE, "directory_roots.local"),
            )

            not_directory = parent / "plain"
            _ = not_directory.write_bytes(b"ordinary file")
            desired, locations = selected_directory_config(not_directory)
            wrong_root = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(wrong_root, LoadoutError)
            self.assertEqual(
                (wrong_root.code, wrong_root.path), (ErrorCode.UNSAFE_TREE, "directory_roots.local")
            )

            desired, locations = selected_directory_config(root, relative_path="missing/reviewer")
            missing_path = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(missing_path, LoadoutError)
            self.assertEqual(
                (missing_path.code, missing_path.path),
                (ErrorCode.IO_FAILURE, "library.reviewer.path"),
            )
            not_selected = inspect_directory_skill(desired, locations, "local", "other")
            assert isinstance(not_selected, LoadoutError)
            self.assertEqual(
                (not_selected.code, not_selected.path), (ErrorCode.INVALID_POLICY, "library.other")
            )

    def test_frontmatter_is_required_and_must_match_the_selected_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            _ = (skill / "SKILL.md").write_bytes(b"---\nname: other\n---\n")
            wrong_name = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(wrong_name, LoadoutError)
            self.assertEqual(
                (wrong_name.code, wrong_name.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

            (skill / "SKILL.md").unlink()
            missing = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(missing, LoadoutError)
            self.assertEqual(
                (missing.code, missing.path), (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path")
            )

    def test_nested_binary_skill_markdown_is_ordinary_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            nested = skill / "docs" / "SKILL.md"
            _ = nested.write_bytes(b"\xff\x00binary\nname: other\n")
            os.chmod(nested, 0o644)
            desired, locations = selected_directory_config(root, _NESTED_BINARY_TREE_V2)

            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, DirectoryInspection), result
            self.assertEqual(
                (result.name, result.tree_sha256), ("reviewer", _NESTED_BINARY_TREE_V2)
            )

    def test_root_markdown_validates_utf8_beyond_retained_prefix_and_at_eof(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            header = b"---\nname: reviewer\n---\n"
            for suffix in (b"\xff", b"\xc3"):
                with self.subTest(suffix=suffix):
                    _ = (skill / "SKILL.md").write_bytes(header + b"x" * 65_536 + suffix)
                    result = inspect_directory_skill(desired, locations, "local", "reviewer")
                    assert isinstance(result, LoadoutError), result
                    self.assertEqual(
                        (result.code, result.path),
                        (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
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

            result = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(result, DirectoryInspection), result
            self.assertEqual(result.tree_sha256, _SPLIT_UTF8_TREE_V2)

            _ = (root / "SKILL.md").write_bytes(payload[:-1] + b"Z")
            changed = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(changed, LoadoutError), changed
            self.assertEqual(
                (changed.code, changed.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.tree_sha256"),
            )

    def test_root_markdown_directory_is_walked_before_missing_metadata_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            markdown = skill / "SKILL.md"
            markdown.unlink()
            markdown.mkdir()
            missing = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(missing, LoadoutError), missing
            self.assertEqual(
                (missing.code, missing.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

            (markdown / "escape").symlink_to(root)
            unsafe = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(unsafe, LoadoutError), unsafe
            self.assertEqual(
                (unsafe.code, unsafe.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )

    def test_fifo_special_bits_and_non_utf8_skill_markdown_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            desired, locations = selected_directory_config(root)
            fifo = skill / "pipe"
            os.mkfifo(fifo)
            unsafe = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(unsafe, LoadoutError)
            self.assertEqual(unsafe.code, ErrorCode.UNSAFE_TREE)
            fifo.unlink()

            os.chmod(skill / "run.sh", 0o4644)
            unsafe_mode = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(unsafe_mode, LoadoutError)
            self.assertEqual(unsafe_mode.code, ErrorCode.UNSAFE_TREE)
            os.chmod(skill / "run.sh", 0o755)

            _ = (skill / "SKILL.md").write_bytes(b"---\nname: reviewer\n---\n\xff")
            invalid_utf8 = inspect_directory_skill(desired, locations, "local", "reviewer")
            assert isinstance(invalid_utf8, LoadoutError)
            self.assertEqual(
                (invalid_utf8.code, invalid_utf8.path),
                (ErrorCode.SOURCE_MISMATCH, "library.reviewer.path"),
            )

    def test_git_provider_cannot_be_inspected_as_directory(self) -> None:
        record: dict[str, object] = {
            "schema_version": 1,
            "sources": {
                "upstream": {
                    "kind": "git",
                    "repository": "https://example.org/skills.git",
                    "skill_roots": ["skills"],
                    "minimum_soak_seconds": 0,
                }
            },
            "library": {},
            "loadout": {"shared": [], "additions": {"omp": [], "claude": []}},
        }
        desired = parse_desired(json.dumps(record))
        assert isinstance(desired, DesiredPolicy)
        locations = parse_locations(None, desired)
        assert isinstance(locations, DirectoryLocations)
        result = inspect_directory_skill(desired, locations, "upstream", "reviewer")
        assert isinstance(result, LoadoutError)
        self.assertEqual((result.code, result.path), (ErrorCode.INVALID_POLICY, "sources.upstream"))

    def test_deep_tree_returns_structured_unsafe_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, skill = skill_tree(Path(directory))
            child = skill
            for _ in range(110):
                child /= "d"
                child.mkdir()
            desired, locations = selected_directory_config(root)

            previous_limit = sys.getrecursionlimit()
            try:
                sys.setrecursionlimit(120)
                result = inspect_directory_skill(desired, locations, "local", "reviewer")
            finally:
                sys.setrecursionlimit(previous_limit)

            assert isinstance(result, LoadoutError), result
            self.assertEqual(
                (result.code, result.path), (ErrorCode.UNSAFE_TREE, "library.reviewer.path")
            )
