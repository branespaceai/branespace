from __future__ import annotations

import os
import unittest
from contextlib import closing
from dataclasses import replace

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SQLiteRecordSchemaPreparationTests(unittest.TestCase):
    """Real selected storage, exclusive host custody and activation receipt checks."""

    def setUp(self):
        import json
        import tempfile
        from pathlib import Path

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.extensions.management.lifecycle.commands import (
            enable_plugin,
            install_plugin,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.catalog import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.extensions.plugins import PluginManifest
        from branespace.kernel.services.extensions.plugins.activation import (
            manifest_contract_digest,
        )
        from tests.integration.domain_records import test_domain_record_commands as fixture
        from tests.support.plugins.lifecycle import initialized_home

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = initialized_home(root)
        self.sources = root / "catalog"
        fixture._write_plugin(self.sources)
        manifest = PluginManifest.from_mapping(
            json.loads((self.sources / "catalog_item" / "plugin.json").read_text())
        )
        self.plugin_id = manifest.id
        self.request = RecordSchemaRequest(
            manifest.id,
            manifest.version,
            manifest_contract_digest(manifest),
            None,
            manifest.domain_record_types,
        )
        self.plan = schema_plan(self.request)
        self.selected = self.enterContext(select_core_storage(self.home))
        self.storage = self.selected.conversation_storage()
        install_plugin(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin="local.cli",
        )
        enable_plugin(home=self.home, plugin_id=self.plugin_id, command_origin="local.cli")

    def prepare(self):
        from branespace.app.services.extensions.management.lifecycle.record_preparation import (
            prepare_record_schema_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        with personal_storage_maintenance(self.home) as custody:
            return prepare_record_schema_under_maintenance(
                home=self.home,
                plugin_id=self.plugin_id,
                plugin_source_roots=(self.sources,),
                custody=custody,
            )

    def activate(self):
        from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin

        return activate_plugin(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin="local.cli",
            storage_provider=self.storage,
        )

    def catalog_count(self):
        # Inspect the fixture even while incomplete schema work blocks runtime access.
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            names = tuple(obj.name for objects in self.plan.objects for obj in objects)
            return connection.execute(
                "SELECT COUNT(*) FROM sqlite_schema WHERE name IN ("
                + ",".join("?" for _ in names)
                + ")",
                names,
            ).fetchone()[0]

    def test_lost_acknowledgement_reconciles_without_replaying_ddl(self):
        from unittest.mock import patch

        from branespace.data_layer.sqlite.extensions.domain_records.preparation import (
            SQLiteRecordSchemaMaintenance,
        )

        original = SQLiteRecordSchemaMaintenance.prepare

        def lose_reply(port, request, *, expected_inputs):
            original(port, request, expected_inputs=expected_inputs)
            raise RuntimeError("fixture-lost-acknowledgement")

        with (
            patch.object(SQLiteRecordSchemaMaintenance, "prepare", lose_reply),
            self.assertRaisesRegex(RuntimeError, "fixture-lost-acknowledgement"),
        ):
            self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = len(session.events.list_events())
        self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events()), before)

    def test_restart_rejects_changed_native_schema_before_loading_plugin_code(self):
        from unittest.mock import patch

        from branespace.app.services.extensions.runtime.loading.runtime_loading import (
            load_plugin_runtime_providers,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError

        self.prepare()
        self.assertTrue(self.activate().activated)
        trigger = next(obj for obj in self.plan.objects[0] if obj.kind == "trigger")
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute("DROP TRIGGER " + identifier(trigger.name))
        with (
            patch(
                "branespace.app.services.extensions.runtime.loading.runtime_loading.load_runtime_contribution",
                side_effect=AssertionError("Plugin code must not load"),
            ),
            self.assertRaisesRegex(PluginConfigurationStorageError, "verified preparation"),
        ):
            load_plugin_runtime_providers(
                home=self.home, plugin_source_roots=(self.sources,), storage_provider=self.storage
            )


class PostgreSQLRecordPreparationTests(PostgreSQLRestoreFixture):
    def setUp(self):
        from branespace.data_layer.postgresql.extensions.record_schema import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        super().setUp()
        self.request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (record_declaration(reference=True), record_declaration("target")),
        )
        self.plan = schema_plan(self.request)

    def prepare(self, *, repair=False):
        if not repair:
            self.namespace.drain()
        with self.namespace.maintenance(repair=repair) as custody:
            return custody.prepare_record_schema(self.request)

    def test_exact_receipt_is_reused_and_runtime_cannot_edit_schema_or_journal(self):
        from psycopg import errors

        from branespace.data_layer.postgresql.database.connection import open_connection

        first = self.prepare()
        self.assertEqual(self.prepare(), first)
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            custody.grant_runtime_access(self.runtime)
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(self.request), first)
        table = self.plan.layouts[0].root.name
        for statement in (
            "UPDATE plugin_record_field_layouts SET catalog_digest='changed'",
            "DELETE FROM plugin_record_schema_preparations",
            f'ALTER TABLE "{table}" ADD COLUMN forbidden TEXT',
            f'DELETE FROM "{table}"',
        ):
            with (
                self.subTest(statement=statement),
                open_connection(self.runtime) as connection,
                self.assertRaises(errors.InsufficientPrivilege),
            ):
                connection.execute(statement)

    def test_new_plugin_release_reuses_fields_but_cannot_reinterpret_the_record_type(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
        from tests.unit.extensions.test_native_record_fields import record_declaration

        first = self.prepare()
        self.request = replace(
            self.request, plugin_version="1.0.1", manifest_digest="sha256:" + "b" * 64
        )
        self.assertNotEqual(self.prepare(), first)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM plugin_record_field_layouts"
                ).fetchone()["n"],
                2,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM plugin_record_schema_preparations"
                ).fetchone()["n"],
                2,
            )
        self.request = replace(
            self.request, declarations=(record_declaration(), record_declaration("target"))
        )
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()

    def test_native_barrier_excludes_an_already_admitted_runtime_session(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with (
            self.provider().session(readonly=True) as session,
            service.admission(session),
            session.read_snapshot(),
        ):
            self.namespace.drain()
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("record DDL overlapped an admitted runtime reader")

    def test_changed_native_trigger_cannot_pass_an_old_receipt(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.extensions.record_recovery import SchemaCatalog
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        self.prepare()
        table = self.plan.layouts[0].root.name
        with open_connection(self.operator) as connection, connection.transaction():
            connection.execute(f'ALTER TABLE "{table}" DISABLE TRIGGER "{table}_m"')
            with self.assertRaises(RecordSchemaUnavailable):
                SchemaCatalog(connection).require_prepared(self.request)

    def test_failed_transaction_leaves_only_intent_and_can_be_reconciled(self):
        from unittest.mock import patch

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.extensions import record_preparation as preparation

        original = preparation.read_catalog

        def fail_after_ddl(connection, **options):
            if options.get("verify_record_fields") is False:
                raise RuntimeError("synthetic lost preparation before commit")
            return original(connection, **options)

        with (
            patch.object(preparation, "read_catalog", side_effect=fail_after_ddl),
            self.assertRaisesRegex(RuntimeError, "synthetic lost preparation"),
        ):
            self.prepare()
        with open_connection(self.operator) as connection:
            rows = connection.execute(
                "SELECT completion_event_id FROM plugin_record_field_layouts"
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["completion_event_id"] is None for row in rows))
            for layout in self.plan.layouts:
                self.assertIsNone(
                    connection.execute(
                        "SELECT to_regclass(%s) AS name", (layout.root.name,)
                    ).fetchone()["name"]
                )
        receipt = self.prepare(repair=True)
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(self.request), receipt)

    def test_unowned_exact_table_is_never_adopted(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        with open_connection(self.operator) as connection:
            connection.execute(self.plan.objects[0][0].sql)
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM plugin_record_field_layouts"
                ).fetchone()["n"],
                0,
            )

    def test_deleted_receipt_projection_is_not_a_fresh_preparation(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.extensions.record_recovery import SchemaCatalog
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        self.prepare()
        with open_connection(self.operator) as connection, connection.transaction():
            connection.execute("DELETE FROM plugin_record_preparation_layouts")
            connection.execute("DELETE FROM plugin_record_schema_preparations")
            with self.assertRaises(RecordSchemaUnavailable):
                SchemaCatalog(connection).require_prepared(self.request)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL environment required."
)
class PostgreSQLPersonalRecordPreparationTests(NativePostgreSQLVectorFixture, unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
        from branespace.data_layer.postgresql.runtime.provider import compose_core_storage
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
        from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        super().setUp()
        runtime_ref, owner_ref = "env:TEST_RUNTIME", "env:TEST_OWNER"
        read = Mock(
            side_effect=lambda ref: SecretValue(
                self.runtime.password()
                if ref == SecretRef.parse(runtime_ref)
                else self.owner.password()
            )
        )
        destination = PostgreSQLCoreDestination(
            self.owner.host,
            self.owner.port,
            self.owner.database,
            self.owner.namespace,
            self.runtime.user,
            self.owner.user,
            runtime_ref,
            owner_ref,
            transport="local-tcp",
        )
        self.services = compose_core_storage(
            CoreStorageContext(
                self.revision, destination.to_bytes(), SimpleNamespace(read_secret=read)
            )
        )
        read.assert_not_called()
        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )

    def test_selected_factory_prepares_native_fields_and_reuses_receipt(self):
        receipt = self.services.record_schemas.prepare(self.request)
        self.assertEqual(self.services.record_schemas.prepare(self.request), receipt)
        with self.services.conversations.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(self.request), receipt)

    def test_personal_native_lock_and_exact_selected_identity_are_required(self):
        from uuid import uuid4

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.schema import _initialization_lock
        from branespace.data_layer.postgresql.extensions.record_preparation import (
            PostgreSQLRecordSchemaMaintenance,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        with (
            open_connection(self.owner) as connection,
            _initialization_lock(connection, self.owner.namespace),
            self.assertRaises(ConversationStorageError),
        ):
            self.services.record_schemas.prepare(self.request)
        changed = replace(
            self.revision, identity=replace(self.initialization_identity, history_id=str(uuid4()))
        )
        port = PostgreSQLRecordSchemaMaintenance(self.owner, self.runtime, changed)
        with self.assertRaises(CoreStorageUnavailable):
            port.prepare(self.request)


if __name__ == "__main__":
    unittest.main()
