"""Canonical configuration bytes and identities come from validated policy values."""

import json
import unittest
from dataclasses import replace
from datetime import timedelta
from typing import cast

from agent_loadout.config import (
    desired_id,
    encode_desired,
    encode_locations,
    locations_id,
    parse_desired,
    parse_locations,
)
from agent_loadout.model import DesiredPolicy, DirectoryLocations, GitPolicy


def desired_record(
    *,
    skill_roots: tuple[str, ...] = ("z", "skills"),
    former_names: tuple[str, ...] = ("z-old", "a-old"),
    tree_sha256: str = "b" * 64,
    soak_seconds: int = 0,
    repository: str = "HTTPS://EXAMPLE.ORG:443/skills.git/",
) -> dict[str, object]:
    return {
        "schema_version": 1,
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
        "loadout": {"shared": ["reviewer"], "additions": {"omp": [], "claude": []}},
    }


def parse_desired_record(record: dict[str, object]) -> DesiredPolicy:
    result = parse_desired(json.dumps(record))
    assert isinstance(result, DesiredPolicy), result
    return result


class CanonicalIdentityTests(unittest.TestCase):
    def test_empty_canonical_documents_and_identity_vectors(self) -> None:
        empty = parse_desired_record(
            {
                "schema_version": 1,
                "sources": {},
                "library": {},
                "loadout": {"shared": [], "additions": {"omp": [], "claude": []}},
            }
        )
        absent = parse_locations(None, empty)
        explicit = parse_locations('{"schema_version":1,"directory_roots":{}}', empty)
        assert isinstance(absent, DirectoryLocations)
        assert isinstance(explicit, DirectoryLocations)

        self.assertEqual(
            encode_desired(empty),
            b'{"library":{},"loadout":{"additions":{"claude":[],"omp":[]},'
            + b'"shared":[]},"schema_version":1,"sources":{}}',
        )
        self.assertEqual(encode_locations(absent), b'{"directory_roots":{},"schema_version":1}')
        self.assertEqual(encode_locations(absent), encode_locations(explicit))
        self.assertEqual(locations_id(absent), locations_id(explicit))
        self.assertEqual(
            desired_id(empty), "4a7f7416d63c447d25d35207300e260522099fb82e5014b5b5e2f41e9a50c853"
        )
        self.assertEqual(
            locations_id(absent), "4ee5e9bc390af77ddca965cf92be81bf0c44479e933afa3019d39533168551dc"
        )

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
        self.assertEqual(
            desired_id(policy), "6c9a4903c64a8bae8fc6dcfbf75d5e1feacc9571236371e0ed5c6992e0289776"
        )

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

    def test_identities_bind_meaningful_policy_and_machine_root_changes(self) -> None:
        policy = parse_desired_record(desired_record())
        locations = parse_locations(
            '{"schema_version":1,"directory_roots":{"local":"/srv/a"}}', policy
        )
        relocated = parse_locations(
            '{"directory_roots":{"local":"/srv/b"},"schema_version":1}', policy
        )
        assert isinstance(locations, DirectoryLocations)
        assert isinstance(relocated, DirectoryLocations)

        self.assertEqual(
            encode_locations(locations),
            b'{"directory_roots":{"local":"/srv/a"},"schema_version":1}',
        )
        self.assertEqual(parse_locations(encode_locations(locations), policy), locations)
        self.assertNotEqual(locations_id(locations), locations_id(relocated))
        self.assertNotEqual(desired_id(policy), locations_id(locations))
        self.assertNotEqual(
            desired_id(policy),
            desired_id(parse_desired_record(desired_record(tree_sha256="d" * 64))),
        )

    def test_location_binding_key_order_does_not_change_identity(self) -> None:
        policy = parse_desired_record(
            {
                "schema_version": 1,
                "sources": {"a": {"kind": "directory"}, "b": {"kind": "directory"}},
                "library": {},
                "loadout": {"shared": [], "additions": {"omp": [], "claude": []}},
            }
        )
        first = parse_locations(
            '{"schema_version":1,"directory_roots":{"a":"/srv/a","b":"/srv/b"}}', policy
        )
        second = parse_locations(
            '{"directory_roots":{"b":"/srv/b","a":"/srv/a"},"schema_version":1}', policy
        )
        assert isinstance(first, DirectoryLocations)
        assert isinstance(second, DirectoryLocations)

        self.assertEqual(encode_locations(first), encode_locations(second))
        self.assertEqual(locations_id(first), locations_id(second))

    def test_unique_non_loadout_array_order_is_preserved_in_version_one(self) -> None:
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
