"""
Schema navigation preserves diagnostic spelling without validating input values.
"""

import unittest

from agent_loadout.core.fields import JSON_ROOT, Address, RawJsonNode, Record
from agent_loadout.core.schema import (
    ADDITIONS,
    DESIRED_CONTEXT,
    DESIRED_ROOT,
    DIRECTORY_ROOTS,
    HARNESS_BINDINGS,
    LIBRARY,
    LOADOUT,
    LOCATIONS_CONTEXT,
    LOCATIONS_ROOT,
    SOURCES,
    Binding,
    Desired,
    LibraryEntry,
    Loadout,
    Locations,
    Source,
    View,
)


class AddressTests(unittest.TestCase):
    def test_record_map_and_sequence_navigation_leave_parent_addresses_unchanged(self) -> None:
        provider = DESIRED_ROOT[Desired.sources]["upstream"]
        roots = provider[Source.skill_roots]

        self.assertEqual(roots[12].render(), "sources.upstream.skill_roots.12")
        self.assertEqual(provider[Source.repository].render(), "sources.upstream.repository")
        self.assertEqual(roots.render(), "sources.upstream.skill_roots")
        self.assertEqual(provider.render(), "sources.upstream")
        self.assertEqual(SOURCES.render(), "sources")
        self.assertEqual(DESIRED_ROOT.render(), "$")

    def test_addresses_are_not_iterable_collections(self) -> None:
        for address in (SOURCES, LIBRARY["notes"], ADDITIONS["coding"], HARNESS_BINDINGS["shared"]):
            with self.subTest(address=address.render()):
                self.assertRaises(TypeError, iter, address)

    def test_nested_loadout_and_library_sequences_use_dot_decimal_indices(self) -> None:
        self.assertEqual(ADDITIONS["coding"][2].render(), "loadout.additions.coding.2")
        self.assertEqual(LOADOUT[Loadout.shared][0].render(), "loadout.shared.0")
        self.assertEqual(
            LIBRARY["notes"][LibraryEntry.former_names][1].render(),
            "library.notes.former_names.1",
        )
        self.assertEqual(DIRECTORY_ROOTS["local"].render(), "directory_roots.local")
        self.assertEqual(
            HARNESS_BINDINGS["claude"][Binding.view][View.addition_set].render(),
            "harness_bindings.claude.view.addition_set",
        )

    def test_contextual_roots_and_bare_version_value_addresses_are_distinct(self) -> None:
        self.assertEqual(DESIRED_CONTEXT.render(), "desired")
        self.assertEqual(LOCATIONS_CONTEXT.render(), "locations")
        self.assertEqual(LOCATIONS_ROOT.render(), "$")
        self.assertEqual(DESIRED_CONTEXT[Desired.schema_version].render(), "desired.schema_version")
        self.assertEqual(DESIRED_ROOT[Desired.schema_version].render(), "schema_version")
        self.assertEqual(
            LOCATIONS_CONTEXT[Locations.directory_roots].render(),
            "locations.directory_roots",
        )
        self.assertEqual(LOCATIONS_ROOT[Locations.schema_version].render(), "schema_version")

    def test_arbitrary_members_preserve_printable_text_and_escape_whole_unsafe_text(self) -> None:
        for member, expected in (
            ("", ""),
            ("$", "$"),
            ("a.b", "a.b"),
            ("with spaces", "with spaces"),
            ("quote'\"", "quote'\""),
            ("caf\u00e9", "caf\u00e9"),
            ("\u65e5\u672c", "\u65e5\u672c"),
            ("\U0001f680", "\U0001f680"),
            ("bad\nkey", "'bad\\nkey'"),
            ("bad\rkey", "'bad\\rkey'"),
            ("bad\tkey", "'bad\\tkey'"),
            ("bad\x1bkey", "'bad\\x1bkey'"),
            ("\x00", "'\\x00'"),
            ("\ud800", "'\\ud800'"),
            ("\udfff", "'\\udfff'"),
            ("caf\u00e9\n", "'caf\\xe9\\n'"),
            ("\u65e5\n", "'\\u65e5\\n'"),
            ("a\u200db", "'a\\u200db'"),
            ("bad'\nkey", '"bad\'\\nkey"'),
        ):
            with self.subTest(member=ascii(member)):
                self.assertEqual(JSON_ROOT.raw_member(member).render(), expected)
                self.assertEqual(SOURCES[member].render(), f"sources.{expected}")

    def test_dollar_and_empty_members_preserve_the_legacy_root_fold(self) -> None:
        self.assertEqual(JSON_ROOT.raw_member("$").raw_member("value").render(), "value")
        self.assertEqual(JSON_ROOT.raw_member("$").raw_member("$").raw_index(4).render(), "4")
        self.assertEqual(JSON_ROOT.raw_member("").raw_member("value").render(), ".value")
        self.assertEqual(
            JSON_ROOT.raw_member("value").raw_member("$").raw_index(4).render(), "value.$.4"
        )
        self.assertEqual(
            JSON_ROOT.raw_member("").raw_member("$").raw_member("value").render(), ".$.value"
        )
        self.assertEqual(JSON_ROOT.render(), "$")

    def test_explicit_empty_and_dollar_contexts_follow_the_same_fold(self) -> None:
        empty = Address[RawJsonNode](context="")
        dollar = Address[RawJsonNode](context="$")
        named = Address[RawJsonNode](context="report.root")

        self.assertEqual(empty.render(), "")
        self.assertEqual(empty.raw_member("value").render(), ".value")
        self.assertEqual(dollar.raw_member("$").raw_index(0).render(), "0")
        self.assertEqual(named.raw_member("value").render(), "report.root.value")

    def test_unknown_fields_continue_through_raw_members_and_indices(self) -> None:
        unknown = DESIRED_CONTEXT.unknown_field("future\nsetting")
        nested = unknown.raw_index(1).raw_member("a.b").raw_index(0)

        self.assertEqual(nested.render(), "desired.'future\\nsetting'.1.a.b.0")
        self.assertEqual(unknown.render(), "desired.'future\\nsetting'")
        self.assertEqual(
            LIBRARY["notes"].unknown_field("extra").raw_member("$").raw_index(2).render(),
            "library.notes.extra.$.2",
        )
        self.assertEqual(
            JSON_ROOT.raw_index(3).raw_member("payload").raw_index(1).render(), "3.payload.1"
        )


class RecordTests(unittest.TestCase):
    def test_new_owned_records_have_independent_state(self) -> None:
        first = Record[LibraryEntry]()
        second = Record[LibraryEntry]()
        first[LibraryEntry.path] = "skills/first"

        self.assertFalse(second.has(LibraryEntry.path))
        second[LibraryEntry.path] = "skills/second"
        self.assertEqual(first[LibraryEntry.path], "skills/first")
        self.assertEqual(second[LibraryEntry.path], "skills/second")
