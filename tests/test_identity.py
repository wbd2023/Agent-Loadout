"""
Canonical configuration bytes and identities come from validated policy values.
"""

import json
import unittest
from dataclasses import replace
from datetime import timedelta
from typing import cast

from agent_loadout.core.config import (
    desired_id,
    encode_desired,
    encode_desired_pretty,
    encode_locations,
    locations_id,
    parse_desired,
    parse_locations,
)
from agent_loadout.core.model import DesiredPolicy, GitPolicy, MachineBindings


def desired_record(
    *,
    skill_roots: tuple[str, ...] = ("z", "skills"),
    former_names: tuple[str, ...] = ("z-old", "a-old"),
    tree_sha256: str = "b" * 64,
    soak_seconds: int = 0,
    repository: str = "HTTPS://EXAMPLE.ORG:443/skills.git/",
) -> dict[str, object]:
    return {
        "schema_version": 2,
        "sources": {
            "upstream": {
                "kind": "git",
                "repository": repository,
                "skill_roots": skill_roots,
                "minimum_soak_seconds": soak_seconds,
            },
            "local": {"kind": "directory"},
        },
        "library": {
            "reviewer": {
                "provider": "upstream",
                "revision": "a" * 40,
                "path": "skills/reviewer",
                "tree_sha256": tree_sha256,
                "state": "available",
                "former_names": former_names,
            },
            "notes": {
                "provider": "local",
                "path": "notes",
                "tree_sha256": "c" * 64,
                "state": "archived",
                "archive_reason": "retiré",
            },
        },
        "loadout": {"shared": ["reviewer"], "additions": {"coding": []}},
    }


def parse_desired_record(record: dict[str, object]) -> DesiredPolicy:
    result = parse_desired(json.dumps(record))
    assert isinstance(result, DesiredPolicy), result
    return result


class CanonicalIdentityTests(unittest.TestCase):
    def test_empty_canonical_documents_and_identity_invariants(self) -> None:
        empty = parse_desired_record(
            {
                "schema_version": 2,
                "sources": {},
                "library": {},
                "loadout": {"shared": [], "additions": {}},
            }
        )
        absent = parse_locations(None, empty)
        explicit = parse_locations(
            '{"schema_version":2,"directory_roots":{},"harness_bindings":{}}', empty
        )
        assert isinstance(absent, MachineBindings)
        assert isinstance(explicit, MachineBindings)

        self.assertEqual(
            encode_desired(empty),
            b'{"library":{},"loadout":{"additions":{},"shared":[]},'
            + b'"schema_version":2,"sources":{}}',
        )
        self.assertEqual(
            encode_locations(absent),
            b'{"directory_roots":{},"harness_bindings":{},"schema_version":2}',
        )
        self.assertEqual(encode_locations(absent), encode_locations(explicit))
        self.assertEqual(locations_id(absent), locations_id(explicit))
        self.assertNotEqual(desired_id(empty), locations_id(absent))

    def test_mixed_policy_reconstructs_portable_schema_without_optional_empty_fields(self) -> None:
        policy = parse_desired_record(desired_record())

        encoded = encode_desired(policy)
        record = cast(dict[str, object], json.loads(encoded))
        sources = cast(dict[str, dict[str, object]], record["sources"])
        library = cast(dict[str, dict[str, object]], record["library"])

        self.assertEqual(sources["upstream"]["repository"], "https://example.org/skills.git")
        self.assertEqual(sources["upstream"]["skill_roots"], ["z", "skills"])
        self.assertEqual(library["reviewer"]["former_names"], ["z-old", "a-old"])
        self.assertNotIn("revision", library["notes"])
        self.assertNotIn("former_names", library["notes"])
        self.assertNotIn("archive_reason", library["reviewer"])
        self.assertEqual(library["notes"]["archive_reason"], "retiré")
        self.assertNotIn(b"\n", encoded)
        self.assertEqual(parse_desired(encoded), policy)

    def test_git_notes_roundtrip_without_altering_other_selections(self) -> None:
        doc = desired_record()
        library = cast(dict[str, dict[str, object]], doc["library"])
        library["reviewer"].update(retain_reason="Awaiting review", renamed_to="author")
        policy = parse_desired_record(doc)

        self.assertNotEqual(desired_id(policy), desired_id(parse_desired_record(desired_record())))
        for encode in (encode_desired, encode_desired_pretty):
            encoded = encode(policy)
            self.assertEqual(parse_desired(encoded), policy)
            saved = json.loads(encoded)["library"]
            self.assertEqual(saved["reviewer"]["retain_reason"], "Awaiting review")
            self.assertEqual(saved["reviewer"]["renamed_to"], "author")
            self.assertNotIn("retain_reason", saved["notes"])
            self.assertNotIn("renamed_to", saved["notes"])

    def test_identity_ignores_key_order_whitespace_and_unicode_escape_spelling(self) -> None:
        record = desired_record()
        first = parse_desired(json.dumps(record, indent=2, ensure_ascii=True))
        second = parse_desired(
            json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        )
        assert isinstance(first, DesiredPolicy)
        assert isinstance(second, DesiredPolicy)

        self.assertEqual(encode_desired(first), encode_desired(second))
        self.assertEqual(desired_id(first), desired_id(second))

        policy_with_normalised_origin = parse_desired_record(
            desired_record(repository="https://example.org/skills.git")
        )
        self.assertEqual(desired_id(first), desired_id(policy_with_normalised_origin))

    def test_identities_bind_meaningful_policy_root_and_harness_binding_changes(self) -> None:
        policy = parse_desired_record(desired_record())
        locations = parse_locations(
            json.dumps(
                {
                    "schema_version": 2,
                    "directory_roots": {"local": "/srv/a"},
                    "harness_bindings": {
                        "shared": {
                            "path": "/home/example/.agents/skills",
                            "view": {"kind": "shared"},
                        },
                    },
                }
            ),
            policy,
        )
        relocated = parse_locations(
            json.dumps(
                {
                    "schema_version": 2,
                    "directory_roots": {"local": "/srv/b"},
                    "harness_bindings": {
                        "shared": {
                            "path": "/home/example/.agents/skills",
                            "view": {"kind": "shared"},
                        },
                    },
                }
            ),
            policy,
        )
        rebound = parse_locations(
            json.dumps(
                {
                    "schema_version": 2,
                    "directory_roots": {"local": "/srv/a"},
                    "harness_bindings": {
                        "claude": {
                            "path": "/home/example/.claude/skills",
                            "view": {"kind": "effective", "addition_set": "coding"},
                        },
                    },
                }
            ),
            policy,
        )
        assert isinstance(locations, MachineBindings)
        assert isinstance(relocated, MachineBindings)
        assert isinstance(rebound, MachineBindings)

        self.assertEqual(parse_locations(encode_locations(locations), policy), locations)
        self.assertEqual(parse_locations(encode_locations(rebound), policy), rebound)
        self.assertNotEqual(locations_id(locations), locations_id(relocated))
        self.assertNotEqual(locations_id(locations), locations_id(rebound))
        self.assertNotEqual(desired_id(policy), locations_id(locations))
        self.assertNotEqual(
            desired_id(policy),
            desired_id(parse_desired_record(desired_record(tree_sha256="d" * 64))),
        )

    def test_location_binding_key_order_does_not_change_identity(self) -> None:
        policy = parse_desired_record(
            {
                "schema_version": 2,
                "sources": {"a": {"kind": "directory"}, "b": {"kind": "directory"}},
                "library": {},
                "loadout": {"shared": [], "additions": {"coding": []}},
            }
        )
        first = parse_locations(
            json.dumps(
                {
                    "schema_version": 2,
                    "directory_roots": {"a": "/srv/a", "b": "/srv/b"},
                    "harness_bindings": {
                        "one": {"path": "/home/example/a", "view": {"kind": "shared"}},
                        "two": {
                            "path": "/home/example/b",
                            "view": {"kind": "additions", "addition_set": "coding"},
                        },
                    },
                }
            ),
            policy,
        )
        second = parse_locations(
            json.dumps(
                {
                    "harness_bindings": {
                        "two": {
                            "view": {"addition_set": "coding", "kind": "additions"},
                            "path": "/home/example/b",
                        },
                        "one": {"view": {"kind": "shared"}, "path": "/home/example/a"},
                    },
                    "directory_roots": {"b": "/srv/b", "a": "/srv/a"},
                    "schema_version": 2,
                }
            ),
            policy,
        )
        assert isinstance(first, MachineBindings)
        assert isinstance(second, MachineBindings)

        self.assertEqual(encode_locations(first), encode_locations(second))
        self.assertEqual(locations_id(first), locations_id(second))

    def test_unique_non_loadout_array_order_is_preserved(self) -> None:
        policy = parse_desired_record(desired_record())
        reordered_roots = parse_desired_record(desired_record(skill_roots=("skills", "z")))
        reordered_former = parse_desired_record(desired_record(former_names=("a-old", "z-old")))

        self.assertNotEqual(desired_id(policy), desired_id(reordered_roots))
        self.assertNotEqual(desired_id(policy), desired_id(reordered_former))
        self.assertEqual(parse_desired(encode_desired(policy)), policy)

    def test_soak_seconds_are_exact_and_fractional_dataclass_values_are_refused(self) -> None:
        seconds = 86400 * 999_999_999
        policy = parse_desired_record(desired_record(soak_seconds=seconds))
        record = cast(dict[str, object], json.loads(encode_desired(policy)))
        sources = cast(dict[str, dict[str, object]], record["sources"])

        self.assertEqual(sources["upstream"]["minimum_soak_seconds"], seconds)
        self.assertEqual(parse_desired(encode_desired(policy)), policy)

        git_provider = policy.providers["upstream"]
        assert isinstance(git_provider, GitPolicy)
        invalid_policy = replace(
            policy,
            providers={
                **policy.providers,
                "upstream": replace(git_provider, minimum_soak=timedelta(microseconds=1)),
            },
        )

        with self.assertRaises(ValueError):
            _ = encode_desired(invalid_policy)

    def test_pretty_desired_encoding_uses_logical_human_key_order(self) -> None:
        policy = parse_desired_record(desired_record())
        pretty = encode_desired_pretty(policy)
        self.assertTrue(pretty.endswith(b"\n"))
        self.assertGreater(pretty.count(b"\n"), 10)

        decoded = json.loads(pretty.decode("utf-8"))
        self.assertEqual(list(decoded), ["schema_version", "sources", "loadout", "library"])
        self.assertEqual(list(decoded["sources"]), ["local", "upstream"])
        self.assertEqual(
            list(decoded["sources"]["upstream"]),
            ["kind", "repository", "skill_roots", "minimum_soak_seconds"],
        )
        self.assertEqual(list(decoded["library"]), ["notes", "reviewer"])
        self.assertEqual(
            list(decoded["library"]["reviewer"]),
            ["provider", "path", "revision", "state", "former_names", "tree_sha256"],
        )
        self.assertEqual(
            list(decoded["library"]["notes"]),
            ["provider", "path", "state", "archive_reason", "tree_sha256"],
        )

        reparsed = parse_desired(pretty)
        self.assertEqual(reparsed, policy)
        assert isinstance(reparsed, DesiredPolicy)
        self.assertEqual(desired_id(reparsed), desired_id(policy))
