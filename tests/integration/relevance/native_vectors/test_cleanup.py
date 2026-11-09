"""Atomic binding retirement preserves shared native objects and original uncertainty."""

import importlib
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutUnavailable,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.storage.fixture import IsolatedOracleVectorFixture
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.relevance.storage.test_projection_generations import (
    ProjectionGenerationContract,
)
from tests.integration.relevance.storage.test_projection_journal import RECOVERY_DIGEST
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class NativeCleanupContract:
    def retired_native(self, *, canonical=True, unresolved_index=False, populated=None):
        if populated is None:
            first, vectors = self.populated(count=16)
            self.promote_native_fixture(first)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                base = session.relevance_projections.get(first.job_id)
            request = self.successor(base, first.vector_space)
            self.provisioner.prepare_message_layout(request)
            self.seed(request, base)
            self.publish(request, vectors[:1])
            self.complete_apply(request)
        else:
            request, vectors = populated
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            coordination_type = type(session.relevance_projections)
        advance = coordination_type.advance_checkpoint
        journal = importlib.import_module(
            self.engine_module + ".models.native_vector_journal"
        ).LayoutJournal
        settle = journal.settle

        def settle_index(owner, step):
            if unresolved_index and step == "index":
                raise RuntimeError("Synthetic unconfirmed finalization")
            return settle(owner, step)

        def lose_finalize(store, **values):
            if values["operation_kind"] is Kind.FINALIZE:
                raise RuntimeError("Synthetic unconfirmed finalization")
            return advance(store, **values)

        with (
            patch.object(coordination_type, "advance_checkpoint", lose_finalize),
            patch.object(journal, "settle", settle_index),
            self.assertRaisesRegex(
                NativeVectorLayoutOutcomeUnknown if unresolved_index else RuntimeError,
                "requires exact catalog reconciliation"
                if unresolved_index
                else "Synthetic unconfirmed finalization",
            ) as failure,
        ):
            self.promote_native_fixture(request)
        if unresolved_index:
            self.assertIs(type(failure.exception.__cause__), RuntimeError)
            self.assertEqual(str(failure.exception.__cause__), "Synthetic unconfirmed finalization")
        frozen = ProjectionGenerationContract.freeze(self, request.job_id)
        retirement = ProjectionRetirementRecord(request.job_id, RECOVERY_DIGEST)
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_generations.retire(record=retirement, scope=scope)
            if not canonical:
                return request, retirement, frozen, None, vectors
            event = session.relevance_projections.append_abandonment(
                scope=scope,
                record=frozen,
                failure_id=str(uuid4()),
                failure_revision=1,
                request_digest=retirement.request_digest,
                provider_receipt_digest="sha256:" + "6" * 64,
                provider_runtime_artifact_digest="sha256:" + "7" * 64,
            )
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            if session.runtime.get_job(request.job_id).state is JobState.QUEUED:
                runtime.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=request.job_id,
                    state=JobState.RUNNING,
                    actor_id="kernel.operational.operator",
                )
            runtime.transition_job_in_current_transaction(
                scope=scope,
                job_id=request.job_id,
                state=JobState.FAILED,
                actor_id="kernel.operational.operator",
            )
        return request, retirement, frozen, event, vectors

    def binding_inventory(self, request):
        module = importlib.import_module(self.engine_module + ".models.native_vector_provisioning")
        with module.open_connection(self.owner) as connection:
            selected = module.binding(connection, request.job_id)
            name = module.layout_name(selected["origin_job_id"])
            statement = f'SELECT message_id,artifact_digest FROM "{name}" ORDER BY message_id'
            if self.engine_module.endswith("postgresql"):
                records = connection.execute(statement).fetchall()
            else:
                records = module.read_rows(connection, statement)
            return selected, tuple((r["message_id"], r["artifact_digest"]) for r in records)

    @contextmanager
    def retirement_fault(self, *, after=False, refuse=False):
        """Fail inside the writer, or lose an actually committed native reply."""
        module = importlib.import_module(self.engine_module + ".models.native_vector_provisioning")
        events = getattr(module, "PostgreSQLEventStore", None) or module.OracleEventStore
        append = events.append
        calls = []

        def append_event(store, **values):
            if values["event_type"] == "kernel.storage.native_vector_binding.retired.v1":
                calls.append("binding_retired")
                if refuse:
                    raise AssertionError("Cleanup must not repeat its binding mutation")
                raise RuntimeError("Synthetic binding retirement failure")
            return append(store, **values)

        custody = self.provisioner._retirement_custody

        @contextmanager
        def lost_commit_custody(request):
            with custody(request) as owner:
                if owner is None:
                    yield None
                    return
                connection, _, _ = owner
                method = "execute" if self.engine_module.endswith("postgresql") else "commit"
                native = getattr(type(connection), method)

                def dispatch(selected, *args, **kwargs):
                    result = native(selected, *args, **kwargs)
                    committed = method == "commit" or (args and args[0] == "COMMIT")
                    if selected is connection and committed:
                        calls.append("native_commit")
                        raise RuntimeError("Synthetic lost binding commit acknowledgement")
                    return result

                # Keep exact native/UOW identity unchanged. Preliminary custody
                # lookup has completed; only this connection's COMMIT loses its reply.
                with patch.object(type(connection), method, dispatch):
                    yield owner

        if after:
            with patch.object(self.provisioner, "_retirement_custody", lost_commit_custody):
                yield calls
        else:
            with patch.object(events, "append", append_event):
                yield calls

    def test_closed_operator_port_retires_binding_and_preserves_shared_objects(self):
        request, retirement, frozen, abandonment, vectors = self.retired_native()
        previous = self.steps(request)
        manifest = self.native_manifest()
        selected, rows = self.binding_inventory(request)
        original_rows = rows
        self.assertEqual(len(rows), len(vectors))
        self.assertEqual(len(previous), 3)
        receipt = self.provisioner.retire_message_binding(retirement)
        self.assertEqual(receipt.job_id, request.job_id)
        self.assertEqual(receipt.request_digest, retirement.request_digest)
        with self.retirement_fault(refuse=True) as calls:
            self.assertEqual(self.provisioner.retire_message_binding(retirement), receipt)
        self.assertEqual(calls, [])
        self.assertEqual(self.steps(request), previous)
        self.assertEqual(self.native_manifest(), manifest)
        current, rows = self.binding_inventory(request)
        self.assertEqual(current["current_revision"], selected["current_revision"])
        self.assertFalse(current["ready"])
        self.assertEqual(
            rows, tuple(row for row in original_rows if row[0] != vectors[0].message_id)
        )
        self.assertFalse(self.provisioner.inspect_message_retirement(retirement).binding_present)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(request.job_id), frozen)
            self.assertEqual(session.relevance_projections.read_abandonment(frozen), abandonment)
            self.assertIsNotNone(
                session.structured_content.read(
                    brane_id=vectors[0].message_id,
                    schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                    object_id=vectors[0].content_object_id,
                    max_bytes=4096,
                )
            )

    def test_lost_commit_reply_reconciles_without_repeating_binding_mutation(self):
        request, retirement, frozen, _, vectors = self.retired_native()
        original_rows = self.binding_inventory(request)[1]
        previous = self.steps(request)
        manifest = self.native_manifest()
        with (
            self.retirement_fault(after=True) as calls,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.provisioner.retire_message_binding(retirement)
        self.assertEqual(calls, ["native_commit"])
        state = self.provisioner.inspect_message_retirement(retirement)
        self.assertFalse(state.binding_present)
        self.assertTrue(state.completion_event_id)
        self.assertEqual(
            self.binding_inventory(request)[1],
            tuple(row for row in original_rows if row[0] != vectors[0].message_id),
        )
        with self.retirement_fault(refuse=True) as calls:
            receipt = self.provisioner.retire_message_binding(retirement, reconcile_only=True)
        self.assertEqual(calls, [])
        self.assertEqual(receipt.completion_event_id, state.completion_event_id)
        self.assertEqual(self.steps(request), previous)
        self.assertEqual(self.native_manifest(), manifest)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(request.job_id), frozen)

    def test_failed_binding_writer_rolls_back_rows_state_and_receipt(self):
        request, retirement, *_ = self.retired_native()
        previous = self.binding_inventory(request)
        self.assertGreater(len(previous[1]), 0)
        steps = self.steps(request)
        with (
            self.retirement_fault() as calls,
            self.assertRaisesRegex(RuntimeError, "Synthetic binding retirement failure"),
        ):
            self.provisioner.retire_message_binding(retirement)
        self.assertEqual(calls, ["binding_retired"])
        self.assertEqual(self.binding_inventory(request), previous)
        state = self.provisioner.inspect_message_retirement(retirement)
        self.assertTrue(state.binding_present)
        self.assertIsNone(state.completion_event_id)
        with (
            self.retirement_fault(refuse=True) as calls,
            self.assertRaises(NativeVectorLayoutUnavailable),
        ):
            self.provisioner.retire_message_binding(retirement, reconcile_only=True)
        self.assertEqual(calls, [])
        self.assertEqual(self.steps(request), steps)
        # Explicitly requested cleanup may start again after proved rollback.
        self.assertIsNotNone(self.provisioner.retire_message_binding(retirement))

    def test_active_and_promoted_generations_cannot_be_cleaned(self):
        request, _vectors = self.populated(count=16)
        retirement = ProjectionRetirementRecord(request.job_id, RECOVERY_DIGEST)
        for promoted in (False, True):
            with self.subTest(promoted=promoted):
                if promoted:
                    self.promote_native_fixture(request)
                previous = self.steps(request)
                inventory = self.binding_inventory(request)
                with (
                    self.retirement_fault(refuse=True),
                    self.assertRaises(NativeVectorLayoutUnavailable),
                ):
                    self.provisioner.retire_message_binding(retirement)
                self.assertEqual(self.steps(request), previous)
                self.assertEqual(self.binding_inventory(request), inventory)

    def test_logical_provider_receipt_alone_cannot_authorize_binding_cleanup(self):
        request, retirement, *_ = self.retired_native(canonical=False)
        previous = self.steps(request)
        with self.retirement_fault(refuse=True), self.assertRaises(NativeVectorLayoutUnavailable):
            self.provisioner.retire_message_binding(retirement)
        self.assertEqual(self.steps(request), previous)

    def test_foreign_request_or_history_cannot_retire_binding(self):
        request, retirement, *_ = self.retired_native()
        previous = self.steps(request)
        inventory = self.binding_inventory(request)
        with self.retirement_fault(refuse=True), self.assertRaises(NativeVectorLayoutUnavailable):
            self.provisioner.retire_message_binding(
                replace(retirement, request_digest="sha256:" + "a" * 64)
            )
        foreign = replace(
            self.revision, identity=replace(self.revision.identity, store_id=str(uuid4()))
        )
        with (
            patch.object(self.provisioner, "_revision", foreign),
            self.retirement_fault(refuse=True),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.provisioner.retire_message_binding(retirement)
        self.assertEqual(self.steps(request), previous)
        self.assertEqual(self.binding_inventory(request), inventory)

    def test_dependent_view_survives_binding_retirement(self):
        request, retirement, *_ = self.retired_native()
        previous = self.steps(request)
        self.create_dependent_view(request)
        self.assertIsNotNone(self.provisioner.retire_message_binding(retirement))
        self.assertEqual(self.steps(request), previous)
        self.assertEqual(self.read_dependent_view(), ())

    def test_unconfirmed_preparation_remains_unknown_after_binding_retirement(self):
        request, retirement, frozen, *_ = self.retired_native(unresolved_index=True)
        previous = self.steps(request)
        self.assertIsNone(
            next(item for item in previous if item["step"] == "index")["completion_event_id"]
        )
        self.assertIsNotNone(self.provisioner.retire_message_binding(retirement))
        self.assertEqual(self.steps(request), previous)
        self.assertTrue(self.native_manifest()[0]["indexed"])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(request.job_id), frozen)

    def test_retirement_of_old_binding_preserves_reassigned_successor(self):
        first, vectors = self.populated(count=2)
        self.promote_native_fixture(first)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get(first.job_id)
        abandoned = self.successor(base, first.vector_space)
        self.provisioner.prepare_message_layout(abandoned)
        self.seed(abandoned, base)
        self.publish(abandoned, vectors[:1])
        self.complete_apply(abandoned)
        _, retirement, frozen, _, _ = self.retired_native(populated=(abandoned, vectors[:1]))
        receipt = self.provisioner.retire_message_binding(retirement)
        old, _ = self.binding_inventory(abandoned)
        successor = self.successor(
            base, first.vector_space, generation=base.authorization.target_generation.generation + 2
        )
        self.provisioner.prepare_message_layout(successor)
        self.seed(successor, base)
        self.publish(successor, vectors[1:])
        self.complete_apply(successor)
        self.promote_native_fixture(successor)
        current = self.binding_inventory(successor)
        self.assertEqual(old["slot"], current[0]["slot"])
        self.assertGreater(current[0]["current_revision"], old["serving_revision"])
        self.assertTrue(current[0]["ready"])
        self.assertEqual(len(current[1]), 2)
        previous = self.steps(first), self.steps(abandoned), self.steps(successor)
        for reconcile_only in (False, True):
            with self.retirement_fault(refuse=True) as calls:
                self.assertEqual(
                    self.provisioner.retire_message_binding(
                        retirement, reconcile_only=reconcile_only
                    ),
                    receipt,
                )
            self.assertEqual(calls, [])
            self.assertEqual(self.binding_inventory(successor), current)
        self.assertEqual(
            (self.steps(first), self.steps(abandoned), self.steps(successor)), previous
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(abandoned.job_id), frozen)


class PostgreSQLNativeCleanupTests(
    NativeCleanupContract, NativePostgreSQLVectorFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.postgresql"

    def create_dependent_view(self, request):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.models.native_vector_layout import layout_name

        with open_connection(self.owner) as connection:
            connection.execute(
                sql.SQL("CREATE VIEW cleanup_external_view AS SELECT message_id FROM {}").format(
                    sql.Identifier(layout_name(request.job_id))
                )
            )

    def read_dependent_view(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.owner) as connection:
            return tuple(connection.execute("SELECT * FROM cleanup_external_view").fetchall())

    def native_manifest(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.native_catalog import read_native_objects

        with open_connection(self.owner) as connection:
            return read_native_objects(connection)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeCleanupTests(
    NativeCleanupContract, NativeOracleVectorFixture, IsolatedOracleVectorFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.oracle"

    def create_dependent_view(self, request):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.models.native_vector_layout import layout_name

        with open_connection(self.owner) as connection:
            execute(
                connection,
                f'CREATE VIEW cleanup_external_view AS SELECT message_id FROM "{layout_name(request.job_id)}"',
            )

    def read_dependent_view(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import rows

        with open_connection(self.owner) as connection:
            return rows(connection, "SELECT * FROM cleanup_external_view")

    def native_manifest(self):
        from branespace.data_layer.oracle.database.catalog import read_native_objects
        from branespace.data_layer.oracle.database.connection import open_connection

        with open_connection(self.owner) as connection:
            return read_native_objects(connection)[0]
