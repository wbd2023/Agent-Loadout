from __future__ import annotations

import unittest
from datetime import UTC, datetime

from agent_loadout.errors import ErrorCode, LoadoutError
from agent_loadout.records import (
    canonical_json_bytes,
    canonical_utc_timestamp,
    derive_id,
    desired_id,
    normalize_absolute_posix_path,
    normalize_https_repository,
    normalize_relative_posix_path,
    parse_utc_timestamp,
    require_array,
    require_integer,
    require_string,
    strict_json_loads,
)


class StrictJsonTests(unittest.TestCase):
    def test_duplicate_object_key_is_rejected(self) -> None:
        with self.assertRaises(LoadoutError) as raised:
            strict_json_loads('{"name":"first","name":"second"}')

        self.assertEqual(raised.exception.code, ErrorCode.invalid_json)
        self.assertEqual(raised.exception.details["reason"], "duplicate-key")

    def test_numeric_overflow_is_rejected_as_nonfinite(self) -> None:
        with self.assertRaises(LoadoutError) as raised:
            strict_json_loads("1e400")

        self.assertEqual(raised.exception.code, ErrorCode.invalid_json)
        self.assertEqual(raised.exception.details["reason"], "non-finite-number")

    def test_canonical_semantics_ignore_object_key_order(self) -> None:
        first = strict_json_loads('{"library":{"b":2,"a":1},"schema_version":1}')
        second = strict_json_loads('{"schema_version":1,"library":{"a":1,"b":2}}')

        self.assertEqual(canonical_json_bytes(first), canonical_json_bytes(second))
        self.assertEqual(desired_id(first), desired_id(second))
        self.assertTrue(canonical_json_bytes(first).endswith(b"\n"))


class ScalarValidationTests(unittest.TestCase):
    def test_booleans_are_not_integers(self) -> None:
        with self.assertRaises(LoadoutError) as raised:
            require_integer(True, path="$.minimum_soak_seconds")

        self.assertEqual(raised.exception.code, ErrorCode.invalid_value)
        self.assertEqual(raised.exception.details["expected"], "integer")

    def test_integer_and_array_are_not_accepted_as_strings(self) -> None:
        with self.assertRaises(LoadoutError):
            require_string(1, path="$.provider")
        with self.assertRaises(LoadoutError):
            require_array({"name": "skill"}, path="$.shared")


class SourceNormalizationTests(unittest.TestCase):
    def test_paths_require_normalized_posix_spelling(self) -> None:
        self.assertEqual(normalize_relative_posix_path("skills/example"), "skills/example")
        self.assertEqual(normalize_absolute_posix_path("/srv/skills"), "/srv/skills")

        for path in (
            "",
            "skills//example",
            "skills/../example",
            "/skills/example",
            "skills/\nexample",
        ):
            with self.assertRaises(LoadoutError):
                normalize_relative_posix_path(path)
        for path in (
            "/",
            "/srv//skills",
            "/srv/../skills",
            "srv/skills",
            "/srv/\nskills",
        ):
            with self.assertRaises(LoadoutError):
                normalize_absolute_posix_path(path)

    def test_repository_normalization_removes_equivalent_url_spelling(self) -> None:
        self.assertEqual(
            normalize_https_repository("HTTPS://GITHUB.COM:443/example/skills.git/"),
            "https://github.com/example/skills.git",
        )
        for invalid in (
            "https://user@github.com/example/skills.git",
            "https://a.-b/repo",
            "https://a-.b/repo",
            "https://example.com:0443/repo",
            "https://example.com:/repo",
            "https://example.com/a/../repo",
            "https://example.com/repo?",
            "https://example.com/repo#",
        ):
            with self.assertRaises(LoadoutError):
                normalize_https_repository(invalid)


class IdentityAndTimestampTests(unittest.TestCase):
    def test_equivalent_offset_timestamps_normalize_to_one_utc_value(self) -> None:
        parsed = parse_utc_timestamp("2026-09-16T14:30:00+02:00")

        self.assertEqual(parsed, datetime(2026, 9, 16, 12, 30, tzinfo=UTC))
        self.assertEqual(canonical_utc_timestamp(parsed), "2026-09-16T12:30:00Z")
        self.assertEqual(
            canonical_utc_timestamp(datetime(2026, 9, 16, 12, 30, 1, 120_000, tzinfo=UTC)),
            "2026-09-16T12:30:01.12Z",
        )

    def test_derived_ids_are_domain_separated(self) -> None:
        body = {"name": "test-skill", "tree_sha256": "a" * 64}

        self.assertEqual(derive_id("approval", body), derive_id("approval", dict(body)))
        self.assertNotEqual(derive_id("approval", body), derive_id("revocation", body))


if __name__ == "__main__":
    unittest.main()
