"""Pure shape/value conformance before native maintenance is wired into activation."""

import re
import unittest
from contextlib import closing
from dataclasses import replace

from branespace.data_layer.common.domain_record_fields.layout import (
    RecordFieldsIntegrityError,
    RecordLayoutUnsupported,
    compile_record_layout,
)
from branespace.data_layer.common.domain_record_fields.rows import (
    FieldRow,
    content_identity,
    decompose_record,
    reconstruct_record,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordReferenceDeclaration,
    DomainRecordTypeDeclaration,
)

PLUGIN = "fixture.business"


def record_declaration(name="entry", *, reference=False):
    prefix = "fixture." + name
    scalar = {"type": "string", "maxLength": 8}
    properties = {
        "label": {"type": "string", "minLength": 1, "maxLength": 80},
        "text": scalar,
        "count": {"type": "integer", "minimum": 0, "maximum": 2**63 - 1},
        "enabled": {"type": "boolean"},
        "nothing": {"type": "null"},
        "tags": {"type": "array", "maxItems": 4, "items": scalar},
        "detail": {
            "type": "object",
            "additionalProperties": False,
            "required": [],
            "properties": {"note": scalar},
        },
        "lines": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["value"],
                "properties": {
                    "value": {"type": "integer"},
                    "labels": {"type": "array", "maxItems": 3, "items": scalar},
                },
            },
        },
    }
    references = ()
    if reference:
        properties["target"] = {"type": "string", "minLength": 36, "maxLength": 36}
        references = (
            DomainRecordReferenceDeclaration("target", "fixture.target.v1", prefix + ".points_to"),
        )
    return DomainRecordTypeDeclaration(
        record_type_id=prefix + ".v1",
        stable_brane_type=prefix,
        version_brane_type=prefix + ".version",
        has_version_relation_type=prefix + ".has_version",
        version_content_relation_type=prefix + ".has_content",
        created_event_type=prefix + ".created",
        replaced_event_type=prefix + ".replaced",
        tombstoned_event_type=prefix + ".tombstoned",
        record_schema_id=prefix + ".schema.v1",
        record_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": ["label"],
        },
        display=DomainRecordDisplayDeclaration("/label", ()),
        semantic_fields=(),
        record_references=references,
    )


def sample_document():
    return {
        "label": "Sample",
        "text": "\x00😀ž",
        "count": 2**60 + 1,
        "enabled": False,
        "nothing": None,
        "tags": ["", "x", "x"],
        "detail": {},
        "lines": [{"value": 8, "labels": []}, {"value": 9, "labels": ["z"]}],
    }


class RecordPreparationEvidenceTests(unittest.TestCase):
    def test_complete_native_states_are_reused_only_for_the_same_layouts_principal_and_phase(self):
        from unittest.mock import Mock

        from branespace.data_layer.common.domain_record_fields.preparation import (
            retained_native_states,
        )

        inspect = Mock(return_value=[["table", "complete", True, "complete", True]])
        verified = {}

        def read(digest, principal="runtime", complete=True, *, evidence=verified):
            facts = {"layouts": [{"layout_digest": "layout", "definition_digest": digest}]}
            return retained_native_states(
                object(), facts, principal, complete, inspect=inspect, verified=evidence
            )

        read("first")[0].clear()
        self.assertEqual(read("first"), inspect.return_value)
        self.assertEqual(inspect.call_count, 1)
        read("other")
        read("first", principal="other")
        read("first", complete=False)
        read("first", evidence={})
        self.assertEqual(inspect.call_count, 5)

    def test_invalid_layout_step_never_reads_unrelated_events(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.data_layer.common.domain_record_fields.preparation import (
            layout_step_evidence,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        table, trigger = SimpleNamespace(kind="table"), SimpleNamespace(kind="trigger")
        row = dict(ordinal=0, step="object", intent_event_id="enter", completion_event_id=None)
        store = Mock()
        for corrupt in (
            [row, row],
            [{**row, "ordinal": -1}],
            [{**row, "ordinal": 2}],
            [{**row, "step": "unexpected"}],
            [{**row, "ordinal": 1, "step": "grant"}],
        ):
            with self.subTest(rows=corrupt), self.assertRaises(RecordSchemaUnavailable):
                layout_step_evidence(corrupt, (table, trigger), store)
        store.get_events.assert_not_called()


class NativeRecordFieldLayoutTests(unittest.TestCase):
    def setUp(self):
        self.declaration = record_declaration()
        self.layout = compile_record_layout(PLUGIN, self.declaration)

    def read(self, document, fields=None):
        return reconstruct_record(
            self.layout,
            fields or decompose_record(self.layout, document),
            expected_content_identity=content_identity(self.layout, document),
        )

    def test_round_trip_preserves_empty_absent_null_nested_order_and_exact_numbers(self):
        for document in (
            sample_document(),
            {"label": "Bare"},
            {"label": "Empty", "text": "", "tags": [], "detail": {}},
        ):
            self.assertEqual(dict(self.read(document)), document)
        self.assertEqual(dict(self.read(sample_document()))["count"], 2**60 + 1)

    def test_native_names_are_bounded_stable_and_do_not_use_plugin_field_names(self):
        self.assertEqual(self.layout, compile_record_layout(PLUGIN, self.declaration))
        self.assertTrue(
            all(re.fullmatch(r"dr_[a-z2-7]{52}", table.name) for table in self.layout.tables)
        )
        other = compile_record_layout("another.owner", self.declaration)
        self.assertNotEqual(other.root.name, self.layout.root.name)
        changed = compile_record_layout(
            PLUGIN, replace(self.declaration, semantic_fields=("/label",))
        )
        self.assertNotEqual(changed.root.name, self.layout.root.name)
        self.assertTrue(
            all(
                table.parent is None or table.parent in {t.name for t in self.layout.tables}
                for table in self.layout.tables
            )
        )

    def test_missing_extra_duplicate_or_substituted_rows_cannot_decode(self):
        doc = sample_document()
        fields = decompose_record(self.layout, doc)
        cases = (
            replace(fields, rows=fields.rows[:-1]),
            replace(fields, rows=fields.rows + (fields.rows[-1],)),
            replace(fields, rows=fields.rows + (replace(fields.rows[-1], positions=(99, 99)),)),
            replace(fields, rows=(FieldRow("arbitrary_table", (), ()), *fields.rows)),
            replace(fields, layout_digest="sha256:" + "f" * 64),
        )
        for case in cases:
            with (
                self.subTest(case=cases.index(case)),
                self.assertRaises(RecordFieldsIntegrityError),
            ):
                self.read(doc, case)

    def test_valid_but_changed_fields_fail_the_exact_content_digest(self):
        original = {"label": "Original"}
        changed = decompose_record(self.layout, {"label": "Changed"})
        with self.assertRaisesRegex(RecordFieldsIntegrityError, "identity differs"):
            self.read(original, changed)

    def test_unbounded_native_shapes_reject_without_a_serialized_fallback(self):
        schema = dict(self.declaration.record_schema)
        for shape in ({"type": "string"}, {"type": "array", "items": {"type": "boolean"}}):
            schema["properties"] = dict(self.declaration.record_schema["properties"]) | {
                "unbounded": shape
            }
            with self.assertRaises(RecordLayoutUnsupported):
                compile_record_layout(PLUGIN, replace(self.declaration, record_schema=schema))

    def test_declared_reference_is_explicit_and_field_names_infer_no_relationships(self):
        self.assertEqual(self.layout.references, ())
        layout = compile_record_layout(PLUGIN, record_declaration(reference=True))
        self.assertEqual(layout.references[0].target_record_type_id, "fixture.target.v1")
        self.assertEqual(
            layout.references[0].column,
            next(field.column for field in layout.root.fields if field.name == "target"),
        )

    def test_native_text_length_preserves_unicode_and_counts_embedded_nul(self):
        import sqlite3

        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import (
            unicode_length_sql,
        )

        with closing(sqlite3.connect(":memory:")) as connection:
            samples = ["", "😀馬ž", "\x00", "\x10\x00\x01", "literal\\u0000"]
            samples += [
                chr(i) + "\x00😀" + chr(j)
                for i in (0, 1, 15, 16, 31, 127)
                for j in (0, 16, 127, 128)
            ]
            for sample in samples:
                measured = connection.execute(
                    "SELECT " + unicode_length_sql("?"), (sample,)
                ).fetchone()[0]
                self.assertEqual(measured, len(sample))

    def test_property_names_and_constants_cannot_become_sql_identifiers_or_code(self):
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import (
            record_schema_objects,
        )
        from branespace.data_layer.sqlite.transactions.change_tracking import trigger_name

        malicious = "x'); DROP TABLE branes; --"
        schema = dict(self.declaration.record_schema)
        schema["properties"] = dict(schema["properties"]) | {
            malicious: {"type": "string", "const": malicious + "\x00"}
        }
        layout = compile_record_layout(PLUGIN, replace(self.declaration, record_schema=schema))
        objects = record_schema_objects(layout, declarations=(layout,))
        self.assertTrue(objects)
        clock_names = {
            trigger_name(table, operation)
            for table in (layout.root.name + "_id", *(item.name for item in layout.tables))
            for operation in ("INSERT", "UPDATE", "DELETE")
        }
        for obj in objects:
            self.assertNotIn(malicious, obj.sql)
            if obj.name not in clock_names:
                self.assertRegex(obj.name, r"^dr_[a-z2-7]{52}(?:_id)?(?:_[gud])?$")
            else:
                self.assertEqual(obj.kind, "trigger")


class PostgreSQLScalarEncodingTests(unittest.TestCase):
    def test_reversible_scalar_encoding_preserves_every_escape_and_unicode(self):
        from branespace.data_layer.postgresql.extensions.record_schema import (
            decode_text,
            encode_text,
        )

        for value in ("", "\x00", "\\0", "\\", "a\x00😀ž\\0", "quote'and\"semicolon;"):
            with self.subTest(value=repr(value)):
                encoded = encode_text(value)
                self.assertNotIn("\x00", encoded)
                self.assertEqual(decode_text(encoded), value)

    def test_noncanonical_scalar_escapes_are_not_silently_reinterpreted(self):
        from branespace.data_layer.postgresql.extensions.record_schema import decode_text

        for value in ("\\", "bad\\x", "bad\\9"):
            with self.subTest(value=value), self.assertRaises(RecordLayoutUnsupported):
                decode_text(value)


class OracleRecordDefinitionTests(unittest.TestCase):
    def test_explicit_resume_requires_a_single_step_owned_by_the_selected_release(self):
        from branespace.data_layer.common.domain_record_fields.preparation import (
            missing_step_for_resume,
        )
        from branespace.data_layer.oracle.extensions.record_schema import (
            preparation_facts,
            schema_plan,
        )
        from branespace.kernel.domain.domain_records.storage import (
            RecordSchemaRequest,
            RecordSchemaUnavailable,
        )

        plan = schema_plan(
            RecordSchemaRequest(
                PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
            )
        )
        facts = preparation_facts(plan)
        first, second = (obj.name for obj in plan.objects[0][:2])
        entered = [first, "entered", False, "absent", False]
        selected = {"request": facts, "states": [entered]}
        self.assertEqual(missing_step_for_resume(plan, facts, [selected]), (first, "object"))
        verified = {**selected, "states": [[first, "entered", True, "absent", False]]}
        self.assertIsNone(missing_step_for_resume(plan, facts, [verified]))
        foreign = {**selected, "request": {**facts, "plugin_version": "2.0.0"}}
        second_entered = [second, "complete", True, "entered", False]
        with self.assertRaises(RecordSchemaUnavailable):
            missing_step_for_resume(plan, facts, [foreign])
        with self.assertRaises(RecordSchemaUnavailable):
            missing_step_for_resume(plan, facts, [selected, foreign])
        for observed in (False, True):
            second_entered[-1] = observed
            with (
                self.subTest(other_effect_present=observed),
                self.assertRaises(RecordSchemaUnavailable),
            ):
                missing_step_for_resume(
                    plan, facts, [{**selected, "states": [entered, second_entered]}]
                )

    def test_inert_recovery_reconstructs_the_exact_closed_declaration(self):
        from branespace.data_layer.oracle.extensions.record_schema import (
            plan_from_facts,
            preparation_facts,
            schema_plan,
        )
        from branespace.kernel.domain.domain_records.storage import (
            RecordSchemaRequest,
            RecordSchemaUnavailable,
        )

        request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (record_declaration(reference=True), record_declaration("target")),
        )
        plan = schema_plan(request)
        facts = preparation_facts(plan)
        restored = plan_from_facts(facts)
        self.assertEqual(restored, plan)
        self.assertEqual(restored.digest, plan.digest)
        import copy

        changed = copy.deepcopy(facts)
        changed["native_declarations"][0]["record_schema"]["properties"]["count"]["maximum"] = 100
        self.assertNotEqual(plan_from_facts(changed).digest, plan.digest)
        changed["native_declarations"][0]["arbitrary_sql"] = "DROP TABLE branes"
        with self.assertRaises(RecordSchemaUnavailable):
            plan_from_facts(changed)

    def test_oracle_names_and_constants_cannot_supply_executable_sql(self):
        from branespace.data_layer.oracle.extensions.record_schema import (
            identifier,
            record_schema_objects,
        )

        malicious = "x'); DROP TABLE branes; --"
        declaration = record_declaration()
        schema = dict(declaration.record_schema)
        schema["properties"] = dict(schema["properties"]) | {
            malicious: {"type": "string", "const": malicious + "\\x00"}
        }
        layout = compile_record_layout(PLUGIN, replace(declaration, record_schema=schema))
        objects = record_schema_objects(layout, declarations=(layout,))
        for obj in objects:
            self.assertNotIn(malicious, obj.sql)
            self.assertRegex(obj.name, r"^DR_[A-Z2-7]{52}(?:_ID)?(?:_G)?$")
        for name in ("A;DROP TABLE BRANES", 'A"', "A.B", "A" * 129):
            with self.assertRaises(RecordLayoutUnsupported):
                identifier(name)

    def test_oracle_recovery_requires_every_declared_table_and_closed_effect_states(self):
        import copy

        from branespace.data_layer.oracle.database.catalog import validate_native_manifest
        from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
        from branespace.data_layer.oracle.extensions.record_recovery import validate_manifest
        from branespace.data_layer.oracle.extensions.record_schema import (
            preparation_facts,
            schema_plan,
        )
        from branespace.kernel.domain.domain_records.storage import (
            RecordSchemaRequest,
            RecordSchemaUnavailable,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        plan = schema_plan(
            RecordSchemaRequest(
                PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
            )
        )
        objects = [obj for group in plan.objects for obj in group]
        manifest = [
            {
                "request": preparation_facts(plan),
                "runtime_user": "BRANE_RUNTIME",
                "complete": True,
                "states": sorted(
                    [
                        obj.name,
                        "complete",
                        True,
                        "complete" if obj.kind == "table" else "absent",
                        obj.kind == "table",
                    ]
                    for obj in objects
                ),
            }
        ]
        tables = sorted(_SUBSTRATE_TABLES | {obj.name for obj in objects if obj.kind == "table"})
        validate_native_manifest([], table_names=tables, record_fields=manifest)
        generated = next(obj.name for obj in objects if obj.kind == "table")
        for changed in (
            [name for name in tables if name != generated],
            tables + [generated],
            tables + ["UNADMITTED"],
        ):
            with self.subTest(tables=changed), self.assertRaises(CoreStorageUnavailable):
                validate_native_manifest([], table_names=changed, record_fields=manifest)
        for field, value in ((1, "absent"), (2, False), (3, "entered"), (4, False)):
            changed = copy.deepcopy(manifest)
            state = next(item for item in changed[0]["states"] if item[0] == generated)
            state[field] = value
            with self.subTest(field=field), self.assertRaises(RecordSchemaUnavailable):
                validate_manifest(changed)
        changed = copy.deepcopy(manifest)
        changed[0]["arbitrary_sql"] = "DROP TABLE branes"
        with self.assertRaises(RecordSchemaUnavailable):
            validate_manifest(changed)
        with self.assertRaises(RecordSchemaUnavailable):
            validate_manifest(manifest, runtime_user="ANOTHER_RUNTIME")
        changed = copy.deepcopy(manifest)
        changed[0]["complete"] = False
        for state in changed[0]["states"]:
            state[1:] = ["entered", False, "absent", False]
        self.assertEqual(validate_manifest(changed), changed)


class MySQLRecordDefinitionTests(unittest.TestCase):
    def test_logical_names_in_two_plugins_have_distinct_bounded_native_identifiers(self):
        from branespace.data_layer.mysql.extensions.record_schema import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest

        names = []
        for plugin in ("fixture.alpha", "fixture.beta"):
            plan = schema_plan(
                RecordSchemaRequest(
                    plugin, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
                )
            )
            for group in plan.objects:
                for obj in group:
                    self.assertLessEqual(len(obj.name), 64)
                    self.assertRegex(obj.name, r"^dr_[a-z2-7]{52}(?:_id)?(?:_ins|_upd|_del)?$")
                    names.append(obj.name)
        self.assertEqual(len(names), len(set(names)))

    def test_recovery_is_closed_and_declaration_text_cannot_become_sql(self):
        import copy

        from branespace.data_layer.mysql.extensions.record_schema import (
            identifier,
            plan_from_facts,
            preparation_facts,
            schema_plan,
        )
        from branespace.kernel.domain.domain_records.storage import (
            RecordSchemaRequest,
            RecordSchemaUnavailable,
        )

        malicious = "x'); DROP TABLE branes; --"
        declaration = record_declaration()
        schema = dict(declaration.record_schema)
        schema["properties"] = dict(schema["properties"]) | {
            malicious: {"type": "string", "const": malicious + "\x00😀"}
        }
        request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (replace(declaration, record_schema=schema),),
        )
        plan = schema_plan(request)
        facts = preparation_facts(plan)
        self.assertEqual(plan_from_facts(facts), plan)
        for obj in plan.objects[0]:
            self.assertNotIn(malicious, obj.sql)
        for invalid in ("a;DROP TABLE branes", "a`", "a.b", "a" * 65):
            with self.subTest(identifier=invalid), self.assertRaises(RecordLayoutUnsupported):
                identifier(invalid)
        changed = copy.deepcopy(facts)
        changed["native_declarations"][0]["record_schema"]["properties"]["count"]["maximum"] = 100
        self.assertNotEqual(plan_from_facts(changed).digest, plan.digest)
        changed["native_declarations"][0]["arbitrary_sql"] = "DROP TABLE branes"
        with self.assertRaises(RecordSchemaUnavailable):
            plan_from_facts(changed)


class SQLServerRecordDefinitionTests(unittest.TestCase):
    def test_names_are_owner_scoped_and_declaration_text_cannot_become_sql(self):
        from branespace.data_layer.sqlserver.extensions.record_schema import (
            identifier,
            record_schema_objects,
        )

        malicious = "x'); DROP TABLE branes; --"
        declaration = record_declaration()
        schema = dict(declaration.record_schema)
        schema["properties"] = dict(schema["properties"]) | {
            malicious: {"type": "string", "const": malicious + "\x00😀"}
        }
        names = []
        for plugin in ("fixture.alpha", "fixture.beta"):
            layout = compile_record_layout(plugin, replace(declaration, record_schema=schema))
            objects = record_schema_objects(layout, declarations=(layout,))
            names.append({obj.name for obj in objects})
            for obj in objects:
                self.assertNotIn(malicious, obj.sql)
                self.assertRegex(obj.name, r"^dr_[a-z2-7]{52}(?:_id)?(?:_g)?$")
                self.assertIn("[__core__].", obj.sql)
        self.assertTrue(names[0].isdisjoint(names[1]))
        for value in ("a]; DROP TABLE branes", "a.b", "a" * 129, "", None):
            with self.subTest(value=value), self.assertRaises(RecordLayoutUnsupported):
                identifier(value)

    def test_schema_plan_is_inert_deterministic_and_binds_every_native_object(self):
        from branespace.data_layer.sqlserver.extensions.record_schema import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest

        request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (record_declaration(reference=True), record_declaration("target")),
        )
        plan = schema_plan(request)
        self.assertEqual(plan, schema_plan(request))
        self.assertEqual(plan.digest, schema_plan(request).digest)
        names = [obj.name for objects in plan.objects for obj in objects]
        self.assertEqual(len(names), len(set(names)))
        self.assertNotEqual(
            plan.digest,
            schema_plan(replace(request, plugin_id="another.owner")).digest,
        )
