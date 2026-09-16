import unittest
from datetime import UTC, datetime

from agent_loadout.errors import LoadoutError
from agent_loadout.model import (
    Approval,
    ApprovalBasis,
    ResolvedDirectoryProvenance,
    ResolvedGitProvenance,
    ReviewAuthority,
    Revocation,
    VersionedTreeIdentity,
)
from agent_loadout.records import approval_id, canonical_json_bytes
from agent_loadout.reviews import (
    add_approval,
    add_revocation,
    approval_to_json,
    parse_review_authority,
    permits,
    required_approval_id,
    serialize_review_authority,
)

TREE = VersionedTreeIdentity(2, "a" * 64)
OTHER_TREE = VersionedTreeIdentity(2, "b" * 64)
REVISION = "c" * 40
WHEN = datetime(2026, 9, 16, 12, tzinfo=UTC)
GIT = ResolvedGitProvenance("https://github.com/example/skills.git", REVISION, "skills/review")
DIRECTORY = ResolvedDirectoryProvenance("/srv/skills", "review")


def approval(*, provenance=GIT, tree=TREE, name="review", provider="example"):
    return Approval(name, provider, tree, provenance, ApprovalBasis.owned_review, WHEN)


class ReviewAuthorityTests(unittest.TestCase):
    def test_exact_provenance_is_required_and_unrelated_facts_do_not_change_lookup(self):
        authority = ReviewAuthority(1, (approval(),), ())
        self.assertTrue(
            permits(authority, name="review", provider="example", tree=TREE, provenance=GIT)
        )
        self.assertFalse(
            permits(authority, name="review", provider="example", tree=TREE, provenance=DIRECTORY)
        )

        required = required_approval_id(
            authority, name="review", provider="example", tree=TREE, provenance=GIT
        )
        expanded = add_approval(authority, approval(name="unrelated", tree=OTHER_TREE))
        self.assertEqual(
            required,
            required_approval_id(
                expanded, name="review", provider="example", tree=TREE, provenance=GIT
            ),
        )

    def test_revocation_is_global_to_the_tree_and_overrides_later_approval(self):
        authority = add_revocation(
            ReviewAuthority(1, (approval(),), ()), Revocation(TREE, "unsafe instruction", WHEN)
        )
        authority = add_approval(
            authority,
            approval(
                provenance=ResolvedGitProvenance(
                    "https://github.com/other/skills.git", REVISION, "different/path"
                ),
                name="other-skill",
                provider="other",
            ),
        )
        self.assertFalse(
            permits(authority, name="review", provider="example", tree=TREE, provenance=GIT)
        )
        self.assertFalse(
            permits(
                authority,
                name="other-skill",
                provider="other",
                tree=TREE,
                provenance=ResolvedGitProvenance(
                    "https://github.com/other/skills.git", REVISION, "different/path"
                ),
            )
        )

    def test_derived_ids_are_not_stored_and_duplicate_facts_are_rejected(self):
        record = approval()
        identifier = approval_id(approval_to_json(record))
        payload = serialize_review_authority(ReviewAuthority(1, (record,), ()))
        self.assertNotIn(b'"id"', payload)
        parsed = parse_review_authority(payload)
        self.assertEqual(identifier, approval_id(approval_to_json(parsed.approvals[0])))

        duplicate = b"""{
          "schema_version": 1,
          "approvals": [
            {"name":"review","provider":"example","tree":{"tree_hash_version":2,"tree_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},"provenance":{"kind":"git","repository":"https://github.com/example/skills.git","revision":"cccccccccccccccccccccccccccccccccccccccc","path":"skills/review"},"basis":"owned_review","recorded_at":"2026-09-16T12:00:00Z"},
            {"name":"review","provider":"example","tree":{"tree_hash_version":2,"tree_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},"provenance":{"kind":"git","repository":"https://github.com/example/skills.git","revision":"cccccccccccccccccccccccccccccccccccccccc","path":"skills/review"},"basis":"owned_review","recorded_at":"2026-09-16T12:00:00Z"}
          ],
          "revocations": []
        }"""
        with self.assertRaises(LoadoutError):
            parse_review_authority(duplicate)

    def test_optional_basis_ids_must_be_absent_not_null(self):
        body = approval_to_json(approval())
        body["preparation_id"] = None
        document = {
            "schema_version": 1,
            "approvals": [body],
            "revocations": [],
        }

        with self.assertRaises(LoadoutError):
            parse_review_authority(canonical_json_bytes(document))


if __name__ == "__main__":
    unittest.main()
