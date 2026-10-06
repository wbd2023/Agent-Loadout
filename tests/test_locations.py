"""Machine-local locations bind exactly the desired Directory Providers."""

import json
import operator
import unittest
from typing import cast

from agent_loadout.config import parse_desired, parse_locations
from agent_loadout.errors import ErrorCode, LoadoutError
from agent_loadout.model import DesiredPolicy, DirectoryLocations


def desired_policy_with_sources(sources: dict[str, object]) -> DesiredPolicy:
    record: dict[str, object] = {
        "schema_version": 1,
        "sources": sources,
        "library": {},
        "loadout": {"shared": [], "additions": {"omp": [], "claude": []}},
    }
    policy = parse_desired(json.dumps(record))
    assert isinstance(policy, DesiredPolicy)
    return policy


class LocationsRecordTests(unittest.TestCase):
    def test_exact_bindings_are_immutable_without_inspecting_disk(self) -> None:
        policy = desired_policy_with_sources(
            {
                "local": {"kind": "directory"},
                "unused": {"kind": "directory"},
                "upstream": {
                    "kind": "git",
                    "repository": "https://example.org/skills.git",
                    "skill_roots": ["skills"],
                    "minimum_soak_seconds": 0,
                },
            }
        )
        record = {
            "schema_version": 1,
            "directory_roots": {"local": "/uncreated/skills", "unused": "/"},
        }

        locations = parse_locations(json.dumps(record), policy)

        assert isinstance(locations, DirectoryLocations)
        self.assertEqual(dict(locations.directory_roots), record["directory_roots"])

        with self.assertRaises(TypeError):
            operator.setitem(cast(dict[str, str], locations.directory_roots), "local", "/changed")
        self.assertEqual(locations.directory_roots["local"], "/uncreated/skills")

    def test_absence_requires_no_directory_providers(self) -> None:
        empty = desired_policy_with_sources({})
        omitted = parse_locations(None, empty)
        explicit = parse_locations('{"schema_version":1,"directory_roots":{}}', empty)

        assert isinstance(omitted, DirectoryLocations)
        self.assertEqual(omitted, explicit)

        git_only = desired_policy_with_sources(
            {
                "upstream": {
                    "kind": "git",
                    "repository": "https://example.org/skills.git",
                    "skill_roots": ["skills"],
                    "minimum_soak_seconds": 0,
                }
            }
        )
        self.assertIsInstance(parse_locations(None, git_only), DirectoryLocations)
        directory_policy = desired_policy_with_sources({"unused": {"kind": "directory"}})

        for data in (None, '{"schema_version":1,"directory_roots":{}}'):
            with self.subTest(data=data):
                result = parse_locations(data, directory_policy)
                assert isinstance(result, LoadoutError)
                self.assertEqual(
                    (result.code, result.path),
                    (ErrorCode.INVALID_POLICY, "directory_roots.unused"),
                )

    def test_nonempty_locations_still_require_every_directory_provider(self) -> None:
        policy = desired_policy_with_sources(
            {"local": {"kind": "directory"}, "unused": {"kind": "directory"}}
        )
        data = '{"schema_version":1,"directory_roots":{"local":"/srv/skills"}}'

        result = parse_locations(data, policy)

        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path),
            (ErrorCode.INVALID_POLICY, "directory_roots.unused"),
        )

    def test_extra_git_and_unknown_provider_roots_are_refused(self) -> None:
        policy = desired_policy_with_sources(
            {
                "local": {"kind": "directory"},
                "upstream": {
                    "kind": "git",
                    "repository": "https://example.org/skills.git",
                    "skill_roots": ["skills"],
                    "minimum_soak_seconds": 0,
                },
            }
        )
        for provider in ("upstream", "unknown"):
            with self.subTest(provider=provider):
                record = {
                    "schema_version": 1,
                    "directory_roots": {"local": "/srv/skills", provider: "/srv/other"},
                }

                result = parse_locations(json.dumps(record), policy)

                assert isinstance(result, LoadoutError)
                self.assertEqual(
                    (result.code, result.path),
                    (ErrorCode.INVALID_POLICY, f"directory_roots.{provider}"),
                )

    def test_document_fields_and_strict_json_are_checked(self) -> None:
        policy = desired_policy_with_sources({"local": {"kind": "directory"}})
        for data, code, path in (
            (b"\xff", ErrorCode.INVALID_RECORD, "$"),
            (
                '{"schema_version":1,"directory_roots":{"local":"/a","local":"/b"}}',
                ErrorCode.INVALID_RECORD,
                "directory_roots.local",
            ),
            ('{"schema_version":1}', ErrorCode.INVALID_RECORD, "locations.directory_roots"),
            (
                '{"schema_version":1,"directory_roots":{},"comment":1}',
                ErrorCode.INVALID_RECORD,
                "locations.comment",
            ),
            (
                '{"schema_version":true,"directory_roots":{}}',
                ErrorCode.INVALID_RECORD,
                "schema_version",
            ),
            (
                '{"schema_version":2,"directory_roots":{}}',
                ErrorCode.UNSUPPORTED_RECORD,
                "schema_version",
            ),
            (
                '{"schema_version":1,"directory_roots":[]}',
                ErrorCode.INVALID_RECORD,
                "directory_roots",
            ),
            (
                '{"schema_version":1,"directory_roots":null}',
                ErrorCode.INVALID_RECORD,
                "directory_roots",
            ),
        ):
            with self.subTest(data=data):
                result = parse_locations(data, policy)
                assert isinstance(result, LoadoutError)
                self.assertEqual((result.code, result.path), (code, path))

    def test_roots_must_be_lexically_normalised_absolute_paths(self) -> None:
        policy = desired_policy_with_sources({"local": {"kind": "directory"}})
        for root in (
            "",
            "relative",
            "~/skills",
            "/a/../b",
            "/a/./b",
            "//host/a",
            "/a//b",
            "/a/",
            "/a\x00b",
            3,
            None,
        ):
            with self.subTest(root=root):
                data = json.dumps({"schema_version": 1, "directory_roots": {"local": root}})
                result = parse_locations(data, policy)

                assert isinstance(result, LoadoutError)
                self.assertEqual(
                    (result.code, result.path),
                    (ErrorCode.INVALID_RECORD, "directory_roots.local"),
                )

    def test_directory_provider_names_use_the_portable_name_rule(self) -> None:
        policy = desired_policy_with_sources({})
        data = '{"schema_version":1,"directory_roots":{"bad--name":"/srv/skills"}}'
        result = parse_locations(data, policy)
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path),
            (ErrorCode.INVALID_RECORD, "directory_roots.bad--name"),
        )

    def test_invalid_binding_names_have_safe_diagnostic_fields(self) -> None:
        policy = desired_policy_with_sources({})
        data = json.dumps({"schema_version": 1, "directory_roots": {"bad\nname": "/srv/skills"}})
        result = parse_locations(data, policy)
        assert isinstance(result, LoadoutError), result
        self.assertEqual(
            (result.code, result.path),
            (ErrorCode.INVALID_RECORD, "directory_roots.'bad\\nname'"),
        )
