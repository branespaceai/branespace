"""Native two-slot reuse keeps cold history and whole-callback reader custody."""

import os
import struct
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from psycopg import sql

from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.migrations import load_migrations
from branespace.data_layer.postgresql.models import native_vector_provisioning as provisioning
from branespace.data_layer.postgresql.models.native_vector_layout import layout_name
from branespace.data_layer.postgresql.models.native_vector_publication import binding
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorSearch,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionSourceTombstone,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.native_vectors import test_cleanup as cleanup
from tests.integration.relevance.native_vectors import test_postgresql as cases
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL required"
)
class PostgreSQLNativeSlotTests(NativePostgreSQLVectorFixture, unittest.TestCase):
    engine_module = "branespace.data_layer.postgresql"
    ready = cases.PostgreSQLNativeVectorTests.ready
    search = cases.PostgreSQLNativeVectorTests.search
    query_session = cases.PostgreSQLNativeVectorTests.query_session

    def test_cutover_precondition_refuses_each_nonempty_legacy_relation_before_ddl(self):
        # Exercise the exact migration's entry refusal independently of a full
        # prior application schema. It must stop before interpreting any new DDL.
        previous = replace(self.owner, namespace="vector_cutover_" + uuid4().hex)
        names = (
            "relevance_message_vectors",
            "relevance_record_vectors",
            "relevance_projection_generations",
            "relevance_native_vector_layouts",
        )
        migration = next(item for item in load_migrations() if item.name == "vector_artifacts")
        with open_connection(previous, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(previous.namespace))
            )
            try:
                for name in names:
                    connection.execute(
                        sql.SQL("CREATE TABLE {} (marker INTEGER)").format(sql.Identifier(name))
                    )
                for name in names:
                    connection.execute(
                        sql.SQL("INSERT INTO {} VALUES(1)").format(sql.Identifier(name))
                    )
                    with self.assertRaises(self.native_error) as error, connection.transaction():
                        connection.execute(migration.source)
                    self.assertEqual(error.exception.sqlstate, "23514")
                    self.assertEqual(
                        connection.execute(
                            sql.SQL("SELECT marker FROM {}").format(sql.Identifier(name))
                        ).fetchone()["marker"],
                        1,
                    )
                    self.assertIsNone(
                        connection.execute(
                            "SELECT to_regclass('relevance_artifact_scopes') AS name"
                        ).fetchone()["name"]
                    )
                    connection.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(name)))
            finally:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(previous.namespace))
                )

    def inventory(self, request):
        with open_connection(self.owner) as connection:
            selected = binding(connection, request.job_id)
            rows = connection.execute(
                sql.SQL("SELECT message_id,artifact_digest FROM {} ORDER BY message_id").format(
                    sql.Identifier(layout_name(selected["origin_job_id"]))
                )
            )
            return selected, tuple((r["message_id"], r["artifact_digest"]) for r in rows)

    def test_empty_native_generation_keeps_descriptor_for_query_and_seed(self):
        request, vectors, _ = self.prepared_request(count=0)
        self.assertEqual(vectors, ())
        self.provisioner.prepare_message_layout(request)
        parent = self.promote_native_fixture(request)
        query = MessageVectorSearch(
            parent.as_promoted_base_generation(),
            parent.authorization_digest,
            request.vector_space,
            struct.pack("<768f", 1.0, *([0.0] * 767)),
            5,
        )
        self.assertEqual(self.search(query), ())
        successor = self.successor(parent, request.vector_space)
        self.provisioner.prepare_message_layout(successor)
        self.assertEqual(self.seed(successor, parent).inherited_count, 0)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=parent.job_id), ())
            self.assertEqual(session.message_vectors.read_page(job_id=successor.job_id), ())

    def test_abandoned_delta_repair_is_bounded_atomic_and_retry_preserves_private_output(self):
        request, retirement, frozen, _, vectors = cleanup.NativeCleanupContract.retired_native(self)
        original, original_rows = self.inventory(request)
        self.assertEqual(len(original_rows), 16)
        self.provisioner.retire_message_binding(retirement)
        sparse, sparse_rows = self.inventory(request)
        self.assertEqual(len(sparse_rows), 15)
        self.assertEqual(sparse["applied_epoch"], original["applied_epoch"])
        self.assertEqual(sparse["lineage_id"], original["lineage_id"])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get(frozen.base_generation.job_id)
        successor = self.successor(base, request.vector_space, generation=3)
        native_type = type(self.connections)  # The actual transport is acquired below.
        with open_connection(self.owner) as connection:
            native_type = type(connection)
        execute, read_binding = native_type.execute, provisioning.binding
        table = '"' + layout_name(original["origin_job_id"]) + '"'
        writes = []

        def observe(connection, statement, *args, **kwargs):
            text = statement if isinstance(statement, str) else statement.as_string(connection)
            watched = text.startswith(("DELETE FROM " + table, "INSERT INTO " + table))
            if watched:
                self.assertIn("WHERE", text)
            result = execute(connection, statement, *args, **kwargs)
            if watched:
                writes.append((text.split()[0], result.rowcount))
            return result

        def lose_assignment(connection, job_id):
            selected = read_binding(connection, job_id)
            if job_id == successor.job_id and selected is not None:
                raise RuntimeError("Synthetic failure before binding commit")
            return selected

        with patch.object(native_type, "execute", observe):
            with (
                patch.object(provisioning, "binding", lose_assignment),
                self.assertRaisesRegex(RuntimeError, "before binding commit"),
            ):
                self.provisioner.prepare_message_layout(successor)
            self.assertEqual(self.inventory(request), (sparse, sparse_rows))
            with open_connection(self.owner) as connection:
                self.assertIsNone(read_binding(connection, successor.job_id))
            # A new provisioner has no remembered repair state; native rollback
            # must leave enough durable custody to retry the exact assignment.
            self.provisioner = provisioning.PostgreSQLNativeVectorLayoutProvisioner(
                self.owner, self.runtime, self.revision
            )
            self.provisioner.prepare_message_layout(successor)
        self.assertTrue(writes)
        self.assertLessEqual(max(count for _, count in writes), 1)
        self.assertEqual(self.inventory(successor)[1], original_rows)
        self.assertEqual(self.seed(successor, base).inherited_count, 16)
        changed = replace(vectors[0], vector_f32le=vectors[1].vector_f32le)
        self.publish(successor, (changed,))
        self.complete_apply(successor)
        private = self.inventory(successor)
        self.provisioner.prepare_message_layout(successor)
        self.assertEqual(self.inventory(successor), private)
        self.assertEqual(
            self.provisioner.retire_message_binding(retirement, reconcile_only=True).job_id,
            request.job_id,
        )
        self.assertEqual(self.inventory(successor), private)

    def test_two_slots_reuse_only_after_callback_cleanup_without_copying_cold_artifacts(self):
        from unittest.mock import patch

        first, query, vectors = self.ready(count=2)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get(first.job_id)
        second = self.successor(base, first.vector_space)
        self.provisioner.prepare_message_layout(second)
        self.assertEqual(self.seed(second, base).inherited_count, 2)
        first_binding, original_rows = self.inventory(first)
        second_binding, copied_rows = self.inventory(second)
        self.assertEqual(original_rows, copied_rows)
        self.assertNotEqual(first_binding["slot"], second_binding["slot"])
        self.reserve_apply(second, (vectors[0],))
        facet = base.facet_set.declarations[0]
        self.complete_apply(
            second,
            tombstones=(
                ProjectionSourceTombstone(
                    vectors[0].message_id,
                    vectors[0].message_id,
                    facet.facet_id,
                    facet.facet_declaration_digest,
                ),
            ),
        )
        self.assertEqual(self.inventory(first)[1], original_rows)
        self.assertEqual(len(self.inventory(second)[1]), 1)
        self.provisioner.build_message_index(second)
        with self.query_session(query) as reader:
            held = reader.message_vectors
            # Promotion changes logical currentness, while the already-running
            # callback's physical slot remains in shared custody through cleanup.
            with ThreadPoolExecutor(max_workers=1) as worker:

                def promote_and_reserve():
                    promoted = self.promote_native_fixture(second, build_index=False)
                    return promoted, self.successor(promoted, first.vector_space)

                promoted, third = worker.submit(promote_and_reserve).result(timeout=10)
                attempted = worker.submit(self.provisioner.prepare_message_layout, third)
                with self.assertRaises(ConversationStorageError):
                    attempted.result(timeout=5)
            self.assertEqual(self.inventory(first)[1], original_rows)
        with self.assertRaises(TransactionScopeError):
            held.count(job_id=first.job_id)
        with patch.object(
            provisioning, "execute_ddl", side_effect=AssertionError("Third-slot DDL")
        ):
            self.provisioner.prepare_message_layout(third)
            self.assertEqual(self.seed(third, promoted).inherited_count, 1)
            self.publish(third, (vectors[0],))
            self.complete_apply(third)
            current = self.promote_native_fixture(third)
        latest_binding, latest_rows = self.inventory(third)
        self.assertEqual(first_binding["slot"], latest_binding["slot"])
        self.assertGreater(latest_binding["serving_revision"], first_binding["serving_revision"])
        self.assertEqual(latest_rows, original_rows)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=first.job_id), vectors)
            self.assertEqual(session.message_vectors.read_page(job_id=second.job_id), (vectors[1],))
            self.assertEqual(session.message_vectors.read_page(job_id=third.job_id), vectors)
            counts = session._connection.execute(
                "SELECT (SELECT COUNT(*) FROM relevance_native_vector_slots) AS slots,"
                "(SELECT COUNT(*) FROM relevance_native_vector_bindings) AS bindings,"
                "(SELECT COUNT(*) FROM relevance_vector_payloads) AS payloads"
            ).fetchone()
            self.assertEqual(counts, dict(slots=2, bindings=3, payloads=2))
        with self.assertRaises(MessageVectorStorageError):
            self.search(query)
        latest_query = replace(
            query,
            generation=current.as_promoted_base_generation(),
            authorization_digest=current.authorization_digest,
        )
        self.assertEqual(
            {r.message_id for r in self.search(latest_query)}, {v.message_id for v in vectors}
        )
        self.assertEqual(self.connections._resources.state().active, 0)
