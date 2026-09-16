from __future__ import annotations

import json
import re
import unittest

from agent_loadout.cli import schema_bytes


class SchemaScalarContractTests(unittest.TestCase):
    def test_path_patterns_cover_parser_valid_spelling_and_reject_traversal(self) -> None:
        desired = json.loads(schema_bytes("desired"))
        relative = re.compile(desired["$defs"]["relative_path"]["pattern"])
        root = re.compile(desired["$defs"]["source"]["oneOf"][0]["properties"]["root"]["pattern"])

        self.assertIsNotNone(relative.search("skills/.hidden tool"))
        for invalid in (
            "../skills",
            "skills/./tool",
            "skills//tool",
            "skills/tool/",
            "skills/\x00tool",
            "skills/\ntool",
        ):
            self.assertIsNone(relative.search(invalid))
        self.assertIsNotNone(root.search("/home/test user/.skills"))
        for invalid in (
            "/",
            "//skills",
            "/./skills",
            "/../skills",
            "/home/../skills",
            "/home//skills",
            "/home/skills/",
            "/home/\x00",
            "/home/\nskills",
        ):
            self.assertIsNone(root.search(invalid))

        reviews = json.loads(schema_bytes("reviews"))
        review_relative = re.compile(reviews["$defs"]["relative_path"]["pattern"])
        review_root = re.compile(reviews["$defs"]["absolute_path"]["pattern"])
        self.assertIsNotNone(review_relative.search("skills/.hidden tool"))
        self.assertIsNotNone(review_root.search("/home/test user/.skills"))
        self.assertIsNone(review_relative.search("skills//tool"))
        self.assertIsNone(review_root.search("/../skills"))

    def test_repository_patterns_cover_parser_valid_spelling_and_reject_credentials(self) -> None:
        for kind in ("desired", "reviews", "observations"):
            with self.subTest(kind=kind):
                schema = json.loads(schema_bytes(kind))
                if kind == "desired":
                    pattern = schema["$defs"]["source"]["oneOf"][1]["properties"]["repository"][
                        "pattern"
                    ]
                else:
                    pattern = schema["$defs"]["repository"]["pattern"]
                repository = re.compile(pattern)
                self.assertIsNotNone(repository.search("https://example.com/~owner/skills.git"))
                self.assertIsNone(repository.search("https://user@example.com/owner/skills.git"))
                for invalid in (
                    "https://./repo",
                    "https://a.-b/repo",
                    "https://a-.b/repo",
                    "https://example.com:/repo",
                    "https://example.com:0443/repo",
                    "https://example.com/a/../repo",
                    "https://example.com/a//repo",
                    "https://example.com/repo?",
                    "https://example.com/repo#",
                    "https://example.com/repo\nsuffix",
                    "https://example.com/repo\x00suffix",
                ):
                    self.assertIsNone(repository.search(invalid))
                if kind == "desired":
                    self.assertIsNotNone(
                        repository.search("HTTPS://GITHUB.COM:443/example/skills.git/")
                    )
                    self.assertIsNotNone(repository.search("https://example.com/repo//"))
                else:
                    self.assertIsNone(
                        repository.search("HTTPS://GITHUB.COM:443/example/skills.git/")
                    )
                    self.assertIsNone(
                        repository.search("https://example.com:8443/owner/skills.git")
                    )
                    self.assertIsNone(repository.search("https://example.com/owner/skills.git/"))

    def test_exact_scalar_patterns_reject_forbidden_suffixes(self) -> None:
        desired = json.loads(schema_bytes("desired"))
        reviews = json.loads(schema_bytes("reviews"))
        observations = json.loads(schema_bytes("observations"))

        patterns = (
            (desired["$defs"]["name"]["pattern"], "demo\n"),
            (desired["$defs"]["sha256"]["pattern"], f"{'a' * 64}\n"),
            (desired["$defs"]["git_revision"]["pattern"], f"{'a' * 40}\n"),
            (reviews["$defs"]["clean_name"]["pattern"], "demo\n"),
            (reviews["$defs"]["sha256"]["pattern"], f"{'a' * 64}\n"),
            (reviews["$defs"]["git_revision"]["pattern"], f"{'a' * 40}\n"),
            (reviews["$defs"]["utc_timestamp"]["pattern"], "2026-09-16T12:00:00Z\n"),
            (observations["$defs"]["git_revision"]["pattern"], f"{'a' * 40}\n"),
            (
                observations["$defs"]["utc_timestamp"]["pattern"],
                "2026-09-16T12:00:00Z\n",
            ),
        )
        for pattern, invalid in patterns:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.compile(pattern).search(invalid))


if __name__ == "__main__":
    unittest.main()
