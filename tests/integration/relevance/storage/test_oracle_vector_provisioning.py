"""Explicit configuration, immutable vector custody and restricted runtime access."""

import unittest
from unittest.mock import patch

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from tests.integration.relevance.storage.fixture import IsolatedOracleVectorFixture
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.relevance.storage.test_message_vectors import vector_space
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row, rows
    from branespace.data_layer.oracle.models import embedding_space_setup
    from branespace.data_layer.oracle.models.embedding_spaces import table_name
    from branespace.data_layer.oracle.models.native_vector_values import from_native


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleVectorProvisioningTests(
    IsolatedOracleVectorFixture, NativeOracleVectorFixture, unittest.TestCase
):
    def space(self, suffix=""):
        return ModelEmbeddingVectorSpace.from_payload(
            {**vector_space(16).payload, "model_id": self._testMethodName + suffix}
        )

    def test_worker_cannot_create_missing_space_or_call_operator(self):
        space = self.space()
        request, _, _ = self.prepared_request(space=space)
        with patch.object(
            embedding_space_setup, "configure_space", side_effect=AssertionError("worker DDL")
        ):
            for check in (
                self.provisioner.prepare_message_layout,
                self.provisioner.build_message_index,
            ):
                with self.assertRaisesRegex(
                    NativeVectorLayoutUnavailable, "Set up this conversation"
                ):
                    check(request)
        with open_connection(self.owner) as connection:
            self.assertIsNone(
                row(
                    connection,
                    "SELECT 1 FROM user_tables WHERE table_name=:1",
                    (table_name(space),),
                )
            )
            self.assertIsNone(
                row(
                    connection,
                    "SELECT 1 FROM message_embedding_spaces WHERE space_digest=:1",
                    (space.digest,),
                )
            )

    def test_same_space_is_idempotent_and_equal_width_models_and_revisions_are_distinct(self):
        a = self.space(" A")
        # Two readable slugs deliberately collide.
        b = ModelEmbeddingVectorSpace.from_payload(
            {**a.payload, "model_id": a.model_id.replace(" ", "-")}
        )
        c = ModelEmbeddingVectorSpace.from_payload(
            {**a.payload, "document_preprocessing_id": "different"}
        )
        names = set()
        for space in (a, b, c):
            self.provisioner.configure_message_space(space)
            name = table_name(space)
            names.add(name)
            with patch.object(
                embedding_space_setup,
                "execute",
                side_effect=AssertionError("configuration wrote again"),
            ):
                self.provisioner.configure_message_space(space)
            with open_connection(self.owner) as connection:
                saved = row(
                    connection,
                    "SELECT table_name,setup_phase FROM message_embedding_spaces WHERE space_digest=:1",
                    (space.digest,),
                )
                self.assertEqual(saved, {"table_name": name, "setup_phase": "ready"})
        self.assertEqual(len(names), 3)

    def test_configure_existing_vectors_preserves_float32_values_and_exact_readback(self):
        space = vector_space(8192)
        request, vectors, _ = self.prepared_request(space=space, native=False)
        self.publish(request, vectors)
        with open_connection(self.owner) as connection:

            def payloads():
                return rows(
                    connection,
                    "SELECT p.version_id,p.vector_data FROM relevance_vector_payloads p "
                    "JOIN relevance_vector_artifacts a ON a.artifact_digest=p.artifact_digest WHERE a.space_digest=:1",
                    (space.digest,),
                )

            self.assertEqual(
                {v["version_id"]: v["vector_data"] for v in payloads()},
                {v.message_id: v.vector_f32le for v in vectors},
            )
            for _ in range(2):
                self.provisioner.configure_message_space(space)
            self.assertTrue(all(v["vector_data"] is None for v in payloads()))
        with self.provider.session() as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=request.job_id), vectors)

    def test_legacy_table_survives_mismatch_and_interrupted_retirement(self):
        from branespace.data_layer.oracle.models import embedding_space_upgrade as upgrade
        from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
        from branespace.data_layer.oracle.models.native_vector_layout import (
            create_layout_sql,
            layout_name,
            request_facts,
        )
        from branespace.data_layer.oracle.models.native_vector_values import to_native
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        space = self.space()
        request, vectors, _ = self.prepared_request(space=space, native=False)
        self.publish(request, vectors)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
        job, legacy = request.job_id, layout_name(request.job_id)
        with open_connection(self.owner) as connection:
            tx = OracleUnitOfWork(connection)
            # Reproduce the old, journaled table and grant over original BLOBs.
            with tx.transaction():
                scope = row(
                    connection,
                    "SELECT scope_digest FROM relevance_artifact_generations WHERE job_id=:1",
                    (job,),
                )["scope_digest"]
                facts = request_facts(
                    request, self.revision, history, self.runtime.user, scope_digest=scope, slot=0
                )
                journal = LayoutJournal(connection, tx, request, facts)
                journal.enter("table")
                execute(
                    connection,
                    "INSERT INTO relevance_native_vector_slots VALUES (:1,0,:2)",
                    (scope, job),
                )
                execute(
                    connection,
                    "INSERT INTO relevance_native_vector_slot_state "
                    "(scope_digest,slot,current_job_id,serving_revision,lineage_id,applied_epoch) "
                    "VALUES (:1,0,:2,1,:3,0)",
                    (scope, job, job),
                )
                execute(
                    connection,
                    "INSERT INTO relevance_native_vector_bindings VALUES (:1,:2,0,1)",
                    (job, scope),
                )
            execute(connection, create_layout_sql(request, scope_digest=scope))
            with tx.transaction():
                journal.settle("table")
                journal.enter("grant")
            execute(
                connection, f'GRANT SELECT,INSERT,DELETE ON "{legacy}" TO "{self.runtime.user}"'
            )
            with tx.transaction():
                journal.settle("grant")
                for member in rows(
                    connection,
                    "SELECT a.artifact_digest,p.version_id,p.vector_data FROM relevance_vector_artifacts a "
                    "JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest WHERE a.scope_digest=:1",
                    (scope,),
                ):
                    execute(
                        connection,
                        f'INSERT INTO "{legacy}" VALUES (:1,:2,:3,:4)',
                        (
                            scope,
                            member["version_id"],
                            member["artifact_digest"],
                            to_native(member["vector_data"]),
                        ),
                    )
                edit = f'UPDATE "{legacy}" SET vector_data=:1 WHERE message_id=:2'
                execute(
                    connection, edit, (to_native(vectors[1].vector_f32le), vectors[0].message_id)
                )

            def run_upgrade():
                upgrade.upgrade_message_spaces(connection, self.runtime.user, lambda: None)

            with self.assertRaisesRegex(
                CoreStorageUnavailable, "original conversation vectors differ"
            ):
                run_upgrade()
            self.assertIsNone(
                row(
                    connection,
                    "SELECT 1 FROM message_embedding_slot_upgrades WHERE origin_job_id=:1",
                    (job,),
                )
            )
            with tx.transaction():
                self.assertEqual(
                    execute(
                        connection,
                        edit,
                        (to_native(vectors[0].vector_f32le), vectors[0].message_id),
                    ),
                    1,
                )

            def interrupt_drop(conn, statement, *args):
                if statement.startswith("DROP TABLE"):
                    raise TimeoutError("interrupted legacy retirement")
                return execute(conn, statement, *args)

            with (
                patch.object(upgrade, "execute", side_effect=interrupt_drop),
                self.assertRaises(TimeoutError),
            ):
                run_upgrade()
            run_upgrade()
            run_upgrade()
            self.assertIsNone(
                row(connection, "SELECT 1 FROM user_tables WHERE table_name=:1", (legacy,))
            )
            self.assertEqual(
                row(
                    connection,
                    "SELECT space_digest FROM message_embedding_slot_upgrades WHERE origin_job_id=:1",
                    (job,),
                )["space_digest"],
                space.digest,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=job), vectors)

    def test_runtime_has_only_select_and_insert_and_cannot_create_tables(self):
        space = self.space()
        self.provisioner.configure_message_space(space)
        with open_connection(self.owner) as connection:
            grants = rows(
                connection,
                "SELECT privilege FROM user_tab_privs_made WHERE table_name=:1 AND grantee=:2",
                (table_name(space), self.runtime.user),
            )
            self.assertEqual({g["privilege"] for g in grants}, {"SELECT", "INSERT"})
        with open_connection(self.runtime) as connection:
            for statement in (
                "CREATE TABLE unauthorized_native_table (id NUMBER)",
                "DELETE FROM message_embedding_spaces",
                f'DELETE FROM "{table_name(space)}"',
            ):
                with self.assertRaises(self.native_error):
                    execute(connection, statement)
            connection.rollback()

    def test_rollback_replay_and_source_erasure_keep_one_exact_copy(self):
        request, vectors, _ = self.prepared_request(space=self.space())
        self.provisioner.configure_message_space(request.vector_space)
        table = table_name(request.vector_space)
        self.reserve_apply(request, vectors)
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
                row(session._connection, f'SELECT COUNT(*) AS n FROM "{table}"')["n"], len(vectors)
            )
            raise RuntimeError("rollback")
        with open_connection(self.owner) as connection:
            self.assertEqual(row(connection, f'SELECT COUNT(*) AS n FROM "{table}"')["n"], 0)
        for _ in range(2):
            with self.provider.session() as session, session.transaction() as scope:
                session.message_vectors.publish(
                    job_id=request.job_id,
                    vector_space=request.vector_space,
                    vectors=vectors,
                    scope=scope,
                )
        with open_connection(self.owner) as connection:
            retained = rows(
                connection,
                f'SELECT n.message_id,n.vector_data,p.vector_data AS old_data FROM "{table}" n '
                "JOIN relevance_vector_payloads p ON p.artifact_digest=n.artifact_digest",
            )
            self.assertEqual(
                {v["message_id"]: from_native(v["vector_data"]) for v in retained},
                {v.message_id: v.vector_f32le for v in vectors},
            )
            self.assertTrue(all(v["old_data"] is None for v in retained))
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            self.assertEqual(
                row(session._connection, f'SELECT COUNT(*) AS n FROM "{table}"')["n"],
                len(vectors) - 1,
            )
