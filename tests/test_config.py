from __future__ import annotations

import json
import unittest

from agent_loadout.config import (
    canonical_desired_bytes,
    desired_semantic_value,
    desired_state_id,
    parse_desired_bytes,
    parse_desired_value,
)
from agent_loadout.errors import LoadoutError
from agent_loadout.model import Harness, LibraryState

_SHA256 = "a" * 64
_REVISION = "b" * 40


def valid_document() -> dict[str, object]:
    return {
        "schema_version": 1,
        "sources": {
            "william": {"kind": "directory", "root": "/home/william/skills"},
            "matt-pocock": {
                "kind": "git",
                "repository": "https://github.com/mattpocock/skills.git",
                "skill_roots": ["skills"],
                "minimum_soak_seconds": 604800,
            },
        },
        "library": {
            "cloud-tool": {
                "provider": "matt-pocock",
                "revision": _REVISION,
                "path": "skills/cloud-tool",
                "tree_sha256": _SHA256,
                "state": "available",
            },
            "local-tool": {
                "provider": "william",
                "path": "local-tool",
                "tree_sha256": _SHA256,
                "state": "available",
            },
            "retired-tool": {
                "provider": "william",
                "path": "retired-tool",
                "tree_sha256": _SHA256,
                "state": "archived",
                "archive_reason": "Superseded by cloud-tool.",
                "former_names": ["legacy-tool"],
            },
        },
        "loadout": {
            "shared": ["local-tool"],
            "additions": {"omp": ["cloud-tool"], "claude": ["cloud-tool"]},
        },
    }


class DesiredConfigurationTests(unittest.TestCase):
    def test_parses_realistic_directory_and_git_configuration(self) -> None:
        state = parse_desired_value(valid_document())

        self.assertEqual(state.library["cloud-tool"].revision, _REVISION)
        self.assertIsNone(state.library["local-tool"].revision)
        self.assertEqual(state.library["retired-tool"].state, LibraryState.archived)
        self.assertEqual(state.loadout.additions[Harness.omp], ("cloud-tool",))
        self.assertEqual(state.loadout.additions[Harness.claude], ("cloud-tool",))

    def test_semantic_identity_ignores_json_formatting_and_object_key_order(self) -> None:
        document = valid_document()
        compact = json.dumps(document, separators=(",", ":")).encode()
        reordered = json.dumps(
            {
                "loadout": document["loadout"],
                "library": document["library"],
                "sources": document["sources"],
                "schema_version": 1,
            },
            indent=2,
        ).encode()

        compact_state = parse_desired_bytes(compact)
        reordered_state = parse_desired_bytes(reordered)

        self.assertEqual(desired_state_id(compact_state), desired_state_id(reordered_state))
        self.assertEqual(
            canonical_desired_bytes(compact_state), canonical_desired_bytes(reordered_state)
        )
        self.assertEqual(
            json.loads(canonical_desired_bytes(compact_state)),
            desired_semantic_value(compact_state),
        )

    def test_normalizes_equivalent_https_repository_formatting(self) -> None:
        canonical = parse_desired_value(valid_document())
        equivalent = valid_document()
        equivalent["sources"]["matt-pocock"]["repository"] = (
            "HTTPS://GITHUB.COM:443/mattpocock/skills.git/"
        )

        normalized = parse_desired_value(equivalent)

        self.assertEqual(
            desired_semantic_value(normalized)["sources"]["matt-pocock"]["repository"],
            "https://github.com/mattpocock/skills.git",
        )
        self.assertEqual(desired_state_id(canonical), desired_state_id(normalized))

    def test_rejects_unknown_fields_and_duplicate_json_keys(self) -> None:
        document = valid_document()
        document["ignored"] = True
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)
        with self.assertRaises(LoadoutError):
            parse_desired_bytes(b'{"schema_version":1,"schema_version":1}')

    def test_rejects_unsafe_source_and_library_paths(self) -> None:
        document = valid_document()
        document["sources"]["william"]["root"] = "/home/william/../skills"
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        document["library"]["local-tool"]["path"] = "../local-tool"
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

    def test_rejects_library_key_that_does_not_match_its_path_basename(self) -> None:
        document = valid_document()
        document["library"]["local-tool"]["path"] = "different-tool"

        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

    def test_rejects_source_kind_field_mismatches(self) -> None:
        document = valid_document()
        document["sources"]["matt-pocock"]["root"] = "/unexpected"
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        document["library"]["local-tool"]["revision"] = _REVISION
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        del document["library"]["cloud-tool"]["revision"]
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

    def test_rejects_archived_exposure_and_former_name_collisions(self) -> None:
        document = valid_document()
        document["loadout"]["shared"] = ["retired-tool"]
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        document["library"]["local-tool"]["archive_reason"] = "Not archived."
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        document["library"]["local-tool"]["former_names"] = ["legacy-tool"]
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        document["library"]["retired-tool"]["former_names"] = ["local-tool"]
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

    def test_rejects_unsorted_and_duplicate_name_or_path_sets(self) -> None:
        document = valid_document()
        document["loadout"]["shared"] = ["local-tool", "cloud-tool"]
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        document["sources"]["matt-pocock"]["skill_roots"] = ["skills", "skills"]
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

        document = valid_document()
        document["sources"]["matt-pocock"]["skill_roots"] = ["skills/nested", "skills"]
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)

    def test_rejects_boolean_and_nonfinite_numbers(self) -> None:
        document = valid_document()
        document["sources"]["matt-pocock"]["minimum_soak_seconds"] = True
        with self.assertRaises(LoadoutError):
            parse_desired_value(document)
        with self.assertRaises(LoadoutError):
            parse_desired_bytes(
                b'{"schema_version": NaN, "sources": {}, "library": {}, "loadout": {}}'
            )


if __name__ == "__main__":
    unittest.main()
