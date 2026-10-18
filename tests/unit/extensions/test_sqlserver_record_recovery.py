"""SQL Server receipt and recovery validation with explicit synthetic catalog facts."""

import copy
import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.data_layer.domain_record_fields.layout import compile_record_layout
from branespace.data_layer.domain_record_fields.preparation import (
    COMPILER_ID,
    EVENT_SOURCE,
    LAYOUT_BRANE_TYPE,
    digest,
    layout_facts,
    object_facts,
)
from branespace.data_layer.sqlserver.extensions.record_schema import record_schema_objects
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerRecordRecoveryTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlserver.database import catalog
        from branespace.data_layer.sqlserver.extensions import record_recovery

        self.native, self.native_catalog = record_recovery, catalog
        self.connection = object()
        self.layout = compile_record_layout(PLUGIN, record_declaration())
        self.objects = record_schema_objects(self.layout, declarations=(self.layout,))
        self.facts = layout_facts(self.layout, self.objects)
        self.tables = sorted(obj.name for obj in self.objects if obj.kind == "table")
        self.catalog = {
            key: [{"table_name": name, "fact": key} for name in self.tables]
            for key in (
                "tables",
                "columns",
                "defaults",
                "checks",
                "foreign",
                "indexes",
                "identities",
            )
        }
        self.catalog["programs"] = [
            {"table_name": name, "name": name + "_g", "type": "TR", "definition": "synthetic"}
            for name in self.tables
        ]
        self.manifest = [
            {
                "layout_digest": self.layout.layout_digest,
                "catalog_digest": digest(self.catalog),
                "runtime_user": "runtime_test",
                "tables": self.tables,
                "triggers": [[name, name + "_g"] for name in self.tables],
            }
        ]
        self.native_rows = self.enterContext(patch.object(self.native, "native_rows"))
        self.native_row = self.enterContext(patch.object(self.native, "native_row"))
        self.in_transaction = self.enterContext(
            patch.object(self.native, "in_transaction", return_value=True)
        )
        self.journal = self.native.SchemaCatalog(self.connection, Mock())
        self.journal.events = Mock()
        self.layout_row = {
            "type_key": self.native.type_key(
                PLUGIN, self.layout.declaration.record_type_id, COMPILER_ID
            ),
            "layout_digest": self.layout.layout_digest,
            "declaring_plugin_id": PLUGIN,
            "record_type_id": self.layout.declaration.record_type_id,
            "declaration_digest": self.layout.declaration_digest,
            "compiler_id": COMPILER_ID,
            "root_table": self.layout.root.name,
            "runtime_user": "runtime_test",
            "catalog_digest": digest(self.catalog),
            "layout_brane_id": "fixture.layout",
            "intent_event_id": "fixture.entered",
            "completion_event_id": "fixture.settled",
        }
        self.object_rows = [
            {
                "ordinal": index,
                "object_name": obj["name"],
                "object_kind": obj["kind"],
                "definition_digest": obj["definition_digest"],
            }
            for index, obj in enumerate(object_facts(self.objects))
        ]
        entered = {"brane_id": "fixture.layout", **self.facts, "runtime_user": "runtime_test"}
        self.events = {
            name: SimpleNamespace(
                id=name,
                sequence=sequence,
                actor_id="local.node.operator",
                source=EVENT_SOURCE,
                event_type=EVENT_SOURCE + ".layout_" + phase + ".v1",
                payload=payload,
            )
            for name, sequence, phase, payload in (
                ("fixture.entered", 1, "entered", entered),
                (
                    "fixture.settled",
                    2,
                    "settled",
                    {**entered, "catalog_digest": digest(self.catalog)},
                ),
            )
        }
        self.native_row.return_value = {"id": "fixture.layout", "brane_type": LAYOUT_BRANE_TYPE}
        self.native_rows.return_value = self.object_rows
        self.journal.events.get_event.side_effect = self.events.get

    def test_retained_layout_requires_exact_canonical_facts_and_ordered_events(self):
        self.assertEqual(self.journal.retained_layout(self.layout_row), self.facts)
        self.assertEqual(self.journal.event_ids, set(self.events))
        self.events["fixture.settled"].sequence = 1
        with self.assertRaises(RecordSchemaUnavailable):
            self.journal.retained_layout(self.layout_row)

    def test_layout_cannot_be_read_outside_native_transaction(self):
        self.in_transaction.return_value = False
        with self.assertRaises(RecordSchemaUnavailable):
            self.journal.retained_layout(self.layout_row)
        self.native_rows.assert_not_called()
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.admitted_catalog(self.connection)
        self.native_rows.assert_not_called()

    def test_projection_cannot_substitute_object_runtime_or_compiler(self):
        for key, value in (
            ("runtime_user", "other_runtime"),
            ("compiler_id", "different"),
            ("root_table", self.tables[0] + "_x"),
        ):
            with self.subTest(key=key), self.assertRaises(RecordSchemaUnavailable):
                self.journal.retained_layout(self.layout_row | {key: value})
        self.native_rows.return_value = [
            self.object_rows[0] | {"definition_digest": "sha256:" + "f" * 64},
            *self.object_rows[1:],
        ]
        with self.assertRaises(RecordSchemaUnavailable):
            self.journal.retained_layout(self.layout_row)

    def test_padded_brane_identity_or_type_is_not_admitted_by_sql_text_equality(self):
        for key in ("id", "brane_type"):
            self.native_row.return_value = {"id": "fixture.layout", "brane_type": LAYOUT_BRANE_TYPE}
            self.native_row.return_value[key] += "\x00"
            with self.subTest(key=key), self.assertRaises(RecordSchemaUnavailable):
                self.journal.retained_layout(self.layout_row)

    def test_settlement_requires_catalog_hash_and_event_together(self):
        for key in ("catalog_digest", "completion_event_id"):
            with self.subTest(key=key), self.assertRaises(RecordSchemaUnavailable):
                self.journal.retained_layout(self.layout_row | {key: None})

    def test_wrong_actor_source_or_phase_cannot_settle_layout(self):
        for key, value in (
            ("actor_id", "plugin.runtime"),
            ("source", "other"),
            ("event_type", "other"),
        ):
            original = getattr(self.events["fixture.settled"], key)
            setattr(self.events["fixture.settled"], key, value)
            with self.subTest(key=key), self.assertRaises(RecordSchemaUnavailable):
                self.journal.retained_layout(self.layout_row)
            setattr(self.events["fixture.settled"], key, original)

    def test_catalog_capture_includes_all_native_fields_and_excludes_core_objects(self):
        catalog = copy.deepcopy(self.catalog)
        for key in catalog:
            catalog[key].append({"table_name": "events", "name": "core_guard", "fact": "core"})
        captured = self.native.record_catalog(catalog, object_facts(self.objects))
        self.assertEqual(captured, self.catalog)
        for key in captured:
            changed = copy.deepcopy(captured)
            changed[key][0]["changed"] = True
            self.assertNotEqual(digest(captured), digest(changed))

    def test_missing_extra_or_detached_guard_is_rejected(self):
        missing = copy.deepcopy(self.catalog)
        missing["programs"].pop()
        extra = copy.deepcopy(self.catalog)
        extra["programs"].append(extra["programs"][0] | {"name": self.tables[0] + "_surprise"})
        detached = copy.deepcopy(self.catalog)
        detached["programs"][0]["table_name"] = self.tables[1]
        for catalog in (missing, extra, detached):
            with (
                self.subTest(catalog=catalog is missing),
                self.assertRaises(RecordSchemaUnavailable),
            ):
                self.native.record_catalog(catalog, object_facts(self.objects))

    def test_missing_table_or_all_its_columns_is_rejected(self):
        for key in ("tables", "columns"):
            catalog = copy.deepcopy(self.catalog)
            catalog[key].pop()
            with self.subTest(key=key), self.assertRaises(RecordSchemaUnavailable):
                self.native.record_catalog(catalog, object_facts(self.objects))

    def test_manifest_cannot_hide_core_tables_duplicates_or_unknown_fields(self):
        self.assertEqual(self.native.validate_manifest(self.manifest), self.manifest)
        invalid = [
            [self.manifest[0] | {"tables": ["events"], "triggers": [["events", "events_g"]]}],
            self.manifest * 2,
            [self.manifest[0] | {"extra": True}],
            [self.manifest[0] | {"tables": self.tables * 2}],
            [self.manifest[0] | {"triggers": []}],
            [self.manifest[0] | {"catalog_digest": "not-a-digest"}],
        ]
        for manifest in invalid:
            with (
                self.subTest(manifest=invalid.index(manifest)),
                self.assertRaises(RecordSchemaUnavailable),
            ):
                self.native.validate_manifest(manifest)
        for kwargs in ({"runtime_user": "other"}, {"table_names": []}):
            with self.subTest(kwargs=kwargs), self.assertRaises(RecordSchemaUnavailable):
                self.native.validate_manifest(self.manifest, **kwargs)

    def test_fixed_catalog_removes_only_declared_record_objects(self):
        catalog = copy.deepcopy(self.catalog)
        for key in catalog:
            catalog[key].append({"table_name": "events", "name": "core_guard"})
        catalog["sqlserver_major"] = 17
        catalog["record_fields"] = self.manifest
        fixed = self.native.fixed_catalog(catalog)
        self.assertNotIn("record_fields", fixed)
        self.assertEqual(fixed["sqlserver_major"], 17)
        for key in self.catalog:
            self.assertEqual(fixed[key], [{"table_name": "events", "name": "core_guard"}])

    def test_runtime_grants_are_exact_select_insert_without_delegation_or_column_extras(self):
        self.native_row.return_value = {"id": 7}
        grants = [
            {"grantee_principal_id": 7, "permission_name": permission, "state": "G", "minor_id": 0}
            for permission in ("SELECT", "INSERT")
        ]
        self.native_rows.return_value = grants
        self.native.require_grants(self.connection, self.tables, "runtime_test")
        for change in (
            {"state": "W"},
            {"grantee_principal_id": 8},
            {"minor_id": 1},
            {"permission_name": "DELETE"},
        ):
            self.native_rows.return_value = [grants[0] | change, grants[1]]
            with self.subTest(change=change), self.assertRaises(RecordSchemaUnavailable):
                self.native.require_grants(self.connection, self.tables, "runtime_test")
        self.native_rows.return_value = grants + [grants[0] | {"permission_name": "UPDATE"}]
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.require_grants(self.connection, self.tables, "runtime_test")

    def test_inspection_rejects_unknown_tables_even_if_their_names_look_generated(self):
        known = sorted(self.native_catalog._SUBSTRATE_TABLES)
        forged = "dr_" + "a" * 52
        native = [
            {
                "table_name": name,
                **{
                    key: 0
                    for key in (
                        "is_memory_optimized",
                        "temporal_type",
                        "is_filetable",
                        "is_node",
                        "is_edge",
                    )
                },
            }
            for name in [*known, forged]
        ]
        with patch.object(self.native_catalog, "rows", return_value=native):
            with self.assertRaises(CoreStorageUnavailable):
                self.native_catalog.read_catalog(self.connection)
            with self.assertRaises(CoreStorageUnavailable):
                self.native_catalog.read_catalog(self.connection, record_tables=tuple(self.tables))

    def test_inspection_plan_rejects_invalid_types_duplicates_and_core_names_before_sql(self):
        with patch.object(self.native_catalog, "rows") as read:
            for names in ([self.tables[0]], ([],), ("events",), (self.tables[0],) * 2):
                with self.subTest(names=names), self.assertRaises(CoreStorageUnavailable):
                    self.native_catalog.read_catalog(self.connection, record_tables=names)
            read.assert_not_called()

    def prepare_recovery_fixture(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest

        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (self.layout.declaration,)
        )
        plan = self.native.schema_plan(self.request)
        self.preparation_row = {
            "request_digest": plan.digest,
            "declaring_plugin_id": PLUGIN,
            "plugin_version": "1.0.0",
            "manifest_digest": self.request.manifest_digest,
            "runtime_artifact_revision": None,
            "runtime_user": "runtime_test",
            "preparation_brane_id": "fixture.preparation",
            "intent_event_id": "f26f294c-5266-44a4-af80-4263e20519cc",
            "completion_event_id": "95224940-92bf-420b-bde6-c177adf808a1",
        }
        for phase, key, sequence in (
            ("entered", "intent_event_id", 3),
            ("settled", "completion_event_id", 4),
        ):
            event_id = self.preparation_row[key]
            self.events[event_id] = SimpleNamespace(
                id=event_id,
                sequence=sequence,
                actor_id="local.node.operator",
                source=EVENT_SOURCE,
                event_type=EVENT_SOURCE + ".preparation_" + phase + ".v1",
                payload={
                    "brane_id": "fixture.preparation",
                    **plan.facts,
                    "runtime_user": "runtime_test",
                },
            )
        self.preparations = [self.preparation_row]
        self.extra_events = []
        self.enterContext(
            patch.object(self.native, "SQLServerEventStore", return_value=self.journal.events)
        )

        def select_rows(connection, sql, parameters=None):
            self.assertIs(connection, self.connection)
            if sql.startswith("SELECT * FROM plugin_record_field_layouts"):
                return [self.layout_row]
            if sql.startswith("SELECT * FROM plugin_record_schema_preparations"):
                return self.preparations
            if "FROM plugin_record_preparation_layouts" in sql:
                return [{"layout_digest": self.layout.layout_digest, "ordinal": 0}]
            if sql.startswith("SELECT o.object_name"):
                return [{"object_name": name} for name in self.tables]
            if "FROM plugin_record_field_objects" in sql:
                return self.object_rows
            if sql.startswith("SELECT id FROM events"):
                return [{"id": event_id} for event_id in [*self.events, *self.extra_events]]
            if "FROM sys.database_permissions" in sql:
                return [
                    {
                        "grantee_principal_id": 7,
                        "permission_name": name,
                        "state": "G",
                        "minor_id": 0,
                    }
                    for name in ("SELECT", "INSERT")
                ]
            raise AssertionError(sql)

        def select_row(connection, sql, parameters=None):
            self.assertIs(connection, self.connection)
            if sql.startswith("SELECT DATABASE_PRINCIPAL_ID"):
                return {"id": 7}
            if sql.startswith("SELECT id,brane_type FROM branes"):
                kind = (
                    LAYOUT_BRANE_TYPE
                    if parameters[0] == "fixture.layout"
                    else self.native.PREPARATION_BRANE_TYPE
                )
                return {"id": parameters[0], "brane_type": kind}
            if "FROM plugin_record_schema_preparations" in sql:
                return self.preparation_row
            raise AssertionError(sql)

        self.native_rows.side_effect, self.native_row.side_effect = select_rows, select_row

    def test_recovery_proves_all_layouts_preparations_native_hashes_and_event_closure(self):
        self.prepare_recovery_fixture()
        self.assertEqual(
            self.native.read_record_objects(self.connection, self.catalog), self.manifest
        )
        with patch.object(
            self.native_catalog, "read_catalog", return_value=copy.deepcopy(self.catalog)
        ) as read:
            receipt = self.journal.require_prepared(self.request)
        self.assertEqual(receipt.request_digest, self.request.digest)
        self.assertEqual(receipt.completion_event_id, self.preparation_row["completion_event_id"])
        self.assertEqual(set(read.call_args.kwargs["record_tables"]), set(self.tables))

    def test_unreferenced_layout_or_unrepresented_preparation_event_is_rejected(self):
        self.prepare_recovery_fixture()
        self.preparations = []
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.read_record_objects(self.connection, self.catalog)
        self.preparations = [self.preparation_row]
        self.extra_events = ["unrepresented.event"]
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.read_record_objects(self.connection, self.catalog)

    def test_changed_native_catalog_or_release_coordinate_is_not_recovered(self):
        self.prepare_recovery_fixture()
        changed = copy.deepcopy(self.catalog)
        changed["checks"][0]["definition"] = "weakened"
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.read_record_objects(self.connection, changed)
        self.preparation_row["manifest_digest"] = "sha256:" + "b" * 64
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.read_record_objects(self.connection, self.catalog)

    def test_pending_intent_cannot_adopt_unsettled_native_objects(self):
        self.prepare_recovery_fixture()
        self.events.pop(self.layout_row["completion_event_id"])
        self.events.pop(self.preparation_row["completion_event_id"])
        self.layout_row["catalog_digest"] = self.layout_row["completion_event_id"] = None
        self.preparation_row["completion_event_id"] = None
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.read_record_objects(self.connection, self.catalog)
        absent = {key: [] for key in self.catalog}
        self.assertEqual(self.native.read_record_objects(self.connection, absent), [])

    def test_receipt_key_cannot_use_a_different_returned_event_identity(self):
        self.events["fixture.settled"].id = "different.event"
        with self.assertRaises(RecordSchemaUnavailable):
            self.journal.retained_layout(self.layout_row)
