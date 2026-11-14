"""Generated native constraint identities remain exact and reproducible."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from branespace.data_layer.sqlserver.database.catalog import _normalize_index_names


class SQLServerMutationClockInventoryTests(unittest.TestCase):
    def test_current_after_guards_cannot_leave_failed_source_writes_committable(self):
        import re

        from branespace.data_layer.sqlserver.database.migrations import load_migrations

        current = {}
        for item in load_migrations():
            match = re.search(
                r"CREATE(?: OR ALTER)? TRIGGER (\w+) ON \w+ (AFTER|INSTEAD OF)", item.source
            )
            if match:
                current[match[1]] = (match[2], item.source)
        self.assertTrue(current)
        for name, (timing, source) in current.items():
            if timing == "AFTER":
                with self.subTest(trigger=name):
                    # SQL Server defaults triggers to ON; an explicit OFF is
                    # the dangerous exception corrected by these migrations.
                    self.assertNotIn("SET XACT_ABORT OFF", source)

    def test_every_substrate_table_has_the_exact_admitted_native_clock(self):
        from branespace.data_layer.sqlserver.database.change_tracking import (
            change_tracking_statements,
        )
        from branespace.data_layer.sqlserver.database.migrations import load_migrations

        statements = {migration.source for migration in load_migrations()}
        for expected in change_tracking_statements():
            with self.subTest(trigger=expected.split(" ON ", 1)[0]):
                self.assertIn(expected, statements)


def unique_key(name, *, system_named=True, columns=("creation_event_id",)):
    return [
        {
            "table_name": "routing_profile_current",
            "index_name": name,
            "type": 2,
            "is_unique": True,
            "is_primary_key": False,
            "is_unique_constraint": True,
            "is_disabled": False,
            "is_hypothetical": False,
            "has_filter": False,
            "filter_definition": None,
            "column_name": column,
            "key_ordinal": position,
            "is_descending_key": False,
            "is_included_column": False,
            "index_column_id": position,
            "is_system_named": system_named,
        }
        for position, column in enumerate(columns, 1)
    ]


class SQLServerCatalogTests(unittest.TestCase):
    def test_ascii_digest_columns_require_the_same_exact_binary_collation(self):
        from branespace.data_layer.sqlserver.database.catalog import read_catalog
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        column = dict.fromkeys((
            "is_rowguidcol", "is_filestream", "is_sparse", "is_column_set",
            "generated_always_type",
        ), False)
        column.update(data_type="varchar", encryption_type=None,
                      collation_name="Latin1_General_100_BIN2_UTF8")
        # The packaged raster-evidence digest is VARCHAR(71). Inspecting it
        # must reach the next catalog query, without accepting another collation.
        for collation in ("Latin1_General_100_BIN2_UTF8", "SQL_Latin1_General_CP1_CI_AS"):
            with self.subTest(collation=collation), patch(
                "branespace.data_layer.sqlserver.database.catalog.rows",
                side_effect=[[], [column | {"collation_name": collation}],
                             LookupError("next catalog query")],
            ):
                expected = LookupError if collation == column["collation_name"] else CoreStorageUnavailable
                with self.assertRaises(expected):
                    read_catalog(object(), tables=())

    def test_system_named_unique_keys_have_reproducible_complete_semantic_identity(self):
        left = unique_key("UQ__first_native_suffix", columns=("a", "b"))
        right = unique_key("UQ__second_native_suffix", columns=("a", "b"))
        _normalize_index_names(left)
        _normalize_index_names(right)
        self.assertEqual(left, right)
        self.assertTrue(left[0]["index_name"].startswith("<unique:"))
        self.assertEqual(left[0]["index_name"], left[1]["index_name"])
        self.assertNotIn("is_system_named", left[0])

    def test_explicit_names_and_unconstrained_indexes_remain_part_of_identity(self):
        for is_constraint, system_named in ((True, False), (False, None)):
            with self.subTest(is_constraint=is_constraint):
                value = unique_key("operator_named", system_named=system_named)
                value[0]["is_unique_constraint"] = is_constraint
                _normalize_index_names(value)
                self.assertEqual(value[0]["index_name"], "operator_named")

    def test_order_direction_inclusion_uniqueness_filter_and_table_are_not_erased(self):
        baseline = unique_key("generated", columns=("a", "b"))
        normalized = deepcopy(baseline)
        _normalize_index_names(normalized)
        changes = {
            "table_name": "foreign_table",
            "column_name": "other_column",
            "key_ordinal": 2,
            "is_descending_key": True,
            "is_included_column": True,
            "is_unique": False,
            "type": 1,
            "has_filter": True,
            "filter_definition": "([a] IS NOT NULL)",
        }
        for key, changed in changes.items():
            with self.subTest(key=key):
                other = deepcopy(baseline)
                other[0][key] = changed
                _normalize_index_names(other)
                self.assertNotEqual(normalized[0]["index_name"], other[0]["index_name"])
        reordered = unique_key("generated", columns=("b", "a"))
        _normalize_index_names(reordered)
        self.assertNotEqual(normalized[0]["index_name"], reordered[0]["index_name"])

    def test_distinct_constraints_keep_distinct_groups_and_primary_identity_is_unchanged(self):
        values = unique_key("generated_a") + unique_key(
            "generated_b", columns=("current_event_id",)
        )
        primary = unique_key("generated_pk", columns=("profile_id",))[0]
        primary.update(is_primary_key=True, is_unique_constraint=False)
        values.append(primary)
        _normalize_index_names(values)
        self.assertNotEqual(values[0]["index_name"], values[1]["index_name"])
        self.assertEqual(values[2]["index_name"], "<primary:routing_profile_current>")
