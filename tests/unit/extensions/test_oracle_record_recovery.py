"""Exact Oracle constraint checks with bounded set reads and no retained facts."""

import copy
import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable


@unittest.skipUnless(find_spec("oracledb"), "requires the optional Oracle driver")
class OracleConstraintInspectionTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.extensions import record_recovery

        self.native = record_recovery
        self.object = SimpleNamespace(
            name="CHILD",
            kind="table",
            constraints=(
                ("CHILD_PK", "P", ("ID", "REVISION"), None, None, ()),
                ("CHILD_CHECK", "C", ("ID", "REVISION"), "ID > 0 AND REVISION > 0", None, ()),
                ("CHILD_FK", "R", ("ID", "REVISION"), None, "PARENT", ("ID", "REVISION")),
            ),
        )
        self.constraints = [
            dict(
                constraint_name=name,
                constraint_type=kind,
                status="ENABLED",
                validated="VALIDATED",
                deferrable="NOT DEFERRABLE",
                deferred="IMMEDIATE",
                rely=None,
                delete_rule="NO ACTION" if kind == "R" else None,
                search_condition=condition,
                r_owner="CORE" if kind == "R" else None,
                r_constraint_name="PARENT_PK" if kind == "R" else None,
                current_owner="CORE",
            )
            for name, kind, _, condition, *_ in self.object.constraints
        ]
        self.columns = [
            dict(constraint_name=name, table_name=table, column_name=column)
            for name, table in (
                ("CHILD_PK", "CHILD"),
                ("CHILD_CHECK", "CHILD"),
                ("CHILD_FK", "CHILD"),
                ("PARENT_PK", "PARENT"),
            )
            for column in ("ID", "REVISION")
        ]
        self.calls = []
        self.enterContext(patch.object(self.native, "_native_rows", self.read))

    def read(self, connection, statement, parameters):
        self.calls.append((statement, parameters))
        if "FROM user_constraints WHERE" in statement:
            values = copy.deepcopy(self.constraints)
            if "table_name IN" in statement:
                values = [dict(value, table_name=self.object.name) for value in values]
            return values
        self.assertIn("FROM user_cons_columns", statement)
        self.assertIn("ORDER BY constraint_name,position,column_name", statement)
        return copy.deepcopy(
            [item for item in self.columns if item["constraint_name"] in parameters]
        )

    def inspect(self):
        self.native._inspect_constraints(object(), self.object)

    def test_exact_composite_keys_and_check_expression_use_two_reads(self):
        self.inspect()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(
            set(self.calls[1][1]), {"CHILD_PK", "CHILD_CHECK", "CHILD_FK", "PARENT_PK"}
        )

    def test_changed_constraint_facts_are_rejected(self):
        for key, value in (
            ("constraint_type", "U"),
            ("status", "DISABLED"),
            ("validated", "NOT VALIDATED"),
            ("deferrable", "DEFERRABLE"),
            ("deferred", "DEFERRED"),
            ("rely", "RELY"),
        ):
            with self.subTest(key=key):
                original = self.constraints[0][key]
                self.constraints[0][key] = value
                with self.assertRaises(RecordSchemaUnavailable):
                    self.inspect()
                self.constraints[0][key] = original

    def test_missing_extra_and_duplicate_constraints_are_rejected(self):
        original = copy.deepcopy(self.constraints)
        for values in (
            original[:-1],
            original + [original[0]],
            original + [dict(original[0], constraint_name="EXTRA")],
        ):
            with self.subTest(size=len(values)):
                self.constraints = values
                with self.assertRaises(RecordSchemaUnavailable):
                    self.inspect()

    def test_references_cannot_change_owner_target_or_delete_rule(self):
        for key, value in (
            ("r_owner", "OTHER"),
            ("r_constraint_name", "MISSING"),
            ("delete_rule", "CASCADE"),
        ):
            with self.subTest(key=key):
                original = self.constraints[2][key]
                self.constraints[2][key] = value
                with self.assertRaises(RecordSchemaUnavailable):
                    self.inspect()
                self.constraints[2][key] = original
        self.columns[-1]["table_name"] = "OTHER_TABLE"
        with self.assertRaises(RecordSchemaUnavailable):
            self.inspect()

    def test_composite_key_order_missing_and_duplicate_columns_are_rejected(self):
        original = copy.deepcopy(self.columns)
        for values in (
            [original[1], original[0], *original[2:]],
            [*original[:-2], original[-1], original[-2]],
            original[:-1],
            original + [original[-1]],
        ):
            with self.subTest(columns=values):
                self.columns = values
                with self.assertRaises(RecordSchemaUnavailable):
                    self.inspect()

    def test_check_columns_ignore_order_but_preserve_expression(self):
        self.columns[2], self.columns[3] = self.columns[3], self.columns[2]
        self.inspect()
        self.constraints[1]["search_condition"] = "ID > 0 OR REVISION > 0"
        with self.assertRaises(RecordSchemaUnavailable):
            self.inspect()

    def test_next_inspection_reads_current_facts_again(self):
        self.inspect()
        self.constraints[0]["status"] = "DISABLED"
        with self.assertRaises(RecordSchemaUnavailable):
            self.inspect()
        self.assertEqual(len(self.calls), 4)

    def test_large_roster_has_bounded_batches(self):
        self.object.constraints = tuple(
            (f"KEY_{i}", "P", ("ID",), None, None, ()) for i in range(600)
        )
        self.constraints = [
            dict(self.constraints[0], constraint_name=item[0]) for item in self.object.constraints
        ]
        self.columns = [
            dict(constraint_name=item[0], table_name="CHILD", column_name="ID")
            for item in self.object.constraints
        ]
        self.inspect()
        self.assertEqual([len(args) for _, args in self.calls[1:]], [256, 256, 88])

    def test_dictionary_object_roster_is_batched_and_owned_only_by_one_inspection(self):
        objects = [SimpleNamespace(name=f"TABLE_{i:03}", kind="table") for i in range(600)]
        status = "VALID"

        def read(connection, statement, parameters):
            self.assertIn("FROM user_objects WHERE object_name IN", statement)
            return tuple(
                dict(object_name=name, object_type="TABLE", status=status) for name in parameters
            )

        with patch.object(self.native, "_native_rows", side_effect=read) as queries:
            current = self.native._NativeDefinitions(object(), objects)
            for obj in objects:
                self.assertEqual(
                    current.read("objects", obj.name),
                    ({"object_type": "TABLE", "status": "VALID"},),
                )
            self.assertEqual([len(call.args[2]) for call in queries.call_args_list], [256, 256, 88])
            status = "INVALID"
            next_inspection = self.native._NativeDefinitions(object(), objects)
            self.assertEqual(
                next_inspection.read("objects", objects[0].name)[0]["status"], "INVALID"
            )
            self.assertEqual(queries.call_count, 6)

    def test_invisible_trigger_checks_its_schema_in_the_same_metadata_query(self):
        trigger = SimpleNamespace(name="NATIVE_GUARD", kind="trigger", table="ROWS", body="NULL;")
        definition = (
            "<ROWSET><ROW><TRIGGER_T><SCHEMA_OBJ><NAME>NATIVE_GUARD</NAME>"
            "<OWNER_NAME>CORE</OWNER_NAME><TYPE_NUM>12</TYPE_NUM><STATUS>1</STATUS>"
            "</SCHEMA_OBJ></TRIGGER_T></ROW></ROWSET>"
        )
        owner = "CORE"

        def read(connection, statement, parameters):
            if "FROM user_objects " in statement or "FROM user_errors " in statement:
                return ()
            if "FROM user_triggers " in statement:
                return (
                    dict(
                        trigger_name=trigger.name,
                        table_name=trigger.table,
                        trigger_type="BEFORE EACH ROW",
                        triggering_event="INSERT OR UPDATE OR DELETE",
                        when_clause=None,
                        status="ENABLED",
                        trigger_body=trigger.body,
                    ),
                )
            self.assertIn("FROM plugin_record_object_metadata ", statement)
            self.assertIn("SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS current_owner", statement)
            return (dict(object_name=trigger.name, definition=definition, current_owner=owner),)

        with patch.object(self.native, "_native_rows", side_effect=read):
            self.assertTrue(self.native.inspect_object(object(), trigger))
            owner = "ANOTHER_SCHEMA"
            with self.assertRaises(RecordSchemaUnavailable):
                self.native.inspect_object(object(), trigger)

    def test_foreign_batch_rows_and_duplicate_objects_are_rejected(self):
        with (
            patch.object(
                self.native,
                "_native_rows",
                return_value=(
                    {"object_name": "FOREIGN", "object_type": "TABLE", "status": "VALID"},
                ),
            ),
            self.assertRaises(RecordSchemaUnavailable),
        ):
            self.native.inspect_object(object(), self.object)
        duplicate = {"object_name": self.object.name, "object_type": "TABLE", "status": "VALID"}
        with (
            patch.object(self.native, "_native_rows", return_value=(duplicate, duplicate)),
            self.assertRaises(RecordSchemaUnavailable),
        ):
            self.native.inspect_object(object(), self.object)


if __name__ == "__main__":
    unittest.main()
