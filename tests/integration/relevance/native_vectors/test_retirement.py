"""Logical retirement erases unshared payload and cascades its derived native rows."""

import unittest
from unittest.mock import patch

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.relevance.storage.test_projection_generations import (
    ProjectionGenerationContract,
)
from tests.integration.relevance.storage.test_projection_journal import RECOVERY_DIGEST
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class NativeRetirementContract:
    def test_logical_retirement_erases_private_payload_and_retains_index_history(self):
        request, vectors = self.populated(count=16)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            coordination_type = type(session.relevance_projections)
        advance = coordination_type.advance_checkpoint

        def lose_finalize(store, **values):
            if values["operation_kind"] is Kind.FINALIZE:
                raise RuntimeError("Synthetic unconfirmed finalization")
            return advance(store, **values)

        with (
            patch.object(coordination_type, "advance_checkpoint", lose_finalize),
            self.assertRaisesRegex(RuntimeError, "Synthetic unconfirmed finalization"),
        ):
            self.promote_native_fixture(request)
        steps = self.steps(request)
        self.assertEqual(len(steps), 3)
        self.assertTrue(all(item["completion_event_id"] for item in steps))
        self.assertEqual(self.native_inventory(request), (16, 1))
        self.assertEqual(self.private_payload_count(request), 16)
        frozen = ProjectionGenerationContract.freeze(self, request.job_id)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            journal = session.relevance_journal.get(
                job_id=request.job_id, operation_id=frozen.inflight_operation.operation_id
            )
        receipt = ProjectionRetirementRecord(request.job_id, RECOVERY_DIGEST)
        with (
            self.assertRaisesRegex(RuntimeError, "Synthetic rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.relevance_generations.retire(record=receipt, scope=scope)
            raise RuntimeError("Synthetic rollback")
        self.assertEqual(self.native_inventory(request), (16, 1))
        self.assertEqual(self.private_payload_count(request), 16)
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_generations.retire(record=receipt, scope=scope)
        self.assertEqual(self.native_inventory(request), (0, 1))
        self.assertEqual(self.private_payload_count(request), 0)
        self.assertEqual(self.steps(request), steps)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(request.job_id), frozen)
            self.assertEqual(session.message_vectors.count(job_id=request.job_id), 0)
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=request.job_id, operation_id=frozen.inflight_operation.operation_id
                ),
                journal,
            )
            self.assertIsNotNone(
                session.structured_content.read(
                    brane_id=vectors[0].message_id,
                    schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                    object_id=vectors[0].content_object_id,
                    max_bytes=4096,
                )
            )


class PostgreSQLNativeRetirementTests(
    NativeRetirementContract, NativePostgreSQLVectorFixture, unittest.TestCase
):
    def private_payload_count(self, request):
        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.owner) as connection:
            return connection.execute(
                "SELECT COUNT(*) AS n FROM relevance_vector_changes d "
                "JOIN relevance_vector_payloads p ON p.artifact_digest=d.artifact_digest "
                "WHERE d.job_id=%s",
                (request.job_id,),
            ).fetchone()["n"]

    def native_inventory(self, request):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.models.native_vector_layout import (
            index_name,
            layout_name,
        )

        with open_connection(self.owner) as connection:
            count = connection.execute(
                sql.SQL("SELECT COUNT(*) AS n FROM {}").format(
                    sql.Identifier(layout_name(request.job_id))
                )
            ).fetchone()["n"]
            indexes = connection.execute(
                "SELECT COUNT(*) AS n FROM pg_indexes WHERE schemaname=%s AND indexname=%s",
                (self.owner.namespace, index_name(request.job_id)),
            ).fetchone()["n"]
        return count, indexes


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeRetirementTests(
    NativeRetirementContract, NativeOracleVectorFixture, unittest.TestCase
):
    def private_payload_count(self, request):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import row

        with open_connection(self.owner) as connection:
            return row(
                connection,
                "SELECT COUNT(*) AS n FROM relevance_vector_changes d "
                "JOIN relevance_vector_payloads p ON p.artifact_digest=d.artifact_digest "
                "WHERE d.job_id=:job",
                {"job": request.job_id},
            )["n"]

    def native_inventory(self, request):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import row
        from branespace.data_layer.oracle.models.native_vector_indexes import index_name
        from branespace.data_layer.oracle.models.native_vector_layout import layout_name

        with open_connection(self.owner) as connection:
            count = row(connection, f'SELECT COUNT(*) AS n FROM "{layout_name(request.job_id)}"')[
                "n"
            ]
            indexes = row(
                connection,
                "SELECT COUNT(*) AS n FROM user_indexes WHERE index_name=:name",
                {"name": index_name(request.job_id)},
            )["n"]
        return count, indexes
