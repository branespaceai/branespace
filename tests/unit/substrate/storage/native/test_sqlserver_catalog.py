"""Native catalog identities, privilege admission and mutation guards remain exact."""

import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.sqlserver.database.catalog import _normalize_index_names
from branespace.data_layer.sqlserver.runtime import privileges
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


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

        column = dict.fromkeys(
            (
                "is_rowguidcol",
                "is_filestream",
                "is_sparse",
                "is_column_set",
                "generated_always_type",
            ),
            False,
        )
        column.update(
            data_type="varchar", encryption_type=None, collation_name="Latin1_General_100_BIN2_UTF8"
        )
        # The packaged raster-evidence digest is VARCHAR(71). Inspecting it
        # must reach the next catalog query, without accepting another collation.
        for collation in ("Latin1_General_100_BIN2_UTF8", "SQL_Latin1_General_CP1_CI_AS"):
            with (
                self.subTest(collation=collation),
                patch(
                    "branespace.data_layer.sqlserver.database.catalog.rows",
                    side_effect=[
                        [],
                        [column | {"collation_name": collation}],
                        LookupError("next catalog query"),
                    ],
                ),
            ):
                expected = (
                    LookupError if collation == column["collation_name"] else CoreStorageUnavailable
                )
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


class SQLServerPrivilegeDependencyTests(unittest.TestCase):
    def setUp(self):
        self.connection = object()
        self.destination = SimpleNamespace(database="fixture", user="runtime")
        self.facts = dict(
            identity=dict(
                db="fixture",
                principal="runtime",
                namespace="dbo",
                login="runtime",
                owns_database=0,
                trustworthy=False,
                chaining=False,
            ),
            permissions={key: set() for key in ("SERVER", "DATABASE", "SCHEMA")},
            databases=[],
            roles=[],
            foreign_objects=[],
            objects={(name, "U"): {"SELECT"} for name in privileges._SUBSTRATE_TABLES},
        )
        self.inventory = self.enterContext(
            patch.object(
                privileges,
                "_privilege_inventory",
                return_value=self.facts,
            )
        )
        self.prepared = self.enterContext(
            patch.object(
                privileges,
                "_prepared_tables",
                return_value={"prepared_record"},
            )
        )

    def check(self):
        privileges.require_runtime_privileges(self.connection, self.destination)

    def test_core_only_permissions_do_not_reconstruct_record_preparation(self):
        self.check()
        self.inventory.assert_called_once_with(self.connection)
        self.prepared.assert_not_called()

    def test_added_record_table_requires_custody_and_exact_write_permissions(self):
        self.facts["objects"]["prepared_record", "U"] = {"SELECT", "INSERT"}
        self.check()
        self.prepared.assert_called_once_with(self.connection)
        self.facts["objects"]["prepared_record", "U"].add("UPDATE")
        with self.assertRaisesRegex(CoreStorageUnavailable, "excessive"):
            self.check()
        self.assertEqual(self.inventory.call_count, 2)
        self.assertEqual(self.prepared.call_count, 2)

    def test_unrecognized_table_or_view_does_not_gain_runtime_authority(self):
        for kind in ("U", "V"):
            with self.subTest(kind=kind):
                self.facts["objects"]["unrecognized", kind] = {"SELECT"}
                with self.assertRaisesRegex(CoreStorageUnavailable, "inventory"):
                    self.check()
                del self.facts["objects"]["unrecognized", kind]

    def test_artifact_views_allow_only_exact_read_authority(self):
        for name in privileges._SUBSTRATE_VIEWS:
            self.facts["objects"][name, "V"] = {"SELECT", "VIEW DEFINITION"}
        self.check()
        self.prepared.assert_not_called()
        name = next(iter(privileges._SUBSTRATE_VIEWS))
        for permission in ("INSERT", "UPDATE", "DELETE", "EXECUTE"):
            with self.subTest(permission=permission):
                self.facts["objects"][name, "V"].add(permission)
                with self.assertRaisesRegex(CoreStorageUnavailable, "excessive"):
                    self.check()
                self.facts["objects"][name, "V"].remove(permission)

    def test_missing_preparation_substrate_cannot_admit_a_record_table(self):
        del self.facts["objects"][next(iter(privileges._RECORD_PREPARATION_TABLES)), "U"]
        self.facts["objects"]["prepared_record", "U"] = {"SELECT"}
        with self.assertRaisesRegex(CoreStorageUnavailable, "inventory"):
            self.check()
        self.prepared.assert_not_called()

    def test_changed_core_or_schema_permissions_are_still_rejected(self):
        self.check()
        self.facts["objects"]["core_schema_current", "U"].add("UPDATE")
        with self.assertRaisesRegex(CoreStorageUnavailable, "excessive"):
            self.check()
        self.facts["objects"]["core_schema_current", "U"].remove("UPDATE")
        self.facts["permissions"]["SCHEMA"].add("ALTER")
        with self.assertRaisesRegex(CoreStorageUnavailable, "schema mutation"):
            self.check()
        self.prepared.assert_not_called()


class SQLServerMutationProfileTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlserver.database import change_tracking

        self.module = change_tracking
        self.connection = SimpleNamespace(destination=object())
        self.definition = change_tracking._definition("events")
        self.program = {
            "name": change_tracking._name("events"),
            "definition": self.definition.replace("CREATE OR ALTER", "CREATE  ", 1),
            "is_disabled": False,
            "is_instead_of_trigger": False,
        }
        self.enterContext(patch.object(change_tracking, "_SUBSTRATE_TABLES", {"events"}))
        self.enterContext(patch.object(privileges, "require_runtime_privileges"))
        self.read = self.enterContext(
            patch.object(change_tracking, "rows", side_effect=lambda *args: [self.program])
        )

    def test_exact_observed_native_create_rendering_and_submitted_definition_are_admitted(self):
        self.assertTrue(self.module.change_tracking_eligible(self.connection))
        self.program["definition"] = self.definition
        self.assertTrue(self.module.change_tracking_eligible(self.connection))

    def test_changed_body_name_or_trigger_flags_cannot_inherit_the_native_rendering(self):
        original = dict(self.program)
        for change in (
            {"name": "unrelated"},
            {"definition": original["definition"].replace("revision=revision+1", "revision=0")},
            {"definition": original["definition"] + " -- altered"},
            {"is_disabled": True},
            {"is_instead_of_trigger": True},
        ):
            with self.subTest(change=change):
                self.program = original | change
                self.assertFalse(self.module.change_tracking_eligible(self.connection))

    def test_native_rendering_does_not_override_missing_runtime_privilege_proof(self):
        with patch.object(
            privileges, "require_runtime_privileges", side_effect=CoreStorageUnavailable("changed")
        ):
            self.assertFalse(self.module.change_tracking_eligible(self.connection))
        self.read.assert_not_called()


class SQLServerNativeInventoryTests(unittest.TestCase):
    def setUp(self):
        self.connection = object()
        self.records = [
            self.record("identity", "principal", "runtime"),
            self.record("identity", "login", "runtime"),
            self.record("identity", "owns_database", flag=0),
            self.record("permission", "SERVER", "CONNECT SQL"),
            self.record("permission", "DATABASE", "CONNECT"),
            self.record("permission", "SCHEMA", "VIEW DEFINITION"),
            self.record("token", "runtime", "SQL USER", "GRANT OR DENY"),
            self.record("token", "public", "ROLE", "GRANT OR DENY"),
            self.record("exception", flag=0),
            self.record("exception", flag=0),
            self.record("object", "events", detail="U", flag=0),
            self.record("object_grant", "events", "SELECT", "U", 1),
            self.record("object_grant", "events", "INSERT", "U", 1),
        ]

    @staticmethod
    def record(kind, name=None, value=None, detail=None, flag=None):
        return dict(record_kind=kind, name=name, value=value, detail=detail, flag=flag)

    def test_positive_inventory_is_one_read_and_never_retained(self):
        with patch.object(
            privileges, "rows", side_effect=lambda *args: tuple(self.records)
        ) as read:
            observed = privileges._privilege_inventory(self.connection)
            self.assertEqual(
                observed["objects"],
                {
                    ("events", "U"): {"VIEW DEFINITION", "SELECT", "INSERT"},
                },
            )
            self.assertEqual(read.call_count, 1)
            self.records.append(self.record("object_grant", "events", "UPDATE", "U", 1))
            changed = privileges._privilege_inventory(self.connection)
            self.assertIn("UPDATE", changed["objects"]["events", "U"])
            self.assertNotIn("UPDATE", observed["objects"]["events", "U"])
            self.assertEqual(read.call_count, 2)

    def test_complex_authority_uses_native_evaluation_without_reinterpreting_it(self):
        from copy import deepcopy

        changes = (
            self.record("permission", "SERVER", "CONTROL SERVER"),
            self.record("permission", "DATABASE", "SELECT"),
            self.record("permission", "SCHEMA", "ALTER"),
            self.record("token", "another", "ROLE", "GRANT OR DENY"),
            self.record("token", "certificate", "CERTIFICATE", "AUTHENTICATOR"),
            self.record("role", "another", flag=0),
            self.record("exception", flag=1),
            self.record("object", "owned", detail="U", flag=1),
            self.record("object_grant", "events", "CONTROL", "U", 1),
            self.record("object_grant", "events", "SELECT", "U", 0),
        )
        native = [self.record("object", "native-result", "REFERENCES", "U")]
        for change in changes:
            with (
                self.subTest(change=change),
                patch.object(
                    privileges, "rows", side_effect=[[*deepcopy(self.records), change], native]
                ) as read,
            ):
                observed = privileges._privilege_inventory(self.connection)
                self.assertEqual(observed["objects"], {("native-result", "U"): {"REFERENCES"}})
                self.assertEqual(read.call_count, 2)

    def test_missing_visibility_or_exception_witness_uses_native_evaluation(self):
        for kind in ("permission", "exception", "token"):
            with (
                self.subTest(kind=kind),
                patch.object(
                    privileges,
                    "rows",
                    side_effect=[
                        [item for item in self.records if item["record_kind"] != kind],
                        [],
                    ],
                ) as read,
            ):
                self.assertEqual(privileges._privilege_inventory(self.connection)["objects"], {})
                self.assertEqual(read.call_count, 2)

    def test_explicit_native_path_does_not_make_a_catalogue_probe_first(self):
        with patch.object(privileges, "rows", return_value=[]) as read:
            privileges._privilege_inventory(self.connection, native=True)
            self.assertEqual(read.call_count, 1)
            self.assertNotIn("sys.user_token", read.call_args.args[1])
