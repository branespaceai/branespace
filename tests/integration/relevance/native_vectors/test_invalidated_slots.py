"""Superseded private generations release settled native slots, not their history."""

import importlib
import os
import unittest
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import patch

from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from branespace.kernel.ports.relevance.projection_generations import ProjectionSourceTombstone
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.native_vectors import test_cleanup as cleanup
from tests.integration.relevance.native_vectors import test_oracle_slots as oracle_slots
from tests.integration.relevance.native_vectors import test_postgresql_slots as postgresql_slots
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.storage.fixture import IsolatedOracleVectorFixture
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class InvalidatedSlotContract:
    def test_retired_slot_requires_positive_catalog_reconciliation_before_reuse(self):
        native = importlib.import_module(self.engine_module + ".models.native_vector_provisioning")
        request, retirement, frozen, *_ = cleanup.NativeCleanupContract.retired_native(
            self, unresolved_index=True
        )
        previous_steps = self.steps(request)
        self.provisioner.retire_message_binding(retirement)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get(frozen.base_generation.job_id)
        successor = self.successor(base, request.vector_space, generation=3)
        retired = self.inventory(request)
        with patch.object(native, "execute_ddl", side_effect=AssertionError("DDL replay")):
            with (
                patch.object(native, "inspect_index", return_value=False),
                self.assertRaises(NativeVectorLayoutUnavailable),
            ):
                self.provisioner.prepare_message_layout(successor)
            self.assertEqual(self.inventory(request), retired)
            self.assertEqual(self.steps(request), previous_steps)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(native.binding(session._connection, successor.job_id))
            # The exact, complete catalog can settle the retained DDL intent;
            # absence never permits another DDL call or private slot mutation.
            self.provisioner.prepare_message_layout(successor)
            self.assertEqual(self.seed(successor, base).inherited_count, 16)
        self.assertIsNotNone(
            next(step for step in self.steps(request) if step["step"] == "index")[
                "completion_event_id"
            ]
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(request.job_id), frozen)
            self.assertEqual(
                session.message_vectors.read_page(job_id=successor.job_id),
                session.message_vectors.read_page(job_id=base.job_id),
            )

    def test_repeated_source_growth_reuses_private_slot_and_preserves_current_and_history(self):
        native = importlib.import_module(self.engine_module + ".models.native_vector_provisioning")
        first, query, vectors = self.ready(count=2)[:3]
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get(first.job_id)
            coordination_type = type(session.relevance_projections)
        serving = self.inventory(first)
        abandoned = []
        for generation, phase in enumerate(("finalize", "apply", "seed"), start=2):
            with self.subTest(phase=phase):
                request = self.successor(base, first.vector_space, generation=generation)
                no_ddl = patch.object(
                    native, "execute_ddl", side_effect=AssertionError("Third-slot DDL")
                )
                with no_ddl if generation > 2 else nullcontext():
                    if generation == 3:
                        # A lost canonical preparation proof must stop before
                        # repair or the binding transaction, even after selection.
                        read = native.LayoutJournal.read

                        def unfinished(journal, step, read=read):
                            value = read(journal, step)
                            if step == "index" and value is not None:
                                return {**value, "completion_event_id": None}
                            return value

                        previous = self.inventory(abandoned[-1][0])
                        with (
                            patch.object(native.LayoutJournal, "read", unfinished),
                            patch.object(
                                self.provisioner,
                                "_catch_up",
                                side_effect=AssertionError("Premature repair"),
                            ),
                            self.assertRaises(NativeVectorLayoutUnavailable),
                        ):
                            self.provisioner.prepare_message_layout(request)
                        self.assertEqual(self.inventory(abandoned[-1][0]), previous)
                        with (
                            self.provider.session(readonly=True) as session,
                            session.read_snapshot(),
                        ):
                            self.assertIsNone(native.binding(session._connection, request.job_id))
                    self.provisioner.prepare_message_layout(request)
                    self.assertEqual(self.inventory(request)[1], serving[1])
                    self.assertEqual(self.seed(request, base).inherited_count, 2)
                    if phase != "seed":
                        self.reserve_apply(request, vectors[:1])
                        facet = base.facet_set.declarations[0]
                        self.complete_apply(
                            request,
                            tombstones=(
                                ProjectionSourceTombstone(
                                    vectors[0].message_id,
                                    vectors[0].message_id,
                                    facet.facet_id,
                                    facet.facet_declaration_digest,
                                ),
                            ),
                        )
                    if phase == "finalize":
                        # Precisely the live race: FINALIZE settles, then source
                        # growth prevents publication of that generation.
                        with (
                            patch.object(
                                coordination_type,
                                "reserve_promotion",
                                side_effect=RuntimeError("Source advanced"),
                            ),
                            self.assertRaisesRegex(RuntimeError, "Source advanced"),
                        ):
                            self.promote_native_fixture(request)
                    with self.provider.session() as session, session.transaction():
                        store = session.relevance_projections
                        current = store.get(request.job_id)
                        self.assertIsNone(current.inflight_operation)
                        invalid = store.invalidate(
                            job_id=current.job_id,
                            authorization_digest=current.authorization_digest,
                            expected_lifecycle_state=current.lifecycle_state,
                            expected_acquisition_generation=current.acquisition_generation,
                            expected_checkpoint_revision=current.checkpoint.revision,
                            expected_target_revision=current.checkpoint.target_revision,
                            now=NOW,
                        )
                    abandoned.append(
                        (request, invalid, vectors if phase == "seed" else vectors[1:])
                    )
                    self.assertEqual(self.inventory(first), serving)
                    self.assertEqual(
                        {item.message_id for item in self.search(query)},
                        {item.message_id for item in vectors},
                    )

        successor = self.successor(base, first.vector_space, generation=5)
        with patch.object(native, "execute_ddl", side_effect=AssertionError("Third-slot DDL")):
            self.provisioner.prepare_message_layout(successor)
            self.assertEqual(self.seed(successor, base).inherited_count, 2)
            self.publish(successor, vectors[:1])
            self.complete_apply(successor)
            promoted = self.promote_native_fixture(successor)
        current_binding, current_rows = self.inventory(successor)
        self.assertEqual(current_rows, serving[1])
        self.assertNotEqual(current_binding["slot"], serving[0]["slot"])
        self.assertEqual(current_binding["serving_revision"], 4)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=first.job_id), vectors)
            for request, invalid, historical in abandoned:
                self.assertEqual(session.relevance_projections.get(request.job_id), invalid)
                self.assertEqual(
                    session.message_vectors.read_page(job_id=request.job_id), historical
                )
        latest_query = replace(
            query,
            generation=promoted.as_promoted_base_generation(),
            authorization_digest=promoted.authorization_digest,
        )
        self.assertEqual(
            {item.message_id for item in self.search(latest_query)},
            {item.message_id for item in vectors},
        )


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleInvalidatedSlotTests(
    IsolatedOracleVectorFixture,
    NativeOracleVectorFixture,
    unittest.TestCase,
):
    engine_module = "branespace.data_layer.oracle"
    ready = oracle_slots.OracleNativeSlotTests.ready
    inventory = oracle_slots.OracleNativeSlotTests.inventory
    search = oracle_slots.OracleNativeSlotTests.search
    query_session = oracle_slots.OracleNativeSlotTests.query_session

    def test_unpublished_successor_never_supplies_candidates(self):
        first, query, vectors, base = self.ready(count=2)
        successor = self.successor(base, first.vector_space)
        self.provisioner.prepare_message_layout(successor)
        self.seed(successor, base)
        self.publish(successor, vectors[:1])
        self.assertEqual(
            {c.message_id for c in self.search(query)}, {v.message_id for v in vectors}
        )
        self.assertEqual(self.inventory(first), self.inventory(successor))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL required"
)
class PostgreSQLInvalidatedSlotTests(
    InvalidatedSlotContract,
    NativePostgreSQLVectorFixture,
    unittest.TestCase,
):
    engine_module = "branespace.data_layer.postgresql"
    ready = postgresql_slots.PostgreSQLNativeSlotTests.ready
    inventory = postgresql_slots.PostgreSQLNativeSlotTests.inventory
    search = postgresql_slots.PostgreSQLNativeSlotTests.search
    query_session = postgresql_slots.PostgreSQLNativeSlotTests.query_session
