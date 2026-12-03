"""Machine-local locations bind Directory Providers and Harness symlink bindings."""

import json
import operator
import unittest
from typing import cast

from agent_loadout.core.config import parse_desired, parse_locations
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.model import (
    Additions,
    DesiredPolicy,
    Effective,
    HarnessBinding,
    MachineBindings,
    Shared,
)


def desired_policy_with_sources(
    sources: dict[str, object],
    *,
    additions: dict[str, list[str]] | None = None,
) -> DesiredPolicy:
    record: dict[str, object] = {
        "schema_version": 2,
        "sources": sources,
        "library": {},
        "loadout": {"shared": [], "additions": {} if additions is None else additions},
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
            },
            additions={"claude": [], "omp": []},
        )
        record = {
            "schema_version": 2,
            "directory_roots": {"local": "/uncreated/skills", "unused": "/"},
            "harness_bindings": {
                "shared": {"path": "/home/example/.agents/skills", "view": {"kind": "shared"}},
                "claude": {
                    "path": "/home/example/.claude/skills",
                    "view": {"kind": "effective", "addition_set": "claude"},
                },
                "omp-extra": {
                    "path": "/home/example/.agents/omp-extra",
                    "view": {"kind": "additions", "addition_set": "omp"},
                },
            },
        }

        locations = parse_locations(json.dumps(record), policy)

        assert isinstance(locations, MachineBindings)
        self.assertEqual(dict(locations.directory_roots), record["directory_roots"])
        self.assertEqual(
            dict(locations.harness_bindings),
            {
                "shared": HarnessBinding("/home/example/.agents/skills", Shared()),
                "claude": HarnessBinding("/home/example/.claude/skills", Effective("claude")),
                "omp-extra": HarnessBinding("/home/example/.agents/omp-extra", Additions("omp")),
            },
        )

        with self.assertRaises(TypeError):
            operator.setitem(cast(dict[str, str], locations.directory_roots), "local", "/changed")
        with self.assertRaises(TypeError):
            operator.setitem(
                cast(dict[str, HarnessBinding], locations.harness_bindings),
                "shared",
                HarnessBinding("/changed", Shared()),
            )
        self.assertEqual(locations.directory_roots["local"], "/uncreated/skills")

    def test_absence_requires_no_directory_providers(self) -> None:
        empty = desired_policy_with_sources({})
        omitted = parse_locations(None, empty)
        explicit = parse_locations(
            '{"schema_version":2,"directory_roots":{},"harness_bindings":{}}', empty
        )

        assert isinstance(omitted, MachineBindings)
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
        self.assertIsInstance(parse_locations(None, git_only), MachineBindings)
        directory_policy = desired_policy_with_sources({"unused": {"kind": "directory"}})

        for data in (None, '{"schema_version":2,"directory_roots":{},"harness_bindings":{}}'):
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
        data = (
            '{"schema_version":2,"directory_roots":{"local":"/srv/skills"},'
            '"harness_bindings":{}}'
        )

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
                    "schema_version": 2,
                    "directory_roots": {"local": "/srv/skills", provider: "/srv/other"},
                    "harness_bindings": {},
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
                '{"schema_version":2,"directory_roots":{"local":"/a","local":"/b"},'
                + '"harness_bindings":{}}',
                ErrorCode.INVALID_RECORD,
                "directory_roots.local",
            ),
            ('{"schema_version":2}', ErrorCode.INVALID_RECORD, "locations.directory_roots"),
            (
                '{"schema_version":2,"directory_roots":{}}',
                ErrorCode.INVALID_RECORD,
                "locations.harness_bindings",
            ),
            (
                '{"schema_version":2,"directory_roots":{},"harness_bindings":{},"comment":1}',
                ErrorCode.INVALID_RECORD,
                "locations.comment",
            ),
            (
                '{"schema_version":true,"directory_roots":{},"harness_bindings":{}}',
                ErrorCode.INVALID_RECORD,
                "schema_version",
            ),
            (
                '{"schema_version":1,"directory_roots":{},"harness_bindings":{}}',
                ErrorCode.UNSUPPORTED_RECORD,
                "schema_version",
            ),
            (
                '{"schema_version":2,"directory_roots":[],"harness_bindings":{}}',
                ErrorCode.INVALID_RECORD,
                "directory_roots",
            ),
            (
                '{"schema_version":2,"directory_roots":{},"harness_bindings":[]}',
                ErrorCode.INVALID_RECORD,
                "harness_bindings",
            ),
        ):
            with self.subTest(data=data):
                result = parse_locations(data, policy)
                assert isinstance(result, LoadoutError)
                self.assertEqual((result.code, result.path), (code, path))

    def test_harness_binding_views_and_paths_are_validated(self) -> None:
        policy = desired_policy_with_sources({}, additions={"coding": []})
        for binding, code, path in (
            (
                {"path": "relative/skills", "view": {"kind": "shared"}},
                ErrorCode.INVALID_RECORD,
                "harness_bindings.main.path",
            ),
            (
                {
                    "path": "/home/example/skills",
                    "view": {"kind": "shared", "addition_set": "coding"},
                },
                ErrorCode.INVALID_RECORD,
                "harness_bindings.main.view.addition_set",
            ),
            (
                {"path": "/home/example/skills", "view": {"kind": "effective"}},
                ErrorCode.INVALID_RECORD,
                "harness_bindings.main.view.addition_set",
            ),
            (
                {"path": "/home/example/skills", "view": {"kind": "custom"}},
                ErrorCode.UNSUPPORTED_RECORD,
                "harness_bindings.main.view.kind",
            ),
            (
                {
                    "path": "/home/example/skills",
                    "view": {"kind": "additions", "addition_set": "missing"},
                },
                ErrorCode.INVALID_POLICY,
                "harness_bindings.main.view.addition_set",
            ),
            (
                {"kind": "view_link", "path": "/home/example/skills", "view": {"kind": "shared"}},
                ErrorCode.INVALID_RECORD,
                "harness_bindings.main.kind",
            ),
        ):
            with self.subTest(binding=binding):
                data = json.dumps(
                    {
                        "schema_version": 2,
                        "directory_roots": {},
                        "harness_bindings": {"main": binding},
                    }
                )
                result = parse_locations(data, policy)
                assert isinstance(result, LoadoutError), result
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
                data = json.dumps(
                    {
                        "schema_version": 2,
                        "directory_roots": {"local": root},
                        "harness_bindings": {},
                    }
                )
                result = parse_locations(data, policy)

                assert isinstance(result, LoadoutError)
                self.assertEqual(
                    (result.code, result.path),
                    (ErrorCode.INVALID_RECORD, "directory_roots.local"),
                )

    def test_directory_provider_names_use_the_portable_name_rule(self) -> None:
        policy = desired_policy_with_sources({})
        data = (
            '{"schema_version":2,"directory_roots":{"bad--name":"/srv/skills"},'
            '"harness_bindings":{}}'
        )
        result = parse_locations(data, policy)
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path),
            (ErrorCode.INVALID_RECORD, "directory_roots.bad--name"),
        )

    def test_invalid_binding_names_have_safe_diagnostic_fields(self) -> None:
        policy = desired_policy_with_sources({})
        data = json.dumps(
            {
                "schema_version": 2,
                "directory_roots": {"bad\nname": "/srv/skills"},
                "harness_bindings": {},
            }
        )
        result = parse_locations(data, policy)
        assert isinstance(result, LoadoutError), result
        self.assertEqual(
            (result.code, result.path),
            (ErrorCode.INVALID_RECORD, "directory_roots.'bad\\nname'"),
        )
