"""SQL Server receipt and recovery validation with explicit synthetic catalog facts."""

import copy
import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
from branespace.data_layer.common.domain_record_fields.preparation import (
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
            {
                "table_name": name,
                "name": name + "_g",
                "type": "TR",
                "definition": next(obj.sql for obj in self.objects if obj.name == name + "_g"),
            }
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

    def test_historical_guard_admission_requires_exact_declared_source_and_target(self):
        from branespace.data_layer.sqlserver.database import migrations

        current = migrations.load_migrations()
        position = next(
            index for index, item in enumerate(current) if item.name == self.native.GUARD_REVISION
        )
        source, profile = current[:position], {"catalog_digest": "fixture"}
        route = SimpleNamespace(
            source=source, target=current, declaration=SimpleNamespace(catalog_profile=profile)
        )
        with patch.object(migrations, "forward_recovery_catalog", return_value=route) as declared:
            self.assertFalse(self.native.historical_guard_admission(None, None))
            self.assertFalse(self.native.historical_guard_admission(current, None))
            declared.assert_not_called()
            self.assertTrue(self.native.historical_guard_admission(source, profile))
            declared.assert_called_once_with(migrations.manifest_digest(source))
            for requested, expected in ((source, None), (source, {}), (source[:-1], profile)):
                with (
                    self.subTest(source=requested, profile=expected),
                    self.assertRaises(RecordSchemaUnavailable),
                ):
                    self.native.historical_guard_admission(requested, expected)
            route.target = source
            with self.assertRaises(RecordSchemaUnavailable):
                self.native.historical_guard_admission(source, profile)
        with self.assertRaises(CoreStorageUnavailable):
            self.native.historical_guard_admission(source, profile)

    def test_guard_revision_proves_exact_successor_without_changing_receipt_facts(self):
        from branespace.data_layer.sqlserver.extensions.record_schema import (
            historical_guard_objects,
        )

        old = historical_guard_objects(self.objects)
        current, changed = self.native.guard_receipt_catalog(
            self.catalog, object_facts(self.objects)
        )
        self.assertEqual(current, self.catalog)
        self.assertFalse(changed)
        historical, changed = self.native.guard_receipt_catalog(self.catalog, object_facts(old))
        self.assertTrue(changed)
        self.assertNotEqual(digest(historical), digest(self.catalog))
        self.assertTrue(
            all("XACT_ABORT OFF" in row["definition"] for row in historical["programs"])
        )
        self.assertTrue(
            all("XACT_ABORT ON" in row["definition"] for row in self.catalog["programs"])
        )
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.guard_receipt_catalog(historical, object_facts(old))
        checked, changed = self.native.guard_receipt_catalog(
            historical, object_facts(old), before_revision=True
        )
        self.assertEqual(checked, historical)
        self.assertFalse(changed)
        for substitute in ("ALTER TRIGGER", "CREATE OR ALTER TRIGGER", "CREATE TRIGGER "):
            bad = copy.deepcopy(self.catalog)
            bad["programs"][0]["definition"] = bad["programs"][0]["definition"].replace(
                "CREATE TRIGGER", substitute, 1
            )
            with self.assertRaises(RecordSchemaUnavailable):
                self.native.guard_receipt_catalog(bad, object_facts(old))
        bad = copy.deepcopy(self.catalog)
        bad["programs"][0]["definition"] += " "
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.guard_receipt_catalog(bad, object_facts(old))

    def test_mixed_guard_plans_preserve_each_canonical_layout_revision(self):
        from branespace.data_layer.sqlserver.extensions.record_schema import (
            historical_guard_objects,
            schema_plan,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest

        request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (record_declaration(), record_declaration("target")),
        )
        current = schema_plan(request)
        old = historical_guard_objects(current.objects[0])
        self.native_row.side_effect = [{"completion_event_id": "settled"}, None]
        with (
            patch.object(
                self.journal, "retained_layout", return_value=layout_facts(current.layouts[0], old)
            ),
            patch.object(self.native, "require_guard_revision") as admitted,
        ):
            selected = self.journal.plan(request)
        self.assertEqual(selected.objects, (old, current.objects[1]))
        self.assertEqual(selected.layouts, current.layouts)
        self.assertNotEqual(selected.digest, current.digest)
        admitted.assert_called_once_with(self.connection)
        self.native_row.side_effect = [{"completion_event_id": None}, None]
        with (
            patch.object(
                self.journal, "retained_layout", return_value=layout_facts(current.layouts[0], old)
            ),
            patch.object(self.native, "require_guard_revision") as admitted,
            self.assertRaises(RecordSchemaUnavailable),
        ):
            self.journal.plan(request)
        admitted.assert_not_called()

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
            if "FROM plugin_record_field_layouts" in sql:
                return self.layout_row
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


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerPreparedArchiveDestinationTests(unittest.TestCase):
    def test_workspace_backup_retains_original_operator_and_exact_snapshot_coordinate(self):
        from dataclasses import replace

        from branespace.data_layer.sqlserver.database.connection import SQLServerDestination
        from branespace.data_layer.sqlserver.runtime.archive import _backup_destination
        from branespace.data_layer.sqlserver.runtime.privileges import recovery_database

        operator = SQLServerDestination(
            "localhost", 1433, "fixture_core", "dbo", "fixture_owner", lambda: "unused"
        )
        workspace = recovery_database(operator.database)
        snapshot = replace(operator, database=workspace)
        self.assertEqual(_backup_destination(operator, None, None), (operator, operator.database))
        actual, database = _backup_destination(snapshot, workspace, operator)
        self.assertIs(actual, operator)
        self.assertEqual(database, workspace)
        for altered in (
            replace(snapshot, database=operator.database),
            replace(snapshot, host="different"),
            replace(snapshot, port=1434),
            replace(snapshot, user="different"),
            replace(snapshot, password=lambda: "unused"),
            replace(snapshot, tls_server_name="different"),
        ):
            with (
                self.subTest(destination=altered.database),
                self.assertRaises(CoreStorageUnavailable),
            ):
                _backup_destination(altered, workspace, operator)
        for database in (None, operator.database, recovery_database(workspace)):
            with self.subTest(database=database), self.assertRaises(CoreStorageUnavailable):
                _backup_destination(snapshot, database, operator)


class SQLServerGuardRevisionInventoryTests(unittest.TestCase):
    def test_guard_revision_roster_is_exact_trusted_predecessor_not_current_schema(self):
        import re

        from branespace.data_layer.sqlserver.database.migrations import load_migrations
        from branespace.data_layer.sqlserver.extensions.record_schema import (
            GUARD_REVISION,
            GUARD_REVISION_TABLES,
        )

        migrations = load_migrations()
        index = next(i for i, item in enumerate(migrations) if item.name == GUARD_REVISION)
        predecessor = migrations[:index]
        self.assertFalse(any(re.search(r"^DROP TABLE", item.source, re.M) for item in predecessor))
        expected = {
            match.group(1)
            for item in predecessor
            for match in re.finditer(r"^CREATE TABLE ([a-z][a-z0-9_]*)\s*\(", item.source, re.M)
        }
        self.assertEqual(
            GUARD_REVISION_TABLES,
            expected | {"core_initialization_intent", "core_schema_migrations"},
        )
        self.assertIn("relevance_message_vectors", GUARD_REVISION_TABLES)
        self.assertNotIn("relevance_vector_artifacts", GUARD_REVISION_TABLES)
        self.assertNotIn("scheduled_current_events", GUARD_REVISION_TABLES)
        from branespace.data_layer.sqlserver.database.catalog import migration_functions
        from branespace.data_layer.sqlserver.extensions.record_schema import (
            GUARD_REVISION_FUNCTIONS,
        )

        self.assertEqual(migration_functions(predecessor), GUARD_REVISION_FUNCTIONS)
        self.assertNotIn("core_context_operation_coordinate", GUARD_REVISION_FUNCTIONS)
        self.assertEqual(migration_functions(migrations), migration_functions(None))


class SQLServerRestorePublicationOrderTests(unittest.TestCase):
    def exercise(self, *, changed=False, lost_commit=False):
        from contextlib import contextmanager
        from types import SimpleNamespace

        from branespace.data_layer.sqlserver.runtime import archive, restoration
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        events = []
        source, target, old_history, new_history = object(), object(), object(), object()
        fingerprint, connection, transition, scope = object(), object(), object(), object()
        revision = SimpleNamespace(identity=SimpleNamespace(store_id="store"))
        lease = object.__new__(restoration.SQLServerPersonalRestoreLease)
        lease._connection, lease._source_revision = connection, source
        lease._transition, lease._confirmed = transition, fingerprint
        lease._candidate_history, lease._unknown = old_history, False
        lease._namespace = SimpleNamespace(
            _revision=revision, _selection=lambda *args: events.append("selection")
        )
        lease._require_open = lambda: events.append("lease")

        @contextmanager
        def snapshot(history, *, revision):
            self.assertIs(history, old_history)
            self.assertIs(revision, source)
            events.append("fingerprint")
            yield SimpleNamespace(fingerprint=lambda: target if changed else fingerprint)

        lease.snapshot = snapshot

        @contextmanager
        def transaction():
            events.append("writer")
            yield scope
            events.append("commit")
            if lost_commit:
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        transactions = SimpleNamespace(transaction=transaction)

        def publish(value, *, scope):
            self.assertIs(value, transition)
            events.append("transition_and_schema")
            return new_history

        def session(actual, store, **kwargs):
            self.assertIs(actual, connection)
            self.assertIs(kwargs["expected_revision"], revision)
            self.assertIs(kwargs["expected_history"], new_history)
            self.assertIs(kwargs["transactions"], transactions)
            self.assertIn("transition_and_schema", events)
            events.append("ordinary_session")
            return SimpleNamespace(
                transactions=transactions,
                require_participants=lambda scope: events.append("participants"),
            )

        with (
            patch.object(
                archive,
                "finish_native_restoration",
                side_effect=lambda c: events.append("connectivity"),
            ),
            patch.object(restoration, "SQLServerUnitOfWork", return_value=transactions),
            patch.object(
                restoration,
                "SQLServerHistoryStore",
                return_value=SimpleNamespace(
                    current=lambda **kwargs: old_history,
                    publish=publish,
                ),
            ),
            patch.object(restoration, "SQLServerConversationSession", side_effect=session),
            patch.object(
                restoration,
                "publish_exclusions",
                side_effect=lambda *a, **k: events.append("exclusions"),
            ),
        ):
            if changed:
                with self.assertRaises(CoreStorageUnavailable):
                    lease.publish_history(transition, object())
                self.assertNotIn("writer", events)
                self.assertNotIn("transition_and_schema", events)
            elif lost_commit:
                with self.assertRaises(TransactionCommitOutcomeUnknownError):
                    lease.publish_history(transition, object())
                self.assertTrue(lease._unknown)
                self.assertIs(lease._candidate_history, old_history)
                self.assertEqual(events.count("transition_and_schema"), 1)
            else:
                self.assertIs(lease.publish_history(transition, object()), new_history)
                self.assertLess(events.index("fingerprint"), events.index("writer"))
                self.assertLess(
                    events.index("transition_and_schema"), events.index("ordinary_session")
                )
                self.assertLess(events.index("participants"), events.index("commit"))
                self.assertIs(lease._candidate_history, new_history)

    def test_operator_transition_settles_schema_before_ordinary_participants(self):
        self.exercise()

    def test_changed_replacement_cannot_begin_transition(self):
        self.exercise(changed=True)

    def test_lost_commit_acknowledgement_remains_unknown_without_replay(self):
        self.exercise(lost_commit=True)
