"""
Desired documents become one grouped immutable policy or a refusal value.
"""

import json
import unittest
from datetime import timedelta

from agent_loadout.core.config import parse_desired
from agent_loadout.core.errors import ErrorCode, LoadoutError
from agent_loadout.core.model import Archived, DesiredPolicy, GitPolicy


def empty_desired_record() -> dict[str, object]:
    return {
        "schema_version": 2,
        "sources": {},
        "library": {},
        "loadout": {"shared": [], "additions": {}},
    }


class DesiredRecordTests(unittest.TestCase):
    def test_valid_record_groups_skills_by_provider(self) -> None:
        record: dict[str, object] = {
            "schema_version": 2,
            "sources": {
                "alice": {
                    "kind": "git",
                    "repository": "https://example.org/skills.git",
                    "skill_roots": ["skills"],
                    "minimum_soak_seconds": 3600,
                },
                "local": {"kind": "directory"},
            },
            "library": {
                "reviewer": {
                    "provider": "alice",
                    "revision": "a" * 40,
                    "path": "skills/reviewer",
                    "tree_sha256": "b" * 64,
                    "state": "available",
                    "former_names": ["old-reviewer"],
                },
                "notes": {
                    "provider": "local",
                    "path": "notes",
                    "tree_sha256": "c" * 64,
                    "state": "archived",
                    "archive_reason": "retired",
                },
            },
            "loadout": {
                "shared": ["reviewer"],
                "additions": {"omp": [], "claude": []},
            },
        }

        policy = parse_desired(json.dumps(record))

        assert isinstance(policy, DesiredPolicy)
        self.assertEqual(set(policy.providers), {"alice", "local"})

        alice = policy.providers["alice"]
        assert isinstance(alice, GitPolicy)
        self.assertEqual(alice.minimum_soak, timedelta(hours=1))
        self.assertEqual(alice.skill_roots, ("skills",))
        self.assertEqual(alice.entries["reviewer"].former_names, ("old-reviewer",))
        self.assertIsInstance(policy.providers["local"].entries["notes"].state, Archived)
        self.assertEqual(policy.loadout.shared, ("reviewer",))

    def test_duplicate_and_nonfinite_json_are_record_errors(self) -> None:
        for data, path in (
            ('{"schema_version":2,"schema_version":2}', "schema_version"),
            ('{"sources":{"local":{"kind":"directory","kind":"directory"}}}', "sources.local.kind"),
            (
                '{"schema_version":2,"sources":{},"library":{},'
                + '"loadout":{"shared":[],"additions":{"coding":[NaN]}}}',
                "loadout.additions.coding.0",
            ),
            (
                '{"schema_version":2,"sources":{},"library":{},'
                + '"loadout":{"shared":[],"additions":{}},'
                + '"unknown":1e999}',
                "unknown",
            ),
        ):
            with self.subTest(path=path):
                result = parse_desired(data)

                assert isinstance(result, LoadoutError)
                self.assertEqual(result.code, ErrorCode.INVALID_RECORD)
                self.assertEqual(result.path, path)

    def test_bad_encoding_and_unpaired_surrogate_are_record_errors(self) -> None:
        for data in (b"\xff", '"\\ud800"'):
            with self.subTest(data=data):
                result = parse_desired(data)

                assert isinstance(result, LoadoutError)
                self.assertEqual(result.code, ErrorCode.INVALID_RECORD)

    def test_unsafe_key_diagnostics_are_escaped_without_changing_refusal_categories(self) -> None:
        unknown = empty_desired_record()
        unknown["bad\nkey"] = 0
        provider = empty_desired_record()
        provider["sources"] = {"bad\nprovider": {"kind": "directory"}}
        library = empty_desired_record()
        library["sources"] = {"local": {"kind": "directory"}}
        library["library"] = {"bad\nskill": {}}
        cases = (
            (r'{"\ud800":0}', "'\\ud800'"),
            (r'{"bad\u001bkey":0,"bad\u001bkey":1}', "'bad\\x1bkey'"),
            (json.dumps(unknown), "desired.'bad\\nkey'"),
            (json.dumps(provider), "sources.'bad\\nprovider'"),
            (json.dumps(library), "library.'bad\\nskill'"),
        )
        for data, path in cases:
            with self.subTest(path=path):
                result = parse_desired(data)
                assert isinstance(result, LoadoutError), result
                self.assertEqual((result.code, result.path), (ErrorCode.INVALID_RECORD, path))
                self.assertEqual(result.path.encode("utf-8").decode("utf-8"), path)
                self.assertFalse(any(char in result.path for char in "\r\n\x1b"))

    def test_unsupported_version_and_unknown_fields_are_refused(self) -> None:
        for version in (1, 3):
            with self.subTest(version=version):
                record = empty_desired_record()
                record["schema_version"] = version

                result = parse_desired(json.dumps(record))

                assert isinstance(result, LoadoutError)
                self.assertEqual(
                    (result.code, result.path), (ErrorCode.UNSUPPORTED_RECORD, "schema_version")
                )

        record = empty_desired_record()
        record["sources"] = {"local": {"kind": "directory", "priority": 1}}

        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_RECORD, "sources.local.priority")
        )

    def test_malformed_source_kind_differs_from_unsupported_kind(self) -> None:
        for source in ({}, {"kind": None}, {"kind": 5}):
            with self.subTest(source=source):
                record = empty_desired_record()
                record["sources"] = {"local": source}
                result = parse_desired(json.dumps(record))
                assert isinstance(result, LoadoutError)
                self.assertEqual(
                    (result.code, result.path), (ErrorCode.INVALID_RECORD, "sources.local.kind")
                )

        record = empty_desired_record()
        record["sources"] = {"local": {"kind": "bundle"}}
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.UNSUPPORTED_RECORD, "sources.local.kind")
        )

    def test_git_origins_are_normalised_and_entries_outside_skill_roots_are_refused(self) -> None:
        record = empty_desired_record()
        record["sources"] = {
            "alice": {
                "kind": "git",
                "repository": "HTTPS://EXAMPLE.ORG:443/skills.git/",
                "skill_roots": ["skills"],
                "minimum_soak_seconds": 0,
            }
        }

        policy = parse_desired(json.dumps(record))

        assert isinstance(policy, DesiredPolicy)
        alice = policy.providers["alice"]
        assert isinstance(alice, GitPolicy)
        self.assertEqual(alice.repository, "https://example.org/skills.git")

        record["library"] = {
            "reviewer": {
                "provider": "alice",
                "revision": "a" * 40,
                "path": "docs/reviewer",
                "tree_sha256": "b" * 64,
                "state": "available",
            }
        }

        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_POLICY, "library.reviewer.path")
        )

    def test_non_ipv6_literal_and_scoped_ipv6_cannot_become_origins(self) -> None:
        for repository in (
            "https://[v1.example]/skills.git",
            "https://[fe80::1%eth0]/skills.git",
        ):
            with self.subTest(repository=repository):
                record = empty_desired_record()
                record["sources"] = {
                    "alice": {
                        "kind": "git",
                        "repository": repository,
                        "skill_roots": ["skills"],
                        "minimum_soak_seconds": 0,
                    }
                }

                result = parse_desired(json.dumps(record))

                assert isinstance(result, LoadoutError), result
                self.assertEqual(
                    (result.code, result.path),
                    (ErrorCode.INVALID_RECORD, "sources.alice.repository"),
                )

    def test_invalid_git_origins_boolean_soak_and_overlapping_roots_are_refused(self) -> None:
        record = empty_desired_record()
        git_source_record = {
            "kind": "git",
            "repository": "https://alice:secret@example.org/skills.git",
            "skill_roots": ["skills"],
            "minimum_soak_seconds": 0,
        }
        record["sources"] = {"alice": git_source_record}
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_RECORD, "sources.alice.repository")
        )

        record["sources"] = {
            "alice": {**git_source_record, "repository": "https://bad..host/skills.git"}
        }
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_RECORD, "sources.alice.repository")
        )

        record["sources"] = {
            "alice": {**git_source_record, "repository": "https://example.org/skills\n.git"}
        }
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(result.path, "sources.alice.repository")

        record["sources"] = {
            "alice": {
                **git_source_record,
                "repository": "https://example.org/skills.git",
                "minimum_soak_seconds": True,
            }
        }
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(result.path, "sources.alice.minimum_soak_seconds")

        record["sources"] = {
            "alice": {
                **git_source_record,
                "repository": "https://example.org/skills.git",
                "skill_roots": ["skills", "skills/nested"],
            }
        }
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_POLICY, "sources.alice.skill_roots")
        )

    def test_git_update_notes_are_optional_validated_and_git_only(self) -> None:
        record = empty_desired_record()
        record["sources"] = {
            "remote": {
                "kind": "git",
                "repository": "https://example.org/skills.git",
                "skill_roots": ["."],
                "minimum_soak_seconds": 0,
            },
            "local": {"kind": "directory"},
        }
        entry: dict[str, object] = {
            "provider": "remote",
            "path": "a",
            "revision": "b" * 40,
            "tree_sha256": "c" * 64,
            "state": "available",
        }
        for field, good, invalid in (
            ("retain_reason", "Incompatible changes", (None, False, "", "  ")),
            ("renamed_to", "new-name", (None, 1, "a", "not clean")),
        ):
            record["library"] = {"a": {**entry, field: good}}
            self.assertIsInstance(parse_desired(json.dumps(record)), DesiredPolicy)

            for value in invalid:
                with self.subTest(field=field, value=value):
                    record["library"] = {"a": {**entry, field: value}}
                    refused = parse_desired(json.dumps(record))
                    assert isinstance(refused, LoadoutError), refused
                    self.assertEqual(refused.path, f"library.a.{field}")

            local = {**entry, "provider": "local", field: good}
            del local["revision"]
            record["library"] = {"a": local}
            refused = parse_desired(json.dumps(record))
            assert isinstance(refused, LoadoutError), refused
            self.assertEqual(refused.path, f"library.a.{field}")

    def test_directory_library_entries_refuse_git_revisions(self) -> None:
        record = empty_desired_record()
        record["sources"] = {"local": {"kind": "directory"}}
        record["library"] = {
            "notes": {
                "provider": "local",
                "revision": "a" * 40,
                "path": "notes",
                "tree_sha256": "b" * 64,
                "state": "available",
            }
        }

        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_RECORD, "library.notes.revision")
        )

    def test_unknown_providers_invalid_names_and_uppercase_hashes_are_refused(self) -> None:
        record = empty_desired_record()
        entry = {
            "provider": "local",
            "path": "notes",
            "tree_sha256": "a" * 64,
            "state": "available",
        }
        record["library"] = {"notes": entry}

        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_POLICY, "library.notes.provider")
        )

        record["sources"] = {"local": {"kind": "directory"}}
        record["library"] = {"bad--name": entry}
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_RECORD, "library.bad--name")
        )

        record["library"] = {"notes": {**entry, "tree_sha256": "A" * 64}}
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_RECORD, "library.notes.tree_sha256")
        )

    def test_global_former_checks_follow_complete_authored_entry_validation(self) -> None:
        first = {
            "provider": "local",
            "path": "first",
            "tree_sha256": "a" * 64,
            "state": "available",
        }
        for library, path in (
            (
                {
                    "first": {**first, "former_names": ["later"]},
                    "later": {**first, "path": "later", "tree_sha256": "bad"},
                },
                "library.later.tree_sha256",
            ),
            (
                {
                    "first": {**first, "former_names": ["old-name"]},
                    "later": {
                        **first,
                        "path": "later",
                        "former_names": ["old-name"],
                        "revision": "b" * 40,
                    },
                },
                "library.later.revision",
            ),
        ):
            with self.subTest(path=path):
                record = empty_desired_record()
                record["sources"] = {"local": {"kind": "directory"}}
                record["library"] = library
                record["loadout"] = {"shared": ["z", "a"], "additions": {"omp": [], "claude": []}}
                result = parse_desired(json.dumps(record))
                assert isinstance(result, LoadoutError), result
                self.assertEqual((result.code, result.path), (ErrorCode.INVALID_RECORD, path))

    def test_colliding_former_names_and_archived_exposure_are_refused(self) -> None:
        record = empty_desired_record()
        record["sources"] = {"local": {"kind": "directory"}}
        record["library"] = {
            "notes": {
                "provider": "local",
                "path": "notes",
                "tree_sha256": "a" * 64,
                "state": "available",
                "former_names": ["reviewer"],
            },
            "reviewer": {
                "provider": "local",
                "path": "reviewer",
                "tree_sha256": "b" * 64,
                "state": "available",
            },
        }

        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual(
            (result.code, result.path), (ErrorCode.INVALID_POLICY, "library.notes.former_names")
        )

        record["library"] = {
            "notes": {
                "provider": "local",
                "path": "notes",
                "tree_sha256": "a" * 64,
                "state": "archived",
                "archive_reason": "retired",
            }
        }
        record["loadout"] = {"shared": ["notes"], "additions": {"omp": [], "claude": []}}

        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual((result.code, result.path), (ErrorCode.INVALID_POLICY, "loadout"))

    def test_former_names_are_unique_but_need_not_be_sorted(self) -> None:
        record = empty_desired_record()
        record["sources"] = {"local": {"kind": "directory"}}
        entry = {
            "provider": "local",
            "path": "notes",
            "tree_sha256": "a" * 64,
            "state": "available",
        }
        record["library"] = {"notes": {**entry, "former_names": ["z-old", "a-old"]}}

        policy = parse_desired(json.dumps(record))

        assert isinstance(policy, DesiredPolicy)
        self.assertEqual(
            policy.providers["local"].entries["notes"].former_names, ("z-old", "a-old")
        )

        record["library"] = {"notes": {**entry, "former_names": ["old", "old"]}}
        result = parse_desired(json.dumps(record))
        assert isinstance(result, LoadoutError)
        self.assertEqual(result.path, "library.notes.former_names")

    def test_unsorted_loadout_and_shared_addition_overlap_are_refused(self) -> None:
        record = empty_desired_record()
        record["sources"] = {"local": {"kind": "directory"}}
        record["library"] = {
            name: {"provider": "local", "path": name, "tree_sha256": "a" * 64, "state": "available"}
            for name in ("a", "b")
        }
        record["loadout"] = {"shared": ["b", "a"], "additions": {"omp": [], "claude": []}}
        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual(result.path, "loadout.shared")

        record["loadout"] = {"shared": ["a"], "additions": {"omp": ["a"], "claude": []}}
        result = parse_desired(json.dumps(record))

        assert isinstance(result, LoadoutError)
        self.assertEqual(result.path, "loadout.additions.omp")

        record["loadout"] = {"shared": ["a"], "additions": {"coding": ["b"], "research": ["b"]}}
        policy = parse_desired(json.dumps(record))

        assert isinstance(policy, DesiredPolicy)
        self.assertEqual(dict(policy.loadout.additions), {"coding": ("b",), "research": ("b",)})
