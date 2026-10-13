"""Durable host-index transitions through the selected Core session."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from sqlite3 import IntegrityError as SQLiteIntegrityError
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionJobAuthorization as Authorization,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionValidationError as Invalid,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.maintenance._fixtures import NOW, digest, metadata
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedProjectionContract:
    def runtime_service(self, session):
        return RuntimeService(
            runtime=session.runtime, events=session.events, transactions=session.transactions
        )

    def create(self, session, generation=1, *, target=0, **changes):
        description = metadata(generation, **changes)
        with session.transaction() as scope:
            job = self.runtime_service(session).create_job_in_current_transaction(
                scope=scope,
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=description.payload,
                actor_id="kernel.relevance.projection_maintenance",
            )
            return session.relevance_projections.create(
                scope=scope,
                authorization=Authorization.from_metadata(job_id=job.id, metadata=description),
                target_corpus_revision=target,
                now=NOW,
            )

    def fences(self, record):
        return dict(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            now=NOW,
        )

    def acquire(self, session, record):
        with session.transaction() as scope:
            if session.runtime.get_job(record.job_id).state is JobState.QUEUED:
                self.runtime_service(session).transition_job_in_current_transaction(
                    scope=scope,
                    job_id=record.job_id,
                    state=JobState.RUNNING,
                    actor_id="kernel.relevance.projection_maintenance",
                )
            return session.relevance_projections.acquire(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                now=NOW,
            )

    def finalize(self, session, record):
        with session.transaction():
            opened = session.relevance_projections.begin_operation(
                **self.fences(record),
                operation_id=str(uuid4()),
                operation_kind=Kind.FINALIZE,
                from_revision=record.checkpoint.indexed_through_revision,
                through_revision=record.checkpoint.indexed_through_revision,
                batch_digest=None,
            )
        with session.transaction():
            return session.relevance_projections.advance_checkpoint(
                **self.fences(opened),
                operation_id=opened.inflight_operation.operation_id,
                operation_kind=Kind.FINALIZE,
                batch_digest=None,
                indexed_through_revision=opened.checkpoint.indexed_through_revision,
                coverage=Coverage.COMPLETE,
                ranking_descriptor=opened.ranking_descriptor,
                provider_receipt_digest=digest("a"),
            )

    def promote(self, session, record):
        with session.transaction():
            reserved = session.relevance_projections.reserve_promotion(**self.fences(record))
            return session.relevance_projections.promote(**self.fences(reserved))

    def begin(self, session, record, kind=Kind.APPLY):
        with session.transaction():
            return session.relevance_projections.begin_operation(
                **self.fences(record),
                operation_id=str(uuid4()),
                operation_kind=kind,
                from_revision=1
                if kind is Kind.APPLY
                else record.checkpoint.indexed_through_revision,
                through_revision=record.checkpoint.target_corpus_revision,
                batch_digest=digest("d") if kind is Kind.APPLY else None,
            )

    def settle(self, session, opened, *, indexed, coverage):
        operation = opened.inflight_operation
        with session.transaction():
            return session.relevance_projections.advance_checkpoint(
                **self.fences(opened),
                operation_id=operation.operation_id,
                operation_kind=operation.operation_kind,
                batch_digest=operation.batch_digest,
                indexed_through_revision=indexed,
                coverage=coverage,
                ranking_descriptor=opened.ranking_descriptor,
                provider_receipt_digest=digest("a"),
            )

    def test_selected_empty_corpus_finalization_and_promotion_survive_reopen(self):
        with self.storage.session() as session:
            record = self.finalize(session, self.acquire(session, self.create(session)))
            promoted = self.promote(session, record)
            self.assertEqual(promoted.lifecycle_state, Lifecycle.PROMOTED)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(promoted.job_id), promoted)
            self.assertEqual(
                session.relevance_projections.get_promoted_for_route(
                    promoted.maintenance_route_digest
                ),
                promoted,
            )
            facts = tuple(
                event
                for event in session.events.list_events()
                if event.event_type == "kernel.job.created"
                and event.payload["job_id"] == promoted.job_id
            )
            self.assertEqual(len(facts), 1)
            self.assertEqual(facts[0].payload["payload"], metadata(1).payload)

    def test_foreign_create_scope_and_failed_job_creation_leave_no_partial_records(self):
        with self.storage.session() as session:
            with self.assertRaises(TransactionScopeError), session.transaction():
                session.relevance_projections.create(
                    scope=None,
                    authorization=Authorization.from_metadata(
                        job_id=str(uuid4()), metadata=metadata(1)
                    ),
                    target_corpus_revision=0,
                    now=NOW,
                )
            first = self.create(session)
            before = session.events.list_events()
            with self.assertRaises(Invalid):
                self.create(session, 2)
            self.assertEqual(session.events.list_events(), before)
            self.assertEqual(session.relevance_projections.list_recoverable(limit=10), (first,))

    def test_only_one_concurrent_acquisition_wins_its_expected_generation(self):
        with self.storage.session() as session:
            record = self.create(session)
        barrier = Barrier(2, timeout=5)

        def acquire(_):
            with self.storage.session() as session:
                barrier.wait()
                try:
                    return self.acquire(session, record).acquisition_generation
                except Invalid:
                    return "lost"

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(acquire, range(2)))
        self.assertCountEqual(outcomes, [1, "lost"])

    def test_foreign_projection_participant_cannot_enter_the_selected_writer(self):
        with self.storage.session() as session:
            first = self.create(session)
            with (
                patch.object(session.relevance_projections, "_connection", object()),
                self.assertRaises(TransactionScopeError),
            ):
                self.acquire(session, first)
            self.assertEqual(session.relevance_projections.get(first.job_id), first)

    def test_departed_acquisition_cannot_settle_a_current_operation(self):
        with self.storage.session() as session:
            opened = self.begin(session, self.acquire(session, self.create(session, target=2)))
            current = self.acquire(session, opened)
            with self.assertRaises(Invalid):
                self.settle(session, opened, indexed=2, coverage=Coverage.COMPLETE)
            self.assertEqual(session.relevance_projections.get(opened.job_id), current)
            settled = self.settle(session, current, indexed=2, coverage=Coverage.COMPLETE)
            self.assertEqual(settled.checkpoint.revision, 1)

    def test_failed_promotion_rolls_back_predecessor_retirement_with_successor(self):
        with self.storage.session() as session:
            first = self.promote(
                session, self.finalize(session, self.acquire(session, self.create(session)))
            )
            second = self.finalize(session, self.acquire(session, self.create(session, 2)))
            with self.assertRaisesRegex(RuntimeError, "outer rollback"), session.transaction():
                reserved = session.relevance_projections.reserve_promotion(**self.fences(second))
                session.relevance_projections.promote(**self.fences(reserved))
                raise RuntimeError("outer rollback")
            self.assertEqual(session.relevance_projections.get(first.job_id), first)
            self.assertEqual(session.relevance_projections.get(second.job_id), second)
            promoted = self.promote(session, second)
            self.assertEqual(
                session.relevance_projections.get(first.job_id).lifecycle_state,
                Lifecycle.INVALIDATED,
            )
            self.assertEqual(
                session.relevance_projections.get_latest_for_source(source_plugin_id="crm.records"),
                promoted,
            )

    def test_growth_during_finalize_retains_receipt_and_requires_later_coverage(self):
        with self.storage.session() as session:
            first = self.acquire(session, self.create(session, target=2))
            applied = self.settle(
                session, self.begin(session, first), indexed=2, coverage=Coverage.COMPLETE
            )
            opened = self.begin(session, applied, Kind.FINALIZE)
            with session.transaction():
                advanced = session.relevance_projections.coalesce_target(
                    job_id=opened.job_id,
                    authorization_digest=opened.authorization_digest,
                    expected_target_revision=opened.checkpoint.target_revision,
                    target_corpus_revision=3,
                    now=NOW,
                )
            lagging = self.settle(session, advanced, indexed=2, coverage=Coverage.LAGGING)
            self.assertIsNone(lagging.inflight_operation)
            self.assertEqual(lagging.checkpoint.provider_receipt_digest, digest("a"))
            with self.assertRaises(Invalid), session.transaction():
                session.relevance_projections.reserve_promotion(**self.fences(lagging))
            self.assertEqual(session.relevance_projections.get(first.job_id), lagging)

    def test_uncertain_operation_cannot_be_invalidated_replayed_or_replaced(self):
        with self.storage.session() as session:
            opened = self.begin(session, self.acquire(session, self.create(session, target=2)))
            with session.transaction():
                unknown = session.relevance_projections.freeze_after_unknown_provider_effect(
                    **self.fences(opened),
                    expected_lifecycle_state=Lifecycle.ACTIVE,
                    expected_inflight_operation=opened.inflight_operation,
                    terminal_provider_outcome_digest=digest("b"),
                )
            self.assertEqual(unknown.inflight_operation, opened.inflight_operation)
            self.assertEqual(session.relevance_projections.list_recoverable(limit=10), ())
            with self.assertRaises(Invalid):
                self.acquire(session, unknown)
            with self.assertRaises(Invalid), session.transaction():
                session.relevance_projections.invalidate(
                    **self.fences(unknown), expected_lifecycle_state=Lifecycle.OUTCOME_UNKNOWN
                )
            with self.assertRaises(Invalid):
                self.create(session, 2)
            self.assertEqual(session.relevance_projections.get(opened.job_id), unknown)

    def test_promoted_base_must_match_retained_lineage_before_successor_creation(self):
        with self.storage.session() as session:
            base = self.promote(
                session, self.finalize(session, self.acquire(session, self.create(session)))
            )
            proof = base.as_promoted_base_generation()
            with self.assertRaises(Invalid):
                self.create(session, 2, base=replace(proof, provider_receipt_digest=digest("f")))
            successor = self.create(session, 2, base=proof, runtime_character="4")
            self.assertEqual(successor.base_generation, proof)
            self.assertEqual(session.relevance_projections.get(base.job_id), base)

    def test_job_terminal_state_requires_matching_projection_terminal_state(self):
        with self.storage.session() as session:
            first = self.create(session)
            with self.assertRaises(self.database_violation), session.transaction():
                session.runtime.update_job_state(job_id=first.job_id, state=JobState.COMPLETED)
            self.assertEqual(session.runtime.get_job(first.job_id).state, JobState.QUEUED)
            promoted = self.promote(session, self.finalize(session, self.acquire(session, first)))
            with session.transaction():
                session.runtime.update_job_state(job_id=promoted.job_id, state=JobState.COMPLETED)
            self.assertEqual(session.relevance_projections.list_recoverable(limit=10), ())


class SQLiteSelectedProjectionTests(SelectedProjectionContract, unittest.TestCase):
    database_violation = SQLiteIntegrityError

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()


class PostgreSQLSelectedProjectionTests(SelectedProjectionContract, PostgreSQLRestoreFixture):
    def setUp(self):
        from psycopg import IntegrityError

        super().setUp()
        self.database_violation = IntegrityError
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)

    def test_native_coordination_never_opens_a_sqlite_database(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")):
            self.test_selected_empty_corpus_finalization_and_promotion_survive_reopen()

    def test_lost_checkpoint_commit_acknowledgement_does_not_repeat_its_mutation(self):
        with self.storage.session() as session:
            opened = self.begin(session, self.acquire(session, self.create(session, target=2)))
            execute = session._connection.execute
            attempts = []

            def lose_acknowledgement(statement, *args, **kwargs):
                result = execute(statement, *args, **kwargs)
                if statement == "COMMIT":
                    attempts.append(True)
                    raise OSError("synthetic commit acknowledgement lost")
                return result

            with (
                patch.object(session._connection, "execute", lose_acknowledgement),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
            ):
                self.settle(session, opened, indexed=2, coverage=Coverage.COMPLETE)
        self.assertEqual(attempts, [True])
        with self.storage.session() as session:
            retained = session.relevance_projections.get(opened.job_id)
            self.assertIsNone(retained.inflight_operation)
            self.assertEqual(retained.checkpoint.revision, 1)
            self.assertEqual(
                self.settle(session, opened, indexed=2, coverage=Coverage.COMPLETE), retained
            )

    def test_actual_archive_restore_preserves_inflight_work_and_rejects_departed_history(self):
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from branespace.data_layer.postgresql.runtime.retained import capture_retained_tail
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        self.history = self.enroll()
        self.storage = self.provider(self.history)
        with self.storage.session() as session:
            opened = self.begin(session, self.acquire(session, self.create(session)), Kind.FINALIZE)
            backup = session.events.list_events()[-1]
        namespace = self.bound_namespace(self.history)
        departed = namespace.drain()
        tools = DockerPostgreSQLTools(self.operator)
        archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "index.dump"
        with (
            namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, archive)
        # A post-backup completion is still reviewable after restoring the older
        # in-flight row. Neither restoring bytes nor new history repeats work.
        with self.provider(self.history, operator=True).session() as session:
            finalized = self.settle(session, opened, indexed=0, coverage=Coverage.COMPLETE)
            self.promote(session, finalized)
            with session.transaction() as scope:
                self.runtime_service(session).transition_job_in_current_transaction(
                    scope=scope,
                    job_id=opened.job_id,
                    state=JobState.COMPLETED,
                    actor_id="kernel.relevance.projection_maintenance",
                )
        with (
            namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            retained = capture_retained_tail(
                snapshot,
                backup_history_id=self.history.history_id,
                backup_event_id=backup.id,
                backup_event_sequence=backup.sequence,
            )
        self.assertIn(
            ("job", opened.job_id, "completed"),
            {(item.kind, item.record_id, item.state) for item in retained.review},
        )
        transition = replace(
            self.transition(self.history, departed),
            backup_event_id=backup.id,
            backup_event_sequence=backup.sequence,
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            tail_digest=retained.tail_digest,
            review_digest=retained.review_digest,
            exclusions_digest=retained.exclusions_digest,
        )
        with namespace.restoration(expected_history=self.history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, archive, artifact.archive_digest, artifact.fingerprint
            ) as replacement:
                self.assertEqual(replacement.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        self.assertNotEqual(current.history_id, self.history.history_id)
        with self.assertRaises(CoreStorageUnavailable), self.storage.session() as session:
            self.acquire(session, opened)
        with self.provider(current).session() as session:
            restored = session.relevance_projections.get(opened.job_id)
            self.assertEqual(restored, opened)
            self.assertEqual(session.runtime.get_job(opened.job_id).state, JobState.RUNNING)
            with self.assertRaises(Invalid):
                self.begin(session, restored, Kind.FINALIZE)
            self.assertEqual(session.relevance_projections.get(opened.job_id), restored)
