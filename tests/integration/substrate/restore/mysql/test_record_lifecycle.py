"""MySQL record activation, interrupted preparation and native archive rehearsal."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration


def disposable_profile(test):
    from branespace.data_layer.mysql.database import catalog
    from branespace.data_layer.mysql.database.connection import open_connection

    directory = Path(test.enterContext(tempfile.TemporaryDirectory()))
    with open_connection(test.operator) as connection:
        expected = catalog.catalog_profile(catalog.read_catalog(connection, runtime=test.runtime))
    (directory / "fingerprint_profile.json").write_text(json.dumps(expected))
    real_files = catalog.resources.files
    test.enterContext(
        patch.object(
            catalog.resources,
            "files",
            side_effect=lambda package: (
                directory
                if package == "branespace.data_layer.mysql.database"
                else real_files(package)
            ),
        )
    )


class MySQLRecordPreparationTests(MySQLRestoreFixture):
    def request(self, name="entry"):
        return RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(name),)
        )

    def prepare(self, request, *, repair=False):
        if not repair:
            self.namespace.drain()
        with self.namespace.maintenance(repair=repair) as custody:
            return custody.prepare_record_schema(request)

    def test_exact_receipt_and_native_role_checks_survive_reuse(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import rows
        from branespace.data_layer.mysql.extensions.record_preparation import SchemaJournal
        from branespace.data_layer.mysql.extensions.record_recovery import (
            SchemaCatalog,
            read_record_objects,
        )
        from branespace.data_layer.mysql.runtime.privileges import grant_runtime_access

        request = self.request()
        first = self.prepare(request)
        self.assertEqual(first, self.prepare(request))
        with open_connection(self.operator) as connection:
            grant_runtime_access(connection, self.runtime)
        with open_connection(self.runtime) as connection:
            actual = rows(
                connection,
                "SELECT PRIVILEGE_TYPE AS privilege FROM information_schema.TABLE_PRIVILEGES "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN "
                "(SELECT object_name FROM plugin_record_field_objects WHERE object_kind='table')",
            )
            self.assertEqual({value["privilege"] for value in actual}, {"SELECT", "INSERT"})
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(request), first)

        revised = replace(request, plugin_version="1.0.1", manifest_digest="sha256:" + "b" * 64)
        with patch.object(
            SchemaJournal, "perform_step", side_effect=AssertionError("replayed DDL")
        ):
            second = self.prepare(revised)
        self.assertNotEqual(first, second)
        with (
            open_connection(self.operator) as connection,
            patch.object(
                SchemaCatalog,
                "native_states",
                autospec=True,
                side_effect=SchemaCatalog.native_states,
            ) as inspect,
        ):
            inventory = read_record_objects(connection, runtime=self.runtime)
        self.assertEqual(len(inventory), 2)
        self.assertEqual(inspect.call_count, 1)
        self.assertEqual(inventory[0]["states"], inventory[1]["states"])

    def test_lost_ddl_acknowledgement_reconciles_exact_effect_without_replay(self):
        from branespace.data_layer.mysql.extensions import record_preparation as native

        request = self.request()
        original = native.execute
        attempted = []

        def lose(connection, statement, parameters=None, **kwargs):
            result = original(connection, statement, parameters, **kwargs)
            if statement.startswith("CREATE TABLE") and not attempted:
                attempted.append(statement)
                raise TimeoutError("synthetic lost acknowledgement")
            return result

        with patch.object(native, "execute", side_effect=lose), self.assertRaises(TimeoutError):
            self.prepare(request)
        self.assertEqual(len(attempted), 1)

        def do_not_repeat(connection, statement, parameters=None, **kwargs):
            if statement == attempted[0]:
                raise AssertionError("uncertain DDL replay")
            return original(connection, statement, parameters, **kwargs)

        with patch.object(native, "execute", side_effect=do_not_repeat):
            self.assertEqual(self.prepare(request, repair=True).request_digest, request.digest)

    def test_absent_effect_after_entered_ddl_refuses_automatic_retry(self):
        from branespace.data_layer.mysql.extensions import record_preparation as native

        request = self.request()
        original = native.execute

        def lose(connection, statement, parameters=None, **kwargs):
            if statement.startswith("CREATE TABLE"):
                raise TimeoutError("synthetic uncertain dispatch")
            return original(connection, statement, parameters, **kwargs)

        with patch.object(native, "execute", side_effect=lose), self.assertRaises(TimeoutError):
            self.prepare(request)

        def no_ddl(connection, statement, parameters=None, **kwargs):
            if statement.startswith(("CREATE", "GRANT")):
                raise AssertionError("uncertain DDL replay")
            return original(connection, statement, parameters, **kwargs)

        with (
            patch.object(native, "execute", side_effect=no_ddl),
            self.assertRaisesRegex(RecordSchemaUnavailable, "absence does not authorize replay"),
        ):
            self.prepare(request, repair=True)

    def test_changed_trigger_and_deleted_journal_projection_refuse_admission(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.extensions.record_recovery import read_record_objects
        from branespace.data_layer.mysql.extensions.record_schema import identifier, schema_plan

        request = self.request()
        self.prepare(request)
        plan = schema_plan(request)
        trigger = next(obj for obj in plan.objects[0] if obj.kind == "trigger")
        with open_connection(self.operator) as connection:
            execute(connection, f"DROP TRIGGER {identifier(trigger.name)}")
        with (
            self.provider().session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(RecordSchemaUnavailable),
        ):
            session.record_fields.require_prepared(request)
        with open_connection(self.operator) as connection:
            execute(connection, trigger.sql)
            execute(
                connection,
                "DELETE FROM plugin_record_field_steps WHERE layout_digest=%s AND ordinal=0",
                (plan.layouts[0].layout_digest,),
            )
            connection.commit()
            with self.assertRaises(RecordSchemaUnavailable):
                read_record_objects(connection, runtime=self.runtime)


class MySQLPersonalRecordPreparationTests(unittest.TestCase):
    def test_factory_is_inert_and_preparation_requires_current_selected_revision(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.data_layer.mysql.database.destination import MySQLCoreDestination
        from branespace.data_layer.mysql.runtime.provider import compose_core_storage
        from branespace.kernel.domain.substrate.secrets import SecretValue
        from branespace.kernel.domain.substrate.storage import (
            CoreStorageRevision,
            CoreStorageUnavailable,
        )
        from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
        from tests.support.substrate.mysql import (
            MYSQL_AVAILABLE,
            MYSQL_REQUIRED,
            initialize_fixture,
        )

        if not MYSQL_AVAILABLE:
            self.skipTest(MYSQL_REQUIRED)
        native = initialize_fixture(self, initialize=False)
        operator, runtime = native.owner, native.runtime
        revision = CoreStorageRevision(native.identity, 1, "2" * 64, "1" * 64)
        target = MySQLCoreDestination(
            host=operator.host,
            port=operator.port,
            database=operator.database,
            operator_user=operator.user,
            runtime_user=runtime.user,
            operator_account_host=operator.account_host,
            runtime_account_host=runtime.account_host,
            operator_secret_ref="fixture:operator",
            runtime_secret_ref="fixture:runtime",
            tls_root_certificate=str(operator.tls_root_certificate),
            tls_root_sha256=operator.tls_root_sha256,
        )
        readers = {"fixture:operator": operator.password, "fixture:runtime": runtime.password}
        vault = SimpleNamespace(
            read_secret=Mock(side_effect=lambda ref: SecretValue(readers[str(ref)]()))
        )
        context = CoreStorageContext(revision, target.to_bytes(), vault)
        with patch(
            "branespace.data_layer.mysql.database.connection.pymysql.connect",
            side_effect=AssertionError("Factory cannot connect"),
        ):
            services = compose_core_storage(context)
        self.addCleanup(services.close)
        vault.read_secret.assert_not_called()
        services.probe_initialization()
        services.bootstrap.initialize(native.identity)
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )
        receipt = services.record_schemas.prepare(request)
        with services.conversations.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(request), receipt)
        stale = compose_core_storage(replace(context, revision=replace(revision, revision=2)))
        self.addCleanup(stale.close)
        with self.assertRaises(CoreStorageUnavailable):
            stale.record_schemas.prepare(request)
