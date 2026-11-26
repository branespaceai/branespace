"""Structural admission generation across real native runtime-grant changes."""

import importlib
from unittest.mock import patch

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class NativeProfileGenerationContract:
    def head(self):
        native = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.connection"
        )
        statements = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.statements"
        )
        with native.open_connection(self.runtime) as connection:
            return statements.row(
                connection, "SELECT revision,complete FROM core_schema_current WHERE singleton=1"
            )

    def test_runtime_grants_invalidate_before_dispatch_and_publish_verified_generation(self):
        privileges = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.runtime.privileges"
        )
        before = self.head()
        execute = privileges.execute
        observed = []

        def dispatch(connection, statement, *args, **kwargs):
            if not observed and statement.startswith(("GRANT ", "REVOKE ")):
                current = self.head()
                observed.append(current)
                self.assertEqual(current, dict(complete=0, revision=before["revision"] + 1))
            return execute(connection, statement, *args, **kwargs)

        with patch.object(privileges, "execute", side_effect=dispatch):
            self.namespace.provision_runtime_access()
        self.assertEqual(len(observed), 1)
        self.assertEqual(self.head(), dict(complete=1, revision=before["revision"] + 2))

    def test_failed_grant_dispatch_leaves_profile_nonready_until_explicit_verified_repair(self):
        privileges = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.runtime.privileges"
        )
        before = self.head()
        execute = privileges.execute

        def fail_before_dispatch(connection, statement, *args, **kwargs):
            if statement.startswith(("GRANT ", "REVOKE ")):
                raise OSError("synthetic failure before native grant dispatch")
            return execute(connection, statement, *args, **kwargs)

        with (
            patch.object(privileges, "execute", side_effect=fail_before_dispatch),
            self.assertRaises((OSError, ConversationStorageError)),
        ):
            self.namespace.provision_runtime_access()
        self.assertEqual(self.head(), dict(complete=0, revision=before["revision"] + 1))
        # The test invokes a fresh explicit maintenance operation. Production
        # never retries a failed/unknown native grant from the failed operation.
        self.namespace.provision_runtime_access()
        self.assertEqual(self.head(), dict(complete=1, revision=before["revision"] + 2))

    def test_excess_runtime_grant_cannot_publish_a_complete_profile(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        privileges = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.runtime.privileges"
        )
        native = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.connection"
        )
        statements = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.statements"
        )
        before = self.head()
        attempted = []

        def open_runtime_check(runtime):
            # Inject an excess right after the intended grants but before the
            # mandatory independent runtime audit. Only this generated fixture
            # is changed, while its existing maintenance owner retains custody.
            self.assertEqual(self.head(), dict(complete=0, revision=before["revision"] + 1))
            if self.dialect == "mysql":
                statement = (
                    f"GRANT UPDATE ON `{runtime.database}`.`events` TO "
                    + privileges._account(runtime)
                )
            elif self.dialect == "oracle":
                statement = f'GRANT UPDATE ON "EVENTS" TO "{runtime.user}"'
            else:
                statement = (
                    f"GRANT UPDATE ON OBJECT::[{runtime.namespace}].[events] TO [{runtime.user}]"
                )
            with native.open_connection(self.operator) as operator:
                statements.execute(operator, statement)
            attempted.append(True)
            return native.open_connection(runtime)

        with (
            patch.object(privileges, "open_connection", side_effect=open_runtime_check),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.namespace.provision_runtime_access()
        self.assertEqual(attempted, [True])
        self.assertEqual(self.head(), dict(complete=0, revision=before["revision"] + 1))

    def test_record_layout_is_nonready_before_ddl_and_ready_after_native_verification(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        preparation = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.extensions.record_preparation"
        )
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )
        self.namespace.drain()
        before = self.head()
        observed = []
        execute = preparation.execute

        def dispatch(connection, statement, *args, **kwargs):
            if not observed and statement.startswith(("CREATE ", "GRANT ")):
                current = self.head()
                observed.append(current)
                self.assertEqual(current, dict(complete=0, revision=before["revision"] + 1))
            return execute(connection, statement, *args, **kwargs)

        with (
            patch.object(preparation, "execute", side_effect=dispatch),
            self.namespace.maintenance() as custody,
        ):
            receipt = custody.prepare_record_schema(request)
        self.assertIsNotNone(receipt)
        self.assertEqual(len(observed), 1)
        self.assertEqual(self.head(), dict(complete=1, revision=before["revision"] + 2))

    def interrupt_record_preparation(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        preparation = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.extensions.record_preparation"
        )
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration("unfinished"),)
        )
        self.namespace.drain()
        with (
            patch.object(
                preparation.SchemaJournal, "materialize", side_effect=OSError("interrupted")
            ),
            self.assertRaises((OSError, ConversationStorageError)),
            self.namespace.maintenance() as custody,
        ):
            custody.prepare_record_schema(request)
        self.assertEqual(self.head()["complete"], 0)

    def test_unfinished_record_a_cannot_be_settled_by_unrelated_record_b(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        self.interrupt_record_preparation()
        before = self.head()
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "b" * 64, None, (record_declaration("unrelated"),)
        )
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "settled record preparation"),
            self.namespace.maintenance(repair=True) as custody,
        ):
            custody.prepare_record_schema(request)
        self.assertEqual(self.head(), before)

    def test_unfinished_record_a_cannot_be_settled_by_static_grant_refresh(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.interrupt_record_preparation()
        before = self.head()
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "settled record preparation"),
            self.namespace.maintenance(repair=True) as custody,
        ):
            custody.grant_runtime_access(self.runtime)
        self.assertEqual(self.head(), before)


class MySQLProfileGenerationTests(NativeProfileGenerationContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleProfileGenerationTests(NativeProfileGenerationContract, OracleRestoreFixture):
    dialect = "oracle"


class SQLServerProfileGenerationTests(NativeProfileGenerationContract, SQLServerRestoreFixture):
    dialect = "sqlserver"
