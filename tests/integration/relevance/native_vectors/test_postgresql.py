"""Real PostgreSQL/pgvector preparation, publication, custody and native search."""

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from psycopg import sql

from branespace.data_layer.common.transactions.query_parts import statement
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.schema import _custody_lock, _initialization_lock
from branespace.data_layer.postgresql.governance.identity.current import (
    current_identity_query_parts,
)
from branespace.data_layer.postgresql.models import native_vector_provisioning as provisioning
from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_layout
from branespace.data_layer.postgresql.models.native_vector_layout import (
    from_native,
    index_name,
    layout_name,
    object_lock_key,
)
from branespace.data_layer.postgresql.models.native_vector_publication import binding
from branespace.data_layer.postgresql.relevance.projection_records import (
    current_operation_query_parts,
)
from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorSearch,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutUnavailable,
)
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.storage.test_message_vectors import vector_space


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL environment required."
)
class PostgreSQLNativeVectorTests(NativePostgreSQLVectorFixture, unittest.TestCase):
    def ready(self, *, count=16, build_index=True):
        request, vectors = self.populated(count=count)
        parent = self.promote_native_fixture(request, build_index=build_index)
        generation = RelevanceHostProjectionBaseGeneration(
            job_id=parent.job_id,
            generation=parent.authorization.target_generation.generation,
            maintenance_route_digest=parent.maintenance_route_digest,
            projection_space_digest=parent.authorization.target_generation.projection_space_digest,
            target_generation_digest=parent.target_generation_digest,
            ranking_descriptor_digest=parent.ranking_descriptor.digest,
            checkpoint_digest=parent.checkpoint.digest,
            indexed_through_revision=parent.checkpoint.indexed_through_revision,
            provider_receipt_digest=parent.checkpoint.provider_receipt_digest,
        )
        query = MessageVectorSearch(
            generation,
            parent.authorization_digest,
            request.vector_space,
            vectors[0].vector_f32le,
            5,
        )
        return request, query, vectors

    def search(self, query):
        with self.query_session(query) as session:
            return session.message_vectors.search_native(query)

    def query_session(self, query):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
        return self.provider.projection_query_session(
            generation=query.generation,
            authorization_digest=query.authorization_digest,
            vector_space=query.vector_space,
            expected_history=history,
        )

    def test_preparation_is_reinspectable_with_runtime_ddl_and_journals_denied(self):
        request, _, _ = self.prepared_request()
        receipt = self.provisioner.prepare_message_layout(request)
        with patch.object(provisioning, "execute_ddl", side_effect=AssertionError("DDL repeated")):
            self.assertEqual(receipt, self.provisioner.prepare_message_layout(request))
        self.assertEqual(2, len(self.steps(request)))
        with open_connection(self.owner) as connection:
            self.assertTrue(inspect_layout(connection, request))
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            for statement in (
                "CREATE TABLE unauthorized_probe(id int)",
                "DELETE FROM relevance_native_vector_layouts",
                "DELETE FROM relevance_native_vector_steps",
            ):
                with self.assertRaises(self.native_error) as error:
                    connection.execute(statement)
                self.assertEqual("42501", error.exception.sqlstate)

    def test_planning_keys_can_lead_identity_rows_after_snapshot_admission(self):
        request, _, _ = self.prepared_request()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get(request.job_id)
            selector = SimpleNamespace(record=record, grant=None, mode="planning")
            query, params = statement(
                (current_operation_query_parts(selector), current_identity_query_parts()),
                dialect="postgresql",
                maximum_rows=64,
            )
            rows = session._connection.execute(query, params).fetchall()
        self.assertEqual(
            [
                (row["record_key"], row["record_position"])
                for row in rows
                if row["record_role"] == "operation_durable"
            ],
            [(request.job_id, None)],
        )

    def test_offline_grant_refresh_preserves_native_custody_and_unfinished_layout(self):
        from branespace.data_layer.postgresql.runtime.personal import (
            PostgreSQLPersonalCoreStorageBootstrap,
        )

        request, _, _ = self.prepared_request()
        receipt = self.provisioner.prepare_message_layout(request)
        bootstrap = PostgreSQLPersonalCoreStorageBootstrap(self.owner, self.runtime)
        bootstrap._provision_runtime(self.initialization_identity)
        self.assertEqual(receipt, self.provisioner.prepare_message_layout(request))
        self.retire_fixture_job(request.job_id)
        request, _, _ = self.prepared_request()
        original = provisioning.execute_ddl

        def lose(connection, statement):
            original(connection, statement)
            raise TimeoutError("synthetic lost table acknowledgement")

        with (
            patch.object(provisioning, "execute_ddl", side_effect=lose),
            self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertIsInstance(raised.exception.__cause__, TimeoutError)
        bootstrap._provision_runtime(self.initialization_identity)
        with (
            open_connection(self.runtime) as connection,
            self.assertRaises(self.native_error) as error,
        ):
            connection.execute(
                sql.SQL("SELECT 1 FROM {}").format(sql.Identifier(layout_name(request.job_id)))
            )
        self.assertEqual(error.exception.sqlstate, "42501")
        self.provisioner.prepare_message_layout(request)

    def test_discovery_is_inert_and_untrusted_extension_schema_is_refused(self):
        from branespace.data_layer.postgresql.models.native_vector_layout import INDEX_CAPABILITY

        request, _, _ = self.prepared_request()
        with (
            patch.object(
                provisioning, "open_connection", side_effect=AssertionError("operator opened")
            ),
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(
                session.message_vectors.native_index_capabilities(), (INDEX_CAPABILITY,)
            )
        self.assertFalse(self.steps(request))

        def revoke():
            with open_connection(self.owner) as connection:
                connection.execute(
                    sql.SQL("REVOKE CREATE ON SCHEMA branespace_vector FROM {}").format(
                        sql.Identifier(self.role)
                    )
                )

        self.addCleanup(revoke)
        with open_connection(self.owner) as connection:
            connection.execute(
                sql.SQL("GRANT CREATE ON SCHEMA branespace_vector TO {}").format(
                    sql.Identifier(self.role)
                )
            )
        with (
            patch.object(provisioning, "execute_ddl", side_effect=AssertionError("DDL entered")),
            self.assertRaises(NativeVectorLayoutUnavailable),
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertFalse(self.steps(request))

    def test_dimensions_and_equal_width_models_are_isolated_and_oversize_refused(self):
        spaces = (
            vector_space(768),
            vector_space(1536),
            replace(
                vector_space(1536),
                payload={**vector_space(1536).payload, "model_id": "different-model"},
            ),
        )
        names = set()
        for space in spaces:
            request, _, _ = self.prepared_request(space=space)
            self.provisioner.prepare_message_layout(request)
            names.add(layout_name(request.job_id))
            with open_connection(self.owner) as connection:
                self.assertTrue(inspect_layout(connection, request))
            self.retire_fixture_job(request.job_id)
        self.assertEqual(3, len(names))
        request, _, _ = self.prepared_request(dimensions=2001)
        with (
            patch.object(provisioning, "execute_ddl", side_effect=AssertionError("DDL entered")),
            self.assertRaises(NativeVectorLayoutUnavailable),
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertFalse(self.steps(request))

    def test_lost_table_acknowledgement_reconciles_without_repeating_create(self):
        request, _, _ = self.prepared_request()
        original = provisioning.execute_ddl

        def lose(connection, statement):
            original(connection, statement)
            raise TimeoutError("synthetic acknowledgement loss")

        with (
            patch.object(provisioning, "execute_ddl", side_effect=lose),
            self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertIsInstance(raised.exception.__cause__, TimeoutError)
        self.assertIsNone(self.steps(request)[0]["completion_event_id"])
        statements = []

        def record(connection, statement):
            statements.append(statement.as_string(connection))
            original(connection, statement)

        with patch.object(provisioning, "execute_ddl", side_effect=record):
            self.provisioner.prepare_message_layout(request)
        self.assertEqual(1, len(statements))
        self.assertTrue(statements[0].startswith("GRANT"))

    def test_unresolved_absence_and_changed_catalog_are_not_replayed(self):
        request, _, _ = self.prepared_request()
        with (
            patch.object(provisioning, "execute_ddl", side_effect=TimeoutError("synthetic loss")),
            self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
        ):
            self.provisioner.prepare_message_layout(request)
        self.assertIsInstance(raised.exception.__cause__, TimeoutError)
        with (
            patch.object(provisioning, "execute_ddl", side_effect=AssertionError("DDL replay")),
            self.assertRaisesRegex(NativeVectorLayoutOutcomeUnknown, "unresolved"),
        ):
            self.provisioner.prepare_message_layout(request)
        self.retire_fixture_job(request.job_id)
        request, _, _ = self.prepared_request()
        self.provisioner.prepare_message_layout(request)
        with open_connection(self.owner) as connection:
            connection.execute(
                sql.SQL("ALTER TABLE {} DROP CONSTRAINT {}").format(
                    sql.Identifier(layout_name(request.job_id)),
                    sql.Identifier(layout_name(request.job_id) + "_f"),
                )
            )
        with self.assertRaisesRegex(NativeVectorLayoutUnavailable, "catalog differs"):
            self.provisioner.prepare_message_layout(request)

    def test_writes_continue_while_general_maintenance_and_competing_owner_are_excluded(self):
        request, _, _ = self.prepared_request()
        original = provisioning.execute_ddl
        concurrent = []

        def during(connection, statement):
            with open_connection(self.owner) as other:
                with (
                    self.assertRaises(ConversationStorageError),
                    _initialization_lock(other, self.owner.namespace),
                ):
                    self.fail("general maintenance entered")
                selected = binding(other, request.job_id)
                with (
                    self.assertRaises(ConversationStorageError),
                    _custody_lock(
                        other,
                        object_lock_key(
                            self.owner.namespace,
                            selected["scope_digest"] + ":" + str(selected["slot"]),
                        ),
                    ),
                ):
                    self.fail("competing owner entered")
            with self.provider.session() as session, session.transaction():
                concurrent.append(
                    session.events.append(
                        event_type="test.vector.concurrent_writer",
                        source="test.vector",
                        actor_id=None,
                        payload={"job_id": request.job_id},
                    ).id
                )
            original(connection, statement)

        with patch.object(provisioning, "execute_ddl", side_effect=during):
            self.provisioner.prepare_message_layout(request)
        self.assertEqual(2, len(concurrent))

    def test_publication_is_atomic_exact_and_source_delete_cascades(self):
        request, vectors, _ = self.prepared_request()
        self.reserve_apply(request, vectors)
        with self.provider.session() as session, session.transaction() as scope:
            with self.assertRaisesRegex(MessageVectorStorageError, "binding is unavailable"):
                session.message_vectors.publish(
                    job_id=request.job_id,
                    vector_space=request.vector_space,
                    vectors=vectors,
                    scope=scope,
                )
            self.assertEqual(
                0,
                session._connection.execute(
                    "SELECT count(*) AS n FROM relevance_message_vectors"
                ).fetchone()["n"],
            )
        self.retire_fixture_job(request.job_id)
        request, vectors, _ = self.prepared_request()
        self.provisioner.prepare_message_layout(request)
        self.reserve_apply(request, vectors)
        table = sql.Identifier(layout_name(request.job_id))
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.message_vectors.publish(
                job_id=request.job_id,
                vector_space=request.vector_space,
                vectors=vectors,
                scope=scope,
            )
            self.assertEqual(
                2,
                session._connection.execute(
                    sql.SQL("SELECT count(*) AS n FROM {}").format(table)
                ).fetchone()["n"],
            )
            raise RuntimeError("rollback")
        with open_connection(self.owner) as connection:
            selected = binding(connection, request.job_id)
            self.assertEqual(
                0,
                connection.execute(
                    sql.SQL("SELECT count(*) AS n FROM {}").format(table)
                ).fetchone()["n"],
            )
        self.publish(request, vectors)
        self.publish(request, vectors)
        with open_connection(self.owner) as connection:
            rows = connection.execute(
                sql.SQL("SELECT message_id,vector_data::real[] AS v FROM {}").format(table)
            ).fetchall()
            self.assertEqual(
                {v.message_id: v.vector_f32le for v in vectors},
                {v["message_id"]: from_native(v["v"]) for v in rows},
            )
            with self.assertRaises(self.native_error) as error:
                connection.execute(
                    sql.SQL(
                        "INSERT INTO {} VALUES (%s,%s,%s,%s::real[]::branespace_vector.vector)"
                    ).format(table),
                    (selected["scope_digest"], str(uuid4()), "sha256:" + "f" * 64, [1] + [0] * 767),
                )
            self.assertEqual("23503", error.exception.sqlstate)
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            self.assertEqual(
                1,
                session._connection.execute(
                    sql.SQL("SELECT count(*) AS n FROM {}").format(table)
                ).fetchone()["n"],
            )

    def test_real_hnsw_search_uses_promoted_generation_and_restores_settings(self):
        request, query, vectors = self.ready()
        with self.query_session(query) as session:
            before = session._connection.execute("SHOW enable_seqscan").fetchone()
            result = session.message_vectors.search_native(query)
            self.assertEqual(before, session._connection.execute("SHOW enable_seqscan").fetchone())
        self.assertEqual(5, len(result))
        self.assertEqual(vectors[0].message_id, result[0].message_id)
        with open_connection(self.owner) as connection:
            connection.execute(
                "UPDATE conversation_relevance_messages SET eligible=false WHERE message_id=%s",
                (vectors[0].message_id,),
            )
        self.assertNotIn(vectors[0].message_id, {v.message_id for v in self.search(query)})
        with open_connection(self.owner) as connection:
            connection.execute(
                sql.SQL("DROP INDEX {}").format(sql.Identifier(index_name(request.job_id)))
            )
        with self.assertRaises(MessageVectorStorageError):
            self.search(query)

    def test_executed_plan_limits_ordered_native_scan_and_bounds_filtered_results(self):
        from branespace.data_layer.postgresql.models.native_vector_layout import to_native
        from branespace.data_layer.postgresql.models.native_vector_query import (
            candidate_sql,
            query_settings,
        )

        request, query, vectors = self.ready(count=96)
        with open_connection(self.owner) as connection:
            connection.execute(
                "UPDATE conversation_relevance_messages SET eligible=false WHERE message_id=ANY(%s)",
                ([v.message_id for v in vectors[:72]],),
            )
        with (
            self.query_session(query) as session,
            query_settings(session._connection),
        ):
            report = session._connection.execute(
                sql.SQL("EXPLAIN (ANALYZE, FORMAT JSON, TIMING OFF) ")
                + candidate_sql(request.job_id, "branespace_vector"),
                (to_native(query.query_f32le), query.limit),
            ).fetchone()["QUERY PLAN"][0]
            plan = report["Plan"]
            native = plan["Plans"][0]
            self.assertEqual(plan["Node Type"], "Limit")
            self.assertEqual(native["Index Name"], index_name(request.job_id))
            self.assertTrue(native["Order By"])
            self.assertEqual(plan["Actual Rows"], query.limit)
            self.assertEqual(native["Actual Rows"], query.limit)
        result = self.search(query)
        self.assertEqual(len(result), query.limit)
        self.assertFalse({r.message_id for r in result} & {v.message_id for v in vectors[:72]})

    def test_foreign_space_and_unsettled_index_are_rejected(self):
        request, _ = self.populated()
        with self.assertRaisesRegex(MessageVectorStorageError, "not ready"):
            self.promote_native_fixture(request, build_index=False)
        wrong = replace(request, vector_space=vector_space(1536))
        with self.assertRaises(NativeVectorLayoutUnavailable):
            self.provisioner.build_message_index(wrong)
        self.assertEqual(2, len(self.steps(request)))
