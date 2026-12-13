"""Fresh SQLServer startup, browser authority and statistics through storage ports."""

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from tests.integration.substrate.restore.contracts.local_authority import LocalAuthorityContract
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerFreshStartupTests(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)
        self.operator, self.runtime, self.identity = (
            self.native.owner,
            self.native.runtime,
            self.native.identity,
        )

    def test_personal_initialization_is_immediately_readable_and_idempotent(self):
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from branespace.data_layer.sqlserver.runtime.personal import (
            SQLServerPersonalCoreStorageBootstrap,
        )

        revision = CoreStorageRevision(self.identity, 1, "2" * 64, "1" * 64)
        bootstrap = SQLServerPersonalCoreStorageBootstrap(self.operator, self.runtime)
        self.assertGreater(bootstrap.initialize(self.identity), 0)
        provider = SQLServerConversationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=revision,
            connections=self.native.connections,
        )
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        bootstrap.require_ready(self.identity)
        bootstrap.require_revision(revision)
        self.assertEqual(bootstrap.initialize(self.identity), 0)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.history.current().identity, self.identity)

    def test_interrupted_ddl_requires_explicit_exact_repair_before_resume(self):
        from branespace.data_layer.sqlserver.database import migrations
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.schema import _initialization_lock
        from branespace.data_layer.sqlserver.database.statements import rows
        from branespace.data_layer.sqlserver.runtime.personal import (
            SQLServerPersonalCoreStorageBootstrap,
        )

        bootstrap = SQLServerPersonalCoreStorageBootstrap(self.operator, self.runtime)
        first = migrations.load_migrations()[0]
        execute = migrations.execute
        qualified = first.source.replace("[__core__]", "[" + self.operator.namespace + "]")

        def lost_acknowledgement(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            if statement == qualified:
                raise OSError("synthetic DDL acknowledgement loss")
            return result

        with (
            patch.object(migrations, "execute", side_effect=lost_acknowledgement),
            self.assertRaises(CoreStorageUnavailable),
        ):
            bootstrap.initialize(self.identity)
        with self.assertRaises(CoreStorageUnavailable):
            bootstrap.initialize(self.identity)
        with open_connection(self.operator, namespace_required=False) as connection:
            self.assertEqual(
                rows(connection, "SELECT outcome FROM core_schema_migrations"),
                ({"outcome": "started"},),
            )
            with _initialization_lock(connection, self.operator.namespace) as lease:

                def verified():
                    return rows(
                        connection,
                        "SELECT m.definition FROM sys.sql_modules m JOIN sys.objects o ON o.object_id=m.object_id "
                        "WHERE o.schema_id=SCHEMA_ID() AND o.name='core_json_number' AND o.type='FN'",
                    ) == ({"definition": qualified},)

                migrations.confirm_migration_repair(
                    connection,
                    first.version,
                    first.checksum,
                    verified,
                    require_custody=lease.require_held,
                )
        self.assertGreater(bootstrap.initialize(self.identity), 0)
        bootstrap.require_ready(self.identity)


class SQLServerLocalAuthorityTests(LocalAuthorityContract, SQLServerRestoreFixture):
    def store(self):
        from branespace.data_layer.sqlserver.governance.identity.browser_bindings import (
            SQLServerLocalShellBrowserBindingStore,
        )

        return SQLServerLocalShellBrowserBindingStore(
            self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            connections=self.native.connections,
        )

    def test_browser_quota_conflict_and_native_immutability(self):
        import pyodbc

        from branespace.data_layer.sqlserver.database.statements import execute

        registration = self._register_at_quota()
        with (
            self.provider().session() as session,
            self.assertRaises(pyodbc.DatabaseError),
            session.transaction(),
        ):
            execute(
                session._connection,
                "UPDATE local_shell_browser_bindings SET installation_id=%(id)s",
                {"id": str(uuid4())},
            )
        self.assertEqual(
            self.store().get(registration.binding_id).installation_id, registration.installation_id
        )
