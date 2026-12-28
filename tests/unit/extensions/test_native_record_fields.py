"""Pure shape/value conformance before native maintenance is wired into activation."""

import unittest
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

    def test_unbounded_native_shapes_reject_without_a_serialized_fallback(self):
        schema = dict(self.declaration.record_schema)
        for shape in ({"type": "string"}, {"type": "array", "items": {"type": "boolean"}}):
            schema["properties"] = dict(self.declaration.record_schema["properties"]) | {
                "unbounded": shape
            }
            with self.assertRaises(RecordLayoutUnsupported):
                compile_record_layout(PLUGIN, replace(self.declaration, record_schema=schema))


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
