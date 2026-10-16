"""Actual online native builds, execution plans and interrupted-build recovery."""

import json
import math
import os
import random
import struct
import time
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row, rows
    from branespace.data_layer.oracle.models import native_vector_provisioning as provisioning
    from branespace.data_layer.oracle.models.native_vector_indexes import (
        create_index_sql,
        index_name,
        inspect_index,
    )
    from branespace.data_layer.oracle.models.native_vector_layout import layout_name
    from branespace.data_layer.oracle.models.native_vector_values import to_native


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeVectorIndexTests(NativeOracleVectorFixture, unittest.TestCase):
    def populated(self, *, count=16, dimensions=768):
        request, original, _ = self.prepared_request(count=count, dimensions=dimensions)
        self.provisioner.prepare_message_layout(request)
        rng = random.Random(417)
        vectors = []
        for i, item in enumerate(original):
            values = [rng.uniform(-0.01, 0.01) for _ in range(dimensions)]
            values[i % 8] = 1
            if i == 0:
                values = [1.0] + [0.0] * (dimensions - 1)
            norm = math.sqrt(sum(value * value for value in values))
            vectors.append(
                replace(
                    item,
                    vector_f32le=struct.pack(
                        f"<{dimensions}f", *(value / norm for value in values)
                    ),
                )
            )
        for offset in range(0, count, 32):
            self.publish(request, tuple(vectors[offset : offset + 32]))
        return request, tuple(vectors)

    def index_step(self, request):
        return next((step for step in self.steps(request) if step["step"] == "index"), None)

    def lose_index_ack(self, request):
        def entered(connection, statement):
            execute(connection, statement)
            raise TimeoutError("synthetic lost index acknowledgement")

        with (
            patch.object(provisioning, "execute", side_effect=entered),
            self.assertRaises((TimeoutError, ConversationStorageError)),
        ):
            self.provisioner.build_message_index(request)

    def nearest(self, connection, request, query, *, approximate=True):
        clause = (
            "FETCH APPROXIMATE FIRST 5 ROWS ONLY WITH TARGET ACCURACY 95"
            if approximate
            else "FETCH EXACT FIRST 5 ROWS ONLY"
        )
        sql = (
            f'SELECT message_id FROM "{layout_name(request.job_id)}" '
            "ORDER BY VECTOR_DISTANCE(vector_data,:query_vector,COSINE) " + clause
        )
        values = rows(connection, sql, {"query_vector": to_native(query)})
        return sql, tuple(item["message_id"] for item in values)

    def test_online_index_uses_native_plan_and_survives_reopen_and_source_deletion(self):
        if os.environ.get("BRANESPACE_TEST_ORACLE_INSPECT_PLANS") != "1":
            self.skipTest("requires explicit disposable execution-plan inspection privileges")
        # Only the disposable operator gets these test observation grants;
        # the product runtime's credentials remain unchanged.
        self.assertIn(self.owner.user, self.created_users)
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute(f'GRANT SELECT ON SYS.V_$SQL TO "{self.owner.user}"')
            cursor.execute(f'GRANT SELECT ON SYS.V_$SQL_PLAN TO "{self.owner.user}"')
        request, vectors = self.populated(count=128)
        started = time.monotonic()
        receipt = self.provisioner.build_message_index(request)
        build_seconds = time.monotonic() - started
        with patch.object(provisioning, "execute", side_effect=AssertionError("DDL repeated")):
            self.assertEqual(receipt, self.provisioner.build_message_index(request))
            self.provisioner.prepare_message_layout(request)
        with open_connection(self.runtime) as connection:
            started = time.monotonic()
            sql, approximate = self.nearest(connection, request, vectors[0].vector_f32le)
            query_seconds = time.monotonic() - started
            _, exact = self.nearest(connection, request, vectors[0].vector_f32le, approximate=False)
        self.assertEqual(vectors[0].message_id, approximate[0])
        recall = len(set(approximate) & set(exact)) / 5
        self.assertGreaterEqual(recall, 0.8)
        with open_connection(self.owner) as connection:
            self.assertTrue(inspect_index(connection, request))
            statement = row(
                connection,
                "SELECT sql_id,child_number FROM v$sql WHERE parsing_schema_name=:owner "
                "AND parsing_user_id=(SELECT user_id FROM all_users WHERE username=:runtime_user) "
                "AND sql_text=:statement "
                "ORDER BY last_active_time DESC FETCH FIRST 1 ROW ONLY",
                {
                    "owner": self.runtime.namespace,
                    "runtime_user": self.runtime.user,
                    "statement": sql,
                },
            )
            self.assertIsNotNone(statement)
            plan = rows(
                connection,
                "SELECT operation,options,object_name FROM v$sql_plan "
                "WHERE sql_id=:id AND child_number=:child ORDER BY id",
                {"id": statement["sql_id"], "child": statement["child_number"]},
            )
        prefix = "VECTOR$" + index_name(request.job_id) + "$"
        self.assertTrue(any((item["object_name"] or "").startswith(prefix) for item in plan))
        self.assertTrue(
            any("IVF_FLAT_CENTROID_PARTITIONS" in (item["object_name"] or "") for item in plan)
        )
        print(
            json.dumps(
                {
                    "rows": len(vectors),
                    "dimensions": request.vector_space.dimensions,
                    "build_seconds": round(build_seconds, 4),
                    "query_seconds": round(query_seconds, 4),
                    "recall_at_5": recall,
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
            _, after = self.nearest(session._connection, request, vectors[0].vector_f32le)
            self.assertNotIn(vectors[0].message_id, after)
            raise RuntimeError("rollback")
        with open_connection(self.runtime) as connection:
            _, restored = self.nearest(connection, request, vectors[0].vector_f32le)
            self.assertEqual(vectors[0].message_id, restored[0])
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
        with open_connection(self.runtime) as connection:
            _, after = self.nearest(connection, request, vectors[0].vector_f32le)
            self.assertNotIn(vectors[0].message_id, after)

    def test_lost_index_ack_reconciles_exact_recipe_without_another_build(self):
        request, _ = self.populated()
        self.lose_index_ack(request)
        self.assertIsNone(self.index_step(request)["completion_event_id"])
        with patch.object(provisioning, "execute", side_effect=AssertionError("DDL repeated")):
            self.provisioner.build_message_index(request)
        self.assertIsNotNone(self.index_step(request)["completion_event_id"])

    def test_absent_index_after_entered_build_is_not_replayed(self):
        request, _ = self.populated()
        with (
            patch.object(provisioning, "execute", side_effect=TimeoutError("synthetic timeout")),
            self.assertRaises((TimeoutError, ConversationStorageError)),
        ):
            self.provisioner.build_message_index(request)
        with (
            patch.object(provisioning, "execute", side_effect=AssertionError("DDL repeated")),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "outcome is unresolved"),
        ):
            self.provisioner.build_message_index(request)
        self.assertIsNone(self.index_step(request)["completion_event_id"])

    def test_changed_metric_and_partitions_are_not_accepted_after_lost_ack(self):
        for old, new in (("DISTANCE COSINE", "DISTANCE DOT"), ("PARTITIONS 8)", "PARTITIONS 4)")):
            with self.subTest(replacement=new):
                request, _ = self.populated()
                self.lose_index_ack(request)
                with open_connection(self.owner) as connection:
                    execute(connection, f'DROP INDEX "{index_name(request.job_id)}"')
                    execute(connection, create_index_sql(request).replace(old, new))
                with self.assertRaisesRegex(NativeVectorLayoutUnavailable, "recipe differs"):
                    self.provisioner.build_message_index(request)
                self.assertIsNone(self.index_step(request)["completion_event_id"])
                self.retire_fixture_job(request.job_id)

    def test_unprepared_index_build_performs_no_ddl(self):
        request, _, _ = self.prepared_request()
        with (
            patch.object(provisioning, "execute", side_effect=AssertionError("DDL entered")),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "must be prepared"),
        ):
            self.provisioner.build_message_index(request)
        self.assertFalse(self.steps(request))

    def test_index_build_accepts_finalize_but_not_apply_and_does_not_promote(self):
        request, _ = self.populated()
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(request.job_id)
            applying = store.begin_operation(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=str(uuid4()),
                operation_kind=Kind.APPLY,
                from_revision=1,
                through_revision=parent.checkpoint.target_corpus_revision,
                batch_digest="sha256:" + "4" * 64,
                now=NOW,
            )
        with (
            patch.object(provisioning, "execute", side_effect=AssertionError("DDL entered")),
            self.assertRaisesRegex(NativeVectorLayoutUnavailable, "differs from its Job"),
        ):
            self.provisioner.build_message_index(request)
        self.assertIsNone(self.index_step(request))
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            operation = applying.inflight_operation
            # Test-only settlement of synthetic vectors; no model call or
            # production receipt validation is substituted by this fixture.
            parent = store.advance_checkpoint(
                job_id=applying.job_id,
                authorization_digest=applying.authorization_digest,
                expected_acquisition_generation=applying.acquisition_generation,
                expected_checkpoint_revision=applying.checkpoint.revision,
                expected_target_revision=applying.checkpoint.target_revision,
                operation_id=operation.operation_id,
                operation_kind=operation.operation_kind,
                batch_digest=operation.batch_digest,
                indexed_through_revision=operation.through_revision,
                coverage=Coverage.COMPLETE,
                ranking_descriptor=applying.ranking_descriptor,
                provider_receipt_digest="sha256:" + "5" * 64,
                now=NOW,
            )
            finalizing = store.begin_operation(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=str(uuid4()),
                operation_kind=Kind.FINALIZE,
                from_revision=parent.checkpoint.target_corpus_revision,
                through_revision=parent.checkpoint.target_corpus_revision,
                batch_digest=None,
                now=NOW,
            )
        self.provisioner.build_message_index(request)
        self.assertIsNotNone(self.index_step(request)["completion_event_id"])
        with self.provider.session() as session, session.read_snapshot():
            self.assertEqual(finalizing, session.relevance_projections.get(request.job_id))
        # Close the fixture's operation through its owner before cleanup. The
        # provisioning call above must leave this separate settlement untouched.
        with self.provider.session() as session, session.transaction():
            operation = finalizing.inflight_operation
            session.relevance_projections.advance_checkpoint(
                job_id=finalizing.job_id,
                authorization_digest=finalizing.authorization_digest,
                expected_acquisition_generation=finalizing.acquisition_generation,
                expected_checkpoint_revision=finalizing.checkpoint.revision,
                expected_target_revision=finalizing.checkpoint.target_revision,
                operation_id=operation.operation_id,
                operation_kind=operation.operation_kind,
                batch_digest=None,
                indexed_through_revision=operation.through_revision,
                coverage=Coverage.COMPLETE,
                ranking_descriptor=finalizing.ranking_descriptor,
                provider_receipt_digest="sha256:" + "6" * 64,
                now=NOW,
            )

    def test_publication_can_continue_while_index_construction_has_custody(self):
        request, vectors = self.populated()
        committed = []

        def construct(connection, statement):
            # An independent ordinary runtime writer remains admissible while
            # the operator owns the index Job and has committed its DDL intent.
            with self.provider.session() as session, session.transaction():
                committed.append(
                    session.events.append(
                        event_type="test.vector.index_writer",
                        source="test.vector",
                        actor_id=None,
                        payload={"layout_job_id": request.job_id},
                    ).id
                )
            self.publish(request, vectors)
            return execute(connection, statement)

        with patch.object(provisioning, "execute", side_effect=construct):
            self.provisioner.build_message_index(request)
        self.assertEqual(1, len(committed))
