"""Selected-session native ANN, generation fences and restricted metadata access."""

import json
import os
import struct
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorSearch,
    MessageVectorStorageError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.fixture import OracleVectorFixture, SQLiteVectorFixture
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.catalog import catalog_profile, read_catalog
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row, rows
    from branespace.data_layer.oracle.models import message_vectors as native_query
    from branespace.data_layer.oracle.models.embedding_spaces import table_name
    from branespace.data_layer.oracle.models.native_vector_indexes import (
        create_hnsw_index_sql,
    )
    from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeVectorQueryTests(NativeOracleVectorFixture, unittest.TestCase):
    def ready(self, *, count=16, build_index=True, promote=True):
        request, vectors = self.populated(count=count)
        if promote:
            parent = self.promote_native_fixture(request, build_index=build_index)
        else:
            with self.provider.session() as session, session.read_snapshot():
                parent = session.relevance_projections.get(request.job_id)
        generation = RelevanceHostProjectionBaseGeneration(
            job_id=parent.job_id,
            generation=parent.authorization.target_generation.generation,
            maintenance_route_digest=parent.maintenance_route_digest,
            projection_space_digest=parent.authorization.target_generation.projection_space_digest,
            target_generation_digest=parent.target_generation_digest,
            ranking_descriptor_digest=parent.ranking_descriptor.digest,
            checkpoint_digest=parent.checkpoint.digest,
            indexed_through_revision=parent.checkpoint.indexed_through_revision,
            provider_receipt_digest=parent.checkpoint.provider_receipt_digest
            or "sha256:" + "0" * 64,
        )
        query = MessageVectorSearch(
            generation,
            parent.authorization_digest,
            request.vector_space,
            vectors[0].vector_f32le if vectors else struct.pack("<768f", 1, *([0] * 767)),
            5,
        )
        return request, query, vectors, parent

    def query_session(self, query):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
        return self.provider.projection_query_session(
            generation=query.generation,
            authorization_digest=query.authorization_digest,
            vector_space=query.vector_space,
            expected_history=history,
        )

    def search(self, query):
        with self.query_session(query) as session:
            try:
                return session.message_vectors.search_native(query)
            except self.native_error as error:
                self.fail(f"Native query failed: {error.args[0].full_code}")

    def test_native_candidates_hydrate_exact_vectors_in_same_snapshot(self):
        request, query, vectors, _ = self.ready(count=64)
        expected = {item.message_id: item for item in vectors}
        with self.query_session(query) as session:
            found = session.message_vectors.search_native(query)
            selected = session.message_vectors.read_candidates(
                job_id=request.job_id, vector_space=request.vector_space, candidates=found
            )
        self.assertEqual(len(found), query.limit)
        self.assertEqual(selected, tuple(expected[item.message_id] for item in found))
        self.assertEqual(selected[0], vectors[0])

    def test_typed_runtime_query_uses_hnsw_and_source_deletion_is_transactional(self):
        if os.environ.get("BRANESPACE_TEST_ORACLE_INSPECT_PLANS") != "1":
            self.skipTest("requires explicit disposable execution-plan observation")
        with self.admin() as connection, connection.cursor() as cursor:
            for name in ("V_$SQL", "V_$SQL_PLAN"):
                cursor.execute(f'GRANT SELECT ON SYS.{name} TO "{self.owner.user}"')
        request, query, vectors, parent = self.ready(count=128)
        started = time.monotonic()
        found = self.search(query)
        elapsed = time.monotonic() - started
        self.assertEqual(len(found), 5)
        self.assertEqual(found[0].message_id, vectors[0].message_id)
        self.assertEqual(found[0].content_object_id, vectors[0].content_object_id)
        with open_connection(self.owner) as connection:
            executed = row(
                connection,
                "SELECT sql_id,child_number FROM v$sql WHERE parsing_schema_name=:owner "
                "AND parsing_user_id=(SELECT user_id FROM all_users WHERE username=:principal) "
                "AND DBMS_LOB.COMPARE(sql_fulltext,TO_CLOB(:statement))=0 "
                "ORDER BY last_active_time DESC FETCH FIRST 1 ROW ONLY",
                {
                    "owner": self.owner.user,
                    "principal": self.runtime.user,
                    "statement": native_query.candidate_sql(request.vector_space),
                },
            )
            self.assertIsNotNone(executed)
            plan = rows(
                connection,
                "SELECT operation,options,object_name FROM v$sql_plan WHERE sql_id=:id "
                "AND child_number=:child ORDER BY id",
                {"id": executed["sql_id"], "child": executed["child_number"]},
            )
        prefix = "VECTOR$" + (table_name(request.vector_space) + "_A") + "$"
        self.assertTrue(
            any(
                (
                    item["object_name"] == (table_name(request.vector_space) + "_A")
                    or (item["object_name"] or "").startswith(prefix)
                )
                and "HNSW" in (item["operation"] or "") + " " + (item["options"] or "")
                for item in plan
            )
        )
        print(
            json.dumps(
                {
                    "typed_search_seconds": round(elapsed, 4),
                    "rows": len(vectors),
                    "candidate_count": len(found),
                    "executed_plan": plan,
                }
            ),
            flush=True,
        )
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            self.assertEqual(
                session.message_vectors._rows(
                    "SELECT artifact_digest FROM relevance_vector_payloads WHERE version_id=:id",
                    {"id": vectors[0].message_id},
                ),
                (),
            )
            raise RuntimeError("rollback")
        self.assertEqual(self.search(query)[0], found[0])
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
        self.assertNotIn(vectors[0].message_id, {item.message_id for item in self.search(query)})
        with self.provider.session() as session, session.read_snapshot():
            self.assertEqual(parent, session.relevance_projections.get(request.job_id))

    def test_unpromoted_generation_cannot_run_ann(self):
        request, query, _, _ = self.ready(promote=False)
        with (
            patch.object(native_query, "rows", side_effect=AssertionError("ANN entered")),
            self.assertRaises(MessageVectorStorageError),
        ):
            self.search(query)
        self.retire_fixture_job(request.job_id)

    def test_changed_native_recipe_or_missing_index_cannot_fall_back(self):
        request, query, _, _ = self.ready()
        with open_connection(self.owner) as connection:
            execute(connection, f'DROP INDEX "{(table_name(request.vector_space) + "_A")}"')
        with (
            patch.object(native_query, "rows", side_effect=AssertionError("ANN entered")),
            self.assertRaisesRegex(MessageVectorStorageError, "index is unavailable"),
        ):
            self.search(query)
        for changed in (
            create_hnsw_index_sql(table_name(request.vector_space)).replace(
                "DISTANCE COSINE", "DISTANCE DOT"
            ),
            create_hnsw_index_sql(table_name(request.vector_space)).replace(
                "NEIGHBORS 16", "NEIGHBORS 8"
            ),
        ):
            with open_connection(self.owner) as connection:
                execute(connection, changed)
            with (
                patch.object(native_query, "rows", side_effect=AssertionError("ANN entered")),
                self.assertRaisesRegex(CoreStorageUnavailable, "recipe differs"),
            ):
                self.search(query)
            with open_connection(self.owner) as connection:
                execute(connection, f'DROP INDEX "{(table_name(request.vector_space) + "_A")}"')

        with open_connection(self.owner) as connection:
            execute(connection, create_hnsw_index_sql(table_name(request.vector_space)))

    def test_exact_generation_space_and_finite_query_are_required(self):
        _, query, _, _ = self.ready()
        other = ModelEmbeddingVectorSpace.from_payload(
            {**query.vector_space.payload, "model_id": "another-model"}
        )
        for changed in (
            replace(query, authorization_digest="sha256:" + "f" * 64),
            replace(
                query, generation=replace(query.generation, checkpoint_digest="sha256:" + "e" * 64)
            ),
            replace(
                query,
                generation=replace(query.generation, maintenance_route_digest="sha256:" + "e" * 64),
            ),
            replace(
                query,
                generation=replace(query.generation, generation=query.generation.generation + 1),
            ),
            replace(query, vector_space=other),
            replace(query, query_f32le=b"\0" * len(query.query_f32le)),
            replace(query, query_f32le=struct.pack("<f", float("nan")) + query.query_f32le[4:]),
        ):
            with (
                self.subTest(query=type(changed).__name__),
                patch.object(native_query, "rows", side_effect=AssertionError("ANN entered")),
                self.assertRaises(MessageVectorStorageError),
            ):
                self.search(changed)
        for limit in (0, True, 2049):
            with self.assertRaises(MessageVectorStorageError):
                replace(query, limit=limit)

    def test_snapshot_and_exact_object_custody_are_required(self):
        _, query, _, _ = self.ready()
        with self.query_session(query) as session:
            transactions, store = session.transactions, session.message_vectors
            self.assertEqual(
                transactions._vector_query_binding,
                (query.generation, query.authorization_digest, query.vector_space),
            )
        self.assertIsNone(transactions._vector_query_binding)
        with self.assertRaises(TransactionScopeError):
            store.search_native(query)
        interrupted = RuntimeError("Interrupted vector query")
        with self.assertRaises(RuntimeError) as raised, self.query_session(query) as session:
            transactions, store = session.transactions, session.message_vectors
            raise interrupted
        self.assertIs(raised.exception, interrupted)
        self.assertIsNone(transactions._vector_query_binding)
        with self.assertRaises(TransactionScopeError):
            store.search_native(query)
        with (
            self.provider.session() as session,
            session.read_snapshot(),
            self.assertRaises(MessageVectorStorageError),
        ):
            session.message_vectors.search_native(query)
        self.assertTrue(self.search(query))

    def test_empty_promoted_generation_has_native_index_and_returns_no_candidates(self):
        _, query, _, _ = self.ready(count=0)
        self.assertEqual(self.search(query), ())

    def test_archive_and_invalidation_remove_query_eligibility(self):
        request, query, vectors, parent = self.ready()
        with self.provider.session() as session, session.transaction():
            source = session.relevance_messages.get(vectors[0].message_id)
            session.events.append(
                event_type="kernel.conversation.session.archived",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload={"session_id": source.conversation_id},
            )
            with self.assertRaises(MessageVectorStorageError):
                session.message_vectors.search_native(query)
        self.assertEqual(self.search(query), ())
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.session.restored",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload={"session_id": source.conversation_id},
            )
        self.assertTrue(self.search(query))
        with self.provider.session() as session, session.transaction():
            session.relevance_projections.invalidate(
                job_id=request.job_id,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                now=NOW,
            )
        with (
            patch.object(native_query, "rows", side_effect=AssertionError("ANN entered")),
            self.assertRaises(MessageVectorStorageError),
        ):
            self.search(query)

    def test_runtime_metadata_view_cannot_confer_catalog_or_write_authority(self):
        request, _ = self.populated()
        self.provisioner.build_message_index(request)
        with open_connection(self.runtime) as connection:
            require_runtime_privileges(connection, self.runtime)
            metadata = row(
                connection,
                "SELECT definition FROM message_embedding_indexes WHERE space_digest=:space",
                {"space": request.vector_space.digest},
            )
            self.assertIn("DISTANCE COSINE", metadata["definition"])
            with self.assertRaises(self.native_error):
                row(
                    connection,
                    "SELECT DBMS_METADATA.GET_DDL('VECTOR_INDEX',:name,:owner) FROM dual",
                    {"name": (table_name(request.vector_space) + "_A"), "owner": self.owner.user},
                )
            with self.assertRaises(self.native_error):
                execute(
                    connection,
                    "DELETE FROM message_embedding_indexes WHERE space_digest=:space",
                    {"space": request.vector_space.digest},
                )
            connection.rollback()
        with open_connection(self.owner) as connection:
            execute(
                connection,
                f'GRANT UPDATE ON message_embedding_indexes TO "{self.runtime.user}"',
            )
            try:
                with (
                    open_connection(self.runtime) as runtime,
                    self.assertRaisesRegex(CoreStorageUnavailable, "runtime_permissions_excessive"),
                ):
                    require_runtime_privileges(runtime, self.runtime)
            finally:
                execute(
                    connection,
                    f'REVOKE UPDATE ON message_embedding_indexes FROM "{self.runtime.user}"',
                )


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleVectorMetadataCatalogTests(OracleVectorFixture, unittest.TestCase):
    def test_only_exact_static_metadata_view_is_admitted_to_recovery(self):
        with open_connection(self.owner) as connection:
            original = read_catalog(connection)
            self.assertCountEqual(
                [
                    item["view_name"]
                    for item in original["views"]
                    if item["view_name"].endswith("VECTOR_INDEX_METADATA")
                    or item["view_name"] == "MESSAGE_EMBEDDING_INDEXES"
                ],
                [
                    "RELEVANCE_VECTOR_INDEX_METADATA",
                    "MEMORY_VECTOR_INDEX_METADATA",
                    "MESSAGE_EMBEDDING_INDEXES",
                ],
            )
            definition = row(
                connection,
                "SELECT text FROM user_views WHERE view_name='RELEVANCE_VECTOR_INDEX_METADATA'",
            )["text"]
            self.assertIn("DBMS_METADATA.GET_DDL", definition)
            execute(
                connection,
                "CREATE OR REPLACE VIEW relevance_vector_index_metadata BEQUEATH DEFINER AS "
                "SELECT job_id,TO_CLOB('changed') AS definition FROM relevance_native_vector_steps WITH READ ONLY",
            )
            try:
                self.assertNotEqual(
                    catalog_profile(original), catalog_profile(read_catalog(connection))
                )
            finally:
                execute(
                    connection,
                    "CREATE OR REPLACE VIEW relevance_vector_index_metadata BEQUEATH DEFINER AS "
                    + definition,
                )
            self.assertEqual(catalog_profile(original), catalog_profile(read_catalog(connection)))
            execute(
                connection, "CREATE VIEW unknown_metadata AS SELECT 1 AS n FROM dual WITH READ ONLY"
            )
            try:
                with self.assertRaisesRegex(CoreStorageUnavailable, "view inventory"):
                    read_catalog(connection)
            finally:
                execute(connection, "DROP VIEW unknown_metadata")


class UnsupportedNativeVectorQueryTests(SQLiteVectorFixture, unittest.TestCase):
    def test_default_adapter_refuses_native_ann_without_an_admitted_profile(self):
        with (
            self.provider.session() as session,
            session.read_snapshot(),
            self.assertRaisesRegex(MessageVectorStorageError, "no admitted native"),
        ):
            session.message_vectors.search_native(None)
