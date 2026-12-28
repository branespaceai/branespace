"""Historical declaration, native FK and private-owner behavior, without release claims."""

import importlib
import sqlite3
import unittest
from dataclasses import replace

from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
from branespace.kernel.domain.domain_records.references import (
    DomainRecordVersionReferenceDeclaration,
    parse_reference,
    reference_manifest_value,
)
from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordValidationError,
)
from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration


def report_declaration():
    reference = DomainRecordVersionReferenceDeclaration(
        ("captures", None, "record_id"),
        ("captures", None, "revision"),
        "fixture.target.v1",
        "fixture.report.captures",
    )
    declaration = record_declaration("report")
    return replace(
        declaration,
        record_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "label": {"type": "string", "minLength": 1, "maxLength": 80},
                "captures": {
                    "type": "array",
                    "maxItems": 5,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "record_id": {"type": "string", "minLength": 36, "maxLength": 36},
                            "revision": {"type": "integer", "minimum": 1},
                        },
                        "required": ["record_id", "revision"],
                    },
                },
            },
            "required": ["label", "captures"],
        },
        record_references=(reference,),
    )


class HistoricalReferenceDeclarationTests(unittest.TestCase):
    def test_inert_declaration_round_trip_preserves_paths(self):
        reference = report_declaration().record_references[0]
        self.assertEqual(parse_reference(reference_manifest_value(reference)), reference)
        for change in (
            {"sql": "SELECT 1"},
            {"field": "captures"},
            {"revision_path": ["elsewhere", "revision"]},
        ):
            with self.subTest(change=change), self.assertRaises(DomainRecordValidationError):
                parse_reference(reference_manifest_value(reference) | change)

    def test_frozen_event_paths_preserve_the_exact_declaration(self):
        from branespace.kernel.domain.substrate.json_values import freeze_json_like

        reference = report_declaration().record_references[0]
        value = reference_manifest_value(reference)
        self.assertEqual(parse_reference(freeze_json_like(value)), reference)
        for path in ([], [None], ["captures"] * 17, "captures", {"field": "captures"}, [False]):
            with self.subTest(path=path), self.assertRaises(DomainRecordValidationError):
                parse_reference(freeze_json_like(value | {"record_id_path": path}))

    def test_equivalent_enum_order_preserves_all_native_definitions(self):
        from branespace.data_layer.common.domain_record_fields.preparation import build_schema_plan
        from branespace.kernel.domain.extensions.domain_records import (
            domain_record_declaration_manifest_value,
        )

        declaration = record_declaration()
        shape = domain_record_declaration_manifest_value(declaration)["record_schema"]
        shape["properties"]["label"]["enum"] = ["Zulu", "Alpha"]
        request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (replace(declaration, record_schema=shape),),
        )
        shape["properties"]["label"]["enum"] = ["Alpha", "Zulu"]
        equivalent = replace(request, declarations=(replace(declaration, record_schema=shape),))
        self.assertEqual(request.digest, equivalent.digest)
        for module in (
            "sqlite.extensions.domain_records.field_schema",
            "postgresql.extensions.record_schema",
            "oracle.extensions.record_schema",
            "mysql.extensions.record_schema",
            "sqlserver.extensions.record_schema",
        ):
            native = importlib.import_module(f"branespace.data_layer.{module}")
            with self.subTest(module=module):
                plan = build_schema_plan(request, native.record_schema_objects)
                other = build_schema_plan(equivalent, native.record_schema_objects)
                self.assertEqual(plan.facts, other.facts)
                self.assertEqual(plan.objects, other.objects)

    def test_child_cycles_do_not_change_canonical_receipt_order(self):
        from branespace.data_layer.common.domain_record_fields.preparation import (
            materialization_layouts,
        )
        from branespace.kernel.domain.extensions.domain_records import (
            domain_record_declaration_manifest_value,
        )

        first = report_declaration()
        second = replace(
            record_declaration("target"),
            record_schema=domain_record_declaration_manifest_value(first)["record_schema"],
            record_references=(
                DomainRecordVersionReferenceDeclaration(
                    ("captures", None, "record_id"),
                    ("captures", None, "revision"),
                    first.record_type_id,
                    "fixture.target.captures",
                ),
            ),
        )
        request = RecordSchemaRequest(PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (first, second))
        for provider in ("postgresql", "oracle", "mysql", "sqlserver"):
            native = importlib.import_module(
                f"branespace.data_layer.{provider}.extensions.record_schema"
            )
            with self.subTest(provider=provider):
                plan = native.schema_plan(request)
                self.assertEqual(plan.facts["declarations"], request.facts["declarations"])
                self.assertEqual(materialization_layouts(plan.layouts), plan.layouts)

    def test_root_dependencies_change_execution_order_only_and_reject_cycles(self):
        from branespace.data_layer.common.domain_record_fields.preparation import (
            build_schema_plan,
            materialization_layouts,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        def root_reference(name, target):
            return replace(
                record_declaration(name),
                record_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "label": {"type": "string", "minLength": 1, "maxLength": 80},
                        "target_id": {"type": "string", "minLength": 36, "maxLength": 36},
                        "target_revision": {"type": "integer", "minimum": 1},
                    },
                    "required": ["label", "target_id", "target_revision"],
                },
                record_references=(
                    DomainRecordVersionReferenceDeclaration(
                        ("target_id",),
                        ("target_revision",),
                        target,
                        f"fixture.{name}.captures",
                    ),
                ),
            )

        first = root_reference("report", "fixture.target.v1")
        second = record_declaration("target")
        request = RecordSchemaRequest(PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (first, second))
        cyclic = replace(
            request, declarations=(first, root_reference("target", first.record_type_id))
        )
        for module in (
            "sqlite.extensions.domain_records.field_schema",
            "postgresql.extensions.record_schema",
            "oracle.extensions.record_schema",
            "mysql.extensions.record_schema",
            "sqlserver.extensions.record_schema",
        ):
            native = importlib.import_module(f"branespace.data_layer.{module}")
            with self.subTest(module=module):
                plan = build_schema_plan(request, native.record_schema_objects)
                self.assertEqual(plan.layouts[0].declaration, first)
                self.assertEqual(plan.facts["declarations"], request.facts["declarations"])
                self.assertEqual(
                    materialization_layouts(plan.layouts), tuple(reversed(plan.layouts))
                )
                with self.assertRaisesRegex(RecordSchemaUnavailable, "Cyclic historical"):
                    build_schema_plan(cyclic, native.record_schema_objects)

    def test_all_native_compilers_target_the_exact_retained_version_columns(self):
        request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (report_declaration(), record_declaration("target")),
        )
        for provider in ("postgresql", "oracle", "mysql", "sqlserver"):
            native = importlib.import_module(
                f"branespace.data_layer.{provider}.extensions.record_schema"
            )
            with self.subTest(provider=provider):
                plan = native.schema_plan(request)
                self.assertEqual(
                    [item.declaration.record_type_id for item in plan.layouts],
                    ["fixture.report.v1", "fixture.target.v1"],
                )
                self.assertEqual(plan.facts["declarations"], request.facts["declarations"])
                report, objects = plan.layouts[0], plan.objects[0]
                ref = report.references[0]
                self.assertNotEqual(ref.table, report.root.name)
                self.assertIsNotNone(ref.revision_column)
                obj = next(obj for obj in objects if obj.name.lower() == ref.table)
                self.assertIn("FOREIGN KEY", obj.sql)
                self.assertIn(plan.layouts[1].root.name, obj.sql.lower())
                self.assertIn("revision", obj.sql.lower())


class SQLiteHistoricalForeignKeyTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import (
            record_schema_objects,
        )
        from tests.integration.domain_records.test_selected_records import (
            SQLiteNativeRecordFieldsTests,
        )

        self.fixture = SQLiteNativeRecordFieldsTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.layout = compile_record_layout(PLUGIN, report_declaration())
        with self.fixture.operator_connection() as connection:
            for obj in record_schema_objects(
                self.layout, declarations=(self.fixture.target, self.layout)
            ):
                connection.execute(obj.sql)
        self.target = self.fixture.publish({"label": "Target"}, layout=self.fixture.target)

    def publish(self, record_id, revision):
        return self.fixture.publish(
            {"label": "Report", "captures": [{"record_id": record_id, "revision": revision}]},
            layout=self.layout,
        )

    def test_captured_version_cannot_be_removed_even_without_immutability_trigger(self):
        self.publish(self.target.record_id, 1)
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier

        with self.fixture.operator_connection() as connection:
            connection.execute("DROP TRIGGER " + identifier(self.fixture.target.root.name + "_d"))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "DELETE FROM "
                    + identifier(self.fixture.target.root.name)
                    + " WHERE version_id=?",
                    (self.target.version_id,),
                )
