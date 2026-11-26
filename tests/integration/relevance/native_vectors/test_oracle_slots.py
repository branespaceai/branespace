"""Published membership over one Oracle-managed conversation index."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from branespace.data_layer.oracle.database.catalog import require_catalog
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models import native_vector_provisioning as provisioning
from branespace.data_layer.oracle.models.embedding_spaces import table_name
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionSourceTombstone,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.native_vectors import test_cleanup as cleanup
from tests.integration.relevance.storage import test_native_vector_query as cases
from tests.integration.relevance.storage.fixture import IsolatedOracleVectorFixture
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeSlotTests(
    IsolatedOracleVectorFixture, NativeOracleVectorFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.oracle"
    ready = cases.OracleNativeVectorQueryTests.ready
    search = cases.OracleNativeVectorQueryTests.search
    query_session = cases.OracleNativeVectorQueryTests.query_session

    def inventory(self, request):
        table = table_name(request.vector_space)
        with open_connection(self.owner) as connection:
            selected = row(
                connection,
                "SELECT object_id FROM user_objects WHERE object_name=:1 AND object_type='INDEX'",
                (table + "_A",),
            )
            values = rows(
                connection,
                f'SELECT message_id,artifact_digest,ROWIDTOCHAR(ROWID) AS rid FROM "{table}" '
                "ORDER BY message_id",
            )
            return selected, values

    def test_three_generations_share_native_rows_and_index(self):
        self.two_slot_handoffs(change_route=False)

    def test_compatible_route_handoffs_reuse_slots_and_keep_historical_artifacts(self):
        self.two_slot_handoffs(change_route=True)

    def two_slot_handoffs(self, *, change_route):
        from unittest.mock import patch

        from tests.integration.relevance.maintenance.test_compatible_bases import (
            _changed_coordinates,
        )

        def successor(base, space):
            return self.successor(
                base,
                space,
                transform_metadata=(
                    lambda value: _changed_coordinates(
                        value,
                        provider_runtime_artifact_digest=(
                            f"sha256:{value.target_generation.generation:064x}"
                        ),
                        maintenance_authority_scope_digest=(
                            "sha256:" + str(value.target_generation.generation) * 64
                        ),
                    )
                )
                if change_route
                else None,
            )

        first, query, vectors, _ = self.ready(count=2)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get(first.job_id)
        second = successor(base, first.vector_space)
        if change_route:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertNotEqual(
                    session.relevance_projections.get(second.job_id).maintenance_route_digest,
                    base.maintenance_route_digest,
                )
        self.provisioner.prepare_message_layout(second)
        self.assertEqual(self.seed(second, base).inherited_count, 2)
        first_binding, original_rows = self.inventory(first)
        second_binding, copied_rows = self.inventory(second)
        self.assertEqual(original_rows, copied_rows)
        self.assertEqual(first_binding, second_binding)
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
        self.assertEqual(self.inventory(second)[1], original_rows)
        self.provisioner.build_message_index(second)
        with self.query_session(query) as reader:
            held = reader.message_vectors
            # Readers retain their original snapshot through a concurrent promotion.
            with ThreadPoolExecutor(max_workers=1) as worker:

                def promote_and_reserve():
                    promoted = self.promote_native_fixture(second, build_index=False)
                    return promoted, successor(promoted, first.vector_space)

                promoted, third = worker.submit(promote_and_reserve).result(timeout=10)
                attempted = worker.submit(self.provisioner.prepare_message_layout, third)
                attempted.result(timeout=10)
            self.assertEqual(
                {v.message_id for v in held.search_native(query)}, {v.message_id for v in vectors}
            )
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
        self.assertEqual(first_binding, latest_binding)
        self.assertEqual(latest_rows, original_rows)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=first.job_id), vectors)
            self.assertEqual(session.message_vectors.read_page(job_id=second.job_id), (vectors[1],))
            self.assertEqual(session.message_vectors.read_page(job_id=third.job_id), vectors)
            counts = row(
                session._connection,
                "SELECT (SELECT COUNT(*) FROM relevance_native_vector_slots) AS slots,"
                "(SELECT COUNT(*) FROM relevance_native_vector_bindings) AS bindings,"
                "(SELECT COUNT(*) FROM relevance_vector_payloads WHERE vector_data IS NOT NULL) AS payloads FROM dual",
            )
            self.assertEqual(counts, dict(slots=0, bindings=0, payloads=0))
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
        self.assertEqual(self.provider.connection_owner.state().active, 0)

    def test_empty_native_base_retains_descriptor_and_inherits_without_payloads(self):
        first, query, _, base = self.ready(count=0)
        self.assertEqual(self.search(query), ())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=first.job_id), ())
        successor = self.successor(base, first.vector_space)
        self.provisioner.prepare_message_layout(successor)
        self.assertEqual(self.seed(successor, base).inherited_count, 0)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=successor.job_id), ())
            count = row(
                session._connection,
                "SELECT COUNT(*) AS n FROM relevance_vector_payloads p JOIN relevance_vector_artifacts a "
                "ON a.artifact_digest=p.artifact_digest WHERE a.space_digest=:space",
                {"space": first.vector_space.digest},
            )
            self.assertEqual(count["n"], 0)

    def test_populated_hnsw_catalog_matches_admitted_schema(self):
        _, query, vectors, _ = self.ready(count=2)
        with open_connection(self.owner) as connection:
            require_catalog(connection)
        self.assertEqual(
            {candidate.message_id for candidate in self.search(query)},
            {vector.message_id for vector in vectors},
        )

    def test_refreshed_hnsw_row_map_allows_exact_catalog_and_runtime_grant_maintenance(self):
        from branespace.data_layer.oracle.database.catalog import (
            read_native_objects,
            validate_native_manifest,
        )
        from branespace.data_layer.oracle.runtime.privileges import grant_runtime_access

        first, query, vectors, _ = self.ready(count=2)
        table = table_name(first.vector_space)
        with open_connection(self.owner) as connection:
            before = row(
                connection,
                "SELECT table_name FROM user_tables WHERE table_name LIKE :pattern",
                {"pattern": f"VECTOR${table}_A$%$HNSW_ROWID_VID_MAP"},
            )
            with connection.cursor() as cursor:
                cursor.execute(
                    "BEGIN DBMS_VECTOR.REBUILD_INDEX(idx_name=>:name,idx_rebuild_mode=>'FULL'); END;",
                    {"name": table + "_A"},
                )
            after = row(
                connection,
                "SELECT table_name FROM user_tables WHERE table_name LIKE :pattern",
                {"pattern": f"VECTOR${table}_A$%$HNSW_ROWID_VID_MAP"},
            )
            self.assertIsNotNone(before)
            self.assertIsNotNone(after)
            self.assertNotEqual(before, after)
            objects, auxiliaries = read_native_objects(connection)
            validate_native_manifest(objects, runtime_user=self.runtime.user)
            self.assertIn(after["table_name"], auxiliaries)
            self.assertNotIn(before["table_name"], auxiliaries)
            grant_runtime_access(connection, self.runtime)
            self.assertEqual(read_native_objects(connection), (objects, auxiliaries))
        self.assertEqual(
            {r.message_id for r in self.search(query)}, {v.message_id for v in vectors}
        )

    def test_abandoning_a_private_generation_preserves_published_native_rows(self):
        request, retirement, _, _, _ = cleanup.NativeCleanupContract.retired_native(self)
        before = self.inventory(request)
        self.assertIsNone(self.provisioner.inspect_message_retirement(retirement))
        self.assertIsNone(self.provisioner.retire_message_binding(retirement))
        self.assertEqual(self.inventory(request), before)
        self.assertEqual(self.provisioner.list_pending_message_retirements(), ())
