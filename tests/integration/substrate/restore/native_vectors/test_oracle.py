"""Current-source Data Pump recovery of a provisioned configured Oracle HNSW space."""

import os
import unittest
from uuid import uuid4

from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.substrate.restore.oracle.test_record_lifecycle import disposable_profile


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"),
    "requires a disposable Oracle Data Pump directory",
)
class OracleIndexedArchiveTests(NativeOracleVectorFixture, unittest.TestCase):
    def retire_fixture_job(self, job_id):
        if not getattr(self, "recovery_started", False):
            super().retire_fixture_job(job_id)

    def test_native_hnsw_vectors_and_catalog_survive_actual_replacement(self):
        from branespace.data_layer.oracle.database.catalog import identifier, require_catalog
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.models.embedding_spaces import table_name
        from branespace.data_layer.oracle.models.native_vector_values import from_native
        from branespace.data_layer.oracle.runtime.archive import export_core, prepare_replacement
        from branespace.data_layer.oracle.runtime.history import OracleHistoryStore
        from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment

        # The dump job's master table and the restored HNSW index coexist here.
        self.assertIn(self.owner.user, self.created_users)
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute("ALTER USER " + identifier(self.owner.user) + " QUOTA 128M ON USERS")
        request, vectors = self.populated(count=16, dimensions=768)
        self.promote_native_fixture(request)
        self.operator = self.owner
        identity = self.initialization_identity
        namespace = OracleManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=identity.store_id,
            expected_identity=identity,
        )
        namespace.provision()
        namespace.provision_runtime_access()
        with open_connection(self.operator) as connection:
            tx = OracleUnitOfWork(connection)
            with tx.transaction() as scope:
                history = OracleHistoryStore(connection, tx).enroll_anchor(
                    CoreAnchorEnrollment(identity, str(uuid4()), "8" * 64), scope=scope
                )
        namespace = OracleManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=identity.store_id,
            expected_identity=identity,
            expected_history=history,
        )
        disposable_profile(self)
        self.recovery_started = True
        departed = namespace.drain()
        path = self.home / "core.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot(timeout=300) as snapshot,
        ):
            catalog = require_catalog(snapshot._connection, transactions=snapshot._transactions)
            self.assertTrue(catalog["native_vectors"][0]["indexed"])
            backup = export_core(snapshot, path)
        table = table_name(request.vector_space)
        # Remove actual vector values so the assertion cannot pass by reading
        # the pre-existing layout. Only this fixture's namespace is affected.
        with open_connection(self.operator) as connection:
            execute(connection, 'DELETE FROM "' + table + '"')
            connection.commit()
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            prepare_replacement(
                lease,
                archive_path=path,
                expected_archive_digest=backup.archive_digest,
                expected_fingerprint=backup.fingerprint,
            ) as prepared,
        ):
            self.assertEqual(prepared.replace(), backup.fingerprint)
        with open_connection(self.operator) as connection, connection.cursor() as cursor:
            self.assertEqual(require_catalog(connection), catalog)
            restored = {
                message: from_native(vector)
                for message, vector in cursor.execute(
                    'SELECT message_id,vector_data FROM "' + table + '"'
                )
            }
        self.assertEqual(restored, {item.message_id: item.vector_f32le for item in vectors})
        self.assertEqual(namespace.inspect()[1], "draining")
