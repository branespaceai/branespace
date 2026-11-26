"""Scoped provider publication in one real selected-database transaction."""

import hashlib
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.relevance.persistence.provider_state import (
    SelectedProjectionStateController,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorCandidate,
    MessageVectorSearch,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationRecord,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionPublicationState as Generation,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationRecord,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationState as Operation,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.fixture import (
    IsolatedOracleVectorFixture,
    MySQLVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.relevance.storage.test_projection_generations import (
    ProjectionGenerationContract,
)
from tests.integration.relevance.storage.test_projection_journal import (
    EXECUTE_DIGEST,
    RECOVERY_DIGEST,
    RESPONSE,
    ProjectionJournalContract,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class ProviderStateContract:
    fixture = ProjectionJournalContract.fixture
    open_operation = ProjectionJournalContract.open_operation
    # Keep the in-flight synthetic receipts until the disposable database is
    # removed; cleanup must not fabricate a recovery outcome to invalidate them.
    retire_fixture_job = ProjectionJournalContract.retire_fixture_job

    def arrange(self):
        self.reserved, self.space, self.vectors = self.fixture(with_vectors=True)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.parent = session.relevance_projections.get(self.reserved.job_id)
            self.history = session.history.require_current(None)
        self.authorized = True
        self.controller = self.bind()
        self.building = ProjectionGenerationRecord(
            self.reserved.job_id,
            None,
            self.reserved.operation.operation_id,
            self.reserved.operation.operation_id,
            Generation.BUILDING,
            0,
            False,
            0,
        )

    def bind(self, *, recovery=False, provider=None):
        def observe_current(session):
            if not self.authorized:
                raise ProjectionStorageUnavailable("Synthetic authority revoked.")
            self.assertEqual(session.require_observed_history(self.history), self.history)
            return session.relevance_projections.get(self.parent.job_id)

        return SelectedProjectionStateController(
            provider=self.provider if provider is None else provider,
            history=self.history,
            record=self.parent,
            request_digest=RECOVERY_DIGEST if recovery else EXECUTE_DIGEST,
            phase="recover_receipt" if recovery else "execute",
            observe_current=observe_current,
            vector_space=None if recovery else self.space,
            allowed_vectors=()
            if recovery
            else tuple(
                MessageVectorCandidate(item.message_id, item.content_object_id)
                for item in self.vectors
            ),
        )

    def reserve(self):
        def work(state):
            state.save_operation(self.reserved, previous=None)
            state.save_generation(self.building, previous=None)

        self.controller.with_transaction(work)

    def dispatch(self):
        self.dispatched = replace(
            self.reserved,
            state=Operation.EMBEDDING_DISPATCHED,
            embedding_was_dispatched=True,
            revision=1,
        )
        self.controller.with_transaction(
            lambda state: state.save_operation(self.dispatched, previous=self.reserved)
        )

    def finish(self, state):
        state.publish_vectors(self.vectors)
        completed = replace(
            self.dispatched, state=Operation.COMPLETED, response_utf8=RESPONSE, revision=2
        )
        progressed = replace(self.building, indexed_through_revision=2, revision=1)
        state.save_operation(completed, previous=self.dispatched)
        state.save_generation(progressed, previous=self.building)
        return completed, progressed

    def assert_not_published(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=self.reserved.job_id, operation_id=self.reserved.operation.operation_id
                ),
                self.dispatched,
            )
            self.assertEqual(
                session.relevance_generations.get(job_id=self.reserved.job_id), self.building
            )
            with self.assertRaises(MessageVectorStorageError):
                session.message_vectors.read_page(job_id=self.reserved.job_id)

    def bind_retirement(self, *, lookup=False):
        return SelectedProjectionStateController(
            provider=self.provider,
            history=self.history,
            record=self.parent,
            request_digest=RECOVERY_DIGEST,
            phase="abandon_generation",
            retirement_lookup=lookup,
            observe_current=lambda session: session.relevance_projections.get(self.parent.job_id),
        )

    def test_retirement_cannot_write_journal_or_acquire_vector_authority(self):
        self.arrange()
        self.reserve()
        self.dispatch()
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_transaction(lambda state: state.retire_generation())
        self.parent = ProjectionGenerationContract.freeze(self, self.reserved.job_id)
        retirement = self.bind_retirement()
        denied = (
            lambda state: state.save_operation(self.dispatched, previous=self.reserved),
            lambda state: state.save_generation(self.building, previous=None),
            lambda state: state.publish_vectors(self.vectors),
            lambda state: state.inherit_base(),
            lambda state: state.vector_count(),
        )
        for work in denied:
            with self.assertRaises(ProjectionStorageUnavailable):
                retirement.with_transaction(work)
        with self.assertRaises(ProjectionStorageUnavailable):
            retirement.with_snapshot(lambda state: state.retire_generation())
        self.assertIsNone(retirement.with_snapshot(lambda state: state.retirement()))
        receipt = retirement.with_transaction(lambda state: state.retire_generation())
        self.assertEqual(receipt.request_digest, RECOVERY_DIGEST)
        self.assertEqual(retirement.with_snapshot(lambda state: state.operation()), self.dispatched)
        self.assertEqual(retirement.with_snapshot(lambda state: state.retirement()), receipt)

    def test_retirement_lookup_opens_no_writer_and_cannot_fabricate_missing_receipt(self):
        self.arrange()
        self.parent = ProjectionGenerationContract.freeze(self, self.reserved.job_id)
        lookup = self.bind_retirement(lookup=True)
        self.assertIsNone(lookup.with_snapshot(lambda state: state.retirement()))
        with (
            patch.object(
                type(self.provider), "phase_session", side_effect=AssertionError("writer opened")
            ),
            self.assertRaises(ProjectionStorageUnavailable),
        ):
            lookup.with_transaction(lambda state: state.retire_generation())
        writer = self.bind_retirement()
        receipt = writer.with_transaction(lambda state: state.retire_generation())
        self.assertEqual(lookup.with_snapshot(lambda state: state.retirement()), receipt)
        self.assertIsNone(lookup.with_snapshot(lambda state: state.generation()))
        with self.assertRaises(ProjectionStorageUnavailable):
            SelectedProjectionStateController(
                provider=self.provider,
                history=self.history,
                record=self.parent,
                request_digest=RECOVERY_DIGEST,
                phase="abandon_generation",
                observe_current=lambda session: session.relevance_projections.get(
                    self.parent.job_id
                ),
                vector_space=self.space,
            )

    def test_vector_receipt_and_generation_publication_share_one_commit(self):
        self.arrange()
        self.reserve()
        self.dispatch()
        completed, progressed = self.controller.with_transaction(self.finish)
        reopened = self.bind()
        self.assertEqual(
            reopened.with_snapshot(lambda state: (state.operation(), state.generation())),
            (completed, progressed),
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.message_vectors.read_page(job_id=self.reserved.job_id), self.vectors
            )
            self.assertEqual(session.relevance_projections.get(self.reserved.job_id), self.parent)
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_facade_reuses_admitted_history_and_checks_both_callback_boundaries(self):
        self.arrange()
        with self.provider.session(readonly=True) as session:
            history_reader = type(session.history)
        checks = []
        observe_current = self.controller._observe_current

        def require(session):
            checks.append(session.require_observed_history(self.history))
            return observe_current(session)

        self.controller._observe_current = require
        with (
            patch.object(history_reader, "require_current", side_effect=AssertionError("reread")),
            patch.object(type(self.provider), "session", side_effect=AssertionError("legacy")),
        ):
            self.assertIsNone(self.controller.with_snapshot(lambda state: state.operation()))
            self.assertEqual(checks, [self.history] * 2)
            checks.clear()
            self.reserve()
            self.assertEqual(checks, [self.history] * 2)
            checks.clear()
            self.assertEqual(
                self.controller.with_snapshot(lambda state: state.operation()), self.reserved
            )
            self.assertEqual(checks, [self.history] * 2)

    def test_caught_foreign_vector_failure_rolls_back_earlier_publication(self):
        self.arrange()
        self.reserve()
        self.dispatch()

        def work(state):
            state.publish_vectors((self.vectors[0],))
            with self.assertRaises(ProjectionStorageUnavailable):
                state.publish_vectors((replace(self.vectors[1], message_id=str(uuid4())),))

        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_transaction(work)
        self.assert_not_published()

    def test_late_authority_revocation_rolls_back_vectors_receipt_and_progress(self):
        self.arrange()
        self.reserve()
        self.dispatch()

        def work(state):
            self.finish(state)
            self.authorized = False

        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_transaction(work)
        self.assert_not_published()

    def test_missing_malformed_or_changed_observation_fences_entry_and_release(self):
        self.arrange()

        class EqualImpostor:
            def __eq__(self, _other):
                return True

        changed = replace(self.parent, updated_at="2026-10-30T01:00:00+00:00")
        for observation in (None, EqualImpostor(), changed):
            for at_exit in (False, True):
                with self.subTest(observation=type(observation).__name__, at_exit=at_exit):
                    controller = self.bind()
                    observe_current = controller._observe_current
                    observed, effects = [], []

                    def observe(
                        session,
                        *,
                        acquire=observe_current,
                        observations=observed,
                        replacement=observation,
                        deny_at=2 if at_exit else 1,
                    ):
                        current = acquire(session)
                        observations.append(current)
                        return replacement if len(observations) == deny_at else current

                    def work(state, *, effects=effects):
                        effects.append("entered")
                        state.save_operation(self.reserved, previous=None)

                    controller._observe_current = observe
                    with self.assertRaises(ProjectionStorageUnavailable):
                        controller.with_transaction(work)
                    self.assertEqual(effects, ["entered"] if at_exit else [])
                    self.assertEqual(len(observed), 2 if at_exit else 1)
                    self.assertIsNone(self.bind().with_snapshot(lambda state: state.operation()))

    def test_failed_exit_observation_rolls_back_without_reusing_entry_facts(self):
        self.arrange()
        observe_current = self.controller._observe_current
        observed = []

        def observe(session):
            current = observe_current(session)
            observed.append(current)
            if len(observed) == 2:
                raise ValueError("Synthetic authority observation failure")
            return current

        self.controller._observe_current = observe
        with self.assertRaises(ProjectionStorageUnavailable):
            self.reserve()
        self.assertEqual(len(observed), 2)
        self.assertIsNone(self.bind().with_snapshot(lambda state: state.operation()))
        self.assertIsNone(self.bind().with_snapshot(lambda state: state.generation()))

    def test_changed_acquisition_fences_all_provider_calls(self):
        self.arrange()
        self.reserve()
        with self.provider.session() as session, session.transaction():
            session.relevance_projections.acquire(
                job_id=self.parent.job_id,
                authorization_digest=self.parent.authorization_digest,
                expected_lifecycle_state=self.parent.lifecycle_state,
                expected_acquisition_generation=self.parent.acquisition_generation,
                now=NOW,
            )
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_snapshot(lambda state: state.operation())

    def test_scope_readonly_lifetime_thread_and_nested_transactions_are_fenced(self):
        self.arrange()
        captured = self.controller.with_snapshot(lambda state: state)
        with self.assertRaises(ProjectionStorageUnavailable):
            captured.operation()
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_snapshot(
                lambda state: state.save_operation(self.reserved, previous=None)
            )
        for changed in (
            replace(self.reserved, job_id=str(uuid4())),
            replace(self.reserved, execute_request_digest=RECOVERY_DIGEST),
            replace(
                self.reserved, operation=replace(self.reserved.operation, operation_id=str(uuid4()))
            ),
        ):
            with self.assertRaises(ProjectionStorageUnavailable):
                self.controller.with_transaction(
                    lambda state, changed=changed: state.save_operation(changed, previous=None)
                )
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(ProjectionStorageUnavailable),
        ):
            executor.submit(self.controller.with_snapshot, lambda state: state.operation()).result()
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_transaction(
                lambda state: self.controller.with_snapshot(lambda other: None)
            )
        self.controller.require_outside_transaction()
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_transaction(
                lambda state: self.controller.require_outside_transaction()
            )
        self.controller.revoke()
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_snapshot(lambda state: state.operation())

    def test_dispatch_transition_cannot_be_repeated_or_skipped(self):
        self.arrange()
        self.reserve()
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_transaction(lambda state: state.publish_vectors(self.vectors))
        self.dispatch()
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_transaction(
                lambda state: state.save_operation(self.dispatched, previous=self.reserved)
            )
        self.controller.with_transaction(self.finish)

    def test_recovery_can_retain_uncertainty_without_model_or_vector_access(self):
        self.arrange()
        self.reserve()
        self.dispatch()
        recovery = self.bind(recovery=True)
        unresolved = replace(
            self.dispatched,
            state=Operation.EFFECT_UNRESOLVED,
            response_utf8=RESPONSE,
            recovery_request_digest=RECOVERY_DIGEST,
            revision=2,
        )
        with self.assertRaises(ProjectionStorageUnavailable):
            recovery.with_transaction(lambda state: state.publish_vectors(self.vectors))
        recovery.with_transaction(
            lambda state: state.save_operation(unresolved, previous=self.dispatched)
        )
        self.assertEqual(recovery.with_snapshot(lambda state: state.operation()), unresolved)
        self.assertEqual(
            recovery.with_snapshot(lambda state: state.operation_page()), (unresolved,)
        )


class SQLiteProviderStateTests(ProviderStateContract, SQLiteVectorFixture, unittest.TestCase):
    def test_provider_dml_cannot_be_acknowledged_by_a_later_repository_command(self):
        self.arrange()
        self.reserve()
        sessions = []
        observe_current = self.controller._observe_current

        def require(session):
            sessions.append(session)
            return observe_current(session)

        self.controller._observe_current = require
        for later_command in (False, True):
            with self.subTest(later_command=later_command):

                def work(state, *, later_command=later_command):
                    # Test-only access: providers receive no connection. Even a
                    # rolled-back unexpected write must not be washed away by
                    # the next legitimate idempotent repository command.
                    connection = sessions[-1]._connection
                    connection.execute("SAVEPOINT unexpected_provider_write")
                    connection.execute(
                        "UPDATE relevance_projection_operation_journal SET revision=revision "
                        "WHERE operation_id=?",
                        (self.reserved.operation.operation_id,),
                    )
                    connection.execute("ROLLBACK TO unexpected_provider_write")
                    connection.execute("RELEASE unexpected_provider_write")
                    if later_command:
                        state.save_operation(self.reserved, previous=None)

                with self.assertRaises(ProjectionStorageUnavailable):
                    self.controller.with_transaction(work)
                self.assertEqual(
                    self.bind().with_snapshot(lambda state: state.operation()), self.reserved
                )

    def test_caught_participant_uncertainty_cannot_be_masked_or_reused(self):
        self.arrange()
        native = self.provider

        class UncertainJournal:
            def __init__(self, journal):
                self.journal = journal

            def save(self, **kwargs):
                self.journal.save(**kwargs)
                raise TransactionCommitOutcomeUnknownError("Synthetic participant uncertainty")

        class UncertainSession:
            def __init__(self, session):
                self.session = session
                self.relevance_journal = UncertainJournal(session.relevance_journal)

            def __getattr__(self, name):
                return getattr(self.session, name)

        class UncertainProvider:
            @contextmanager
            def phase_session(self, **kwargs):
                with native.phase_session(**kwargs) as owner:

                    class UncertainOwner:
                        @contextmanager
                        def admitted_transaction(self):
                            with owner.admitted_transaction() as (session, scope, history):
                                yield UncertainSession(session), scope, history

                    yield UncertainOwner()

        for mask_with_error in (False, True):
            with self.subTest(mask_with_error=mask_with_error):
                controller = self.bind(provider=UncertainProvider())

                def work(state, *, mask=mask_with_error):
                    with self.assertRaises(TransactionCommitOutcomeUnknownError):
                        state.save_operation(self.reserved, previous=None)
                    if mask:
                        raise ValueError("Synthetic provider error after uncertainty")

                with self.assertRaises(TransactionCommitOutcomeUnknownError):
                    controller.with_transaction(work)
                self.assertTrue(controller.outcome_unknown)
                with self.assertRaises(ProjectionStorageUnavailable):
                    controller.with_snapshot(lambda state: state.operation())
                self.assertIsNone(self.bind().with_snapshot(lambda state: state.operation()))

    def test_uncertain_commit_is_retained_and_never_retried_by_controller(self):
        self.arrange()
        native = self.provider

        class UncertainProvider:
            @contextmanager
            def phase_session(self, **kwargs):
                with native.phase_session(**kwargs) as owner:

                    class UncertainOwner:
                        @contextmanager
                        def admitted_transaction(self):
                            with owner.admitted_transaction() as admitted:
                                yield admitted
                            raise TransactionCommitOutcomeUnknownError(
                                "Synthetic lost commit acknowledgement"
                            )

                    yield UncertainOwner()

        controller = self.bind(provider=UncertainProvider())
        with self.assertRaises(TransactionCommitOutcomeUnknownError):
            controller.with_transaction(
                lambda state: state.save_operation(self.reserved, previous=None)
            )
        self.assertTrue(controller.outcome_unknown)
        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(lambda state: state.operation())
        self.assertEqual(self.bind().with_snapshot(lambda state: state.operation()), self.reserved)


class PostgreSQLProviderStateTests(ProviderStateContract, PostgreSQLVectorFixture):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleProviderStateTests(
    ProviderStateContract, IsolatedOracleVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLProviderStateTests(ProviderStateContract, MySQLVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerProviderStateTests(ProviderStateContract, SQLServerVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeProviderPublicationTests(NativeOracleVectorFixture, unittest.TestCase):
    retire_fixture_job = ProjectionJournalContract.retire_fixture_job

    def open_provider_operation(self, request, kind, vectors=()):
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(request.job_id)
            parent = store.begin_operation(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=str(uuid4()),
                operation_kind=kind,
                from_revision=1 if kind is Kind.APPLY else 16,
                through_revision=16,
                batch_digest=EXECUTE_DIGEST if kind is Kind.APPLY else None,
                now=NOW,
            )
            history = session.history.require_current(None)

        def observe_current(selected):
            # Synthetic test authority only; actual worker grants are not wired
            # by this integrated persistence/index check.
            selected.history.require_current(history)
            return selected.relevance_projections.get(parent.job_id)

        controller = SelectedProjectionStateController(
            provider=self.provider,
            history=history,
            record=parent,
            request_digest=EXECUTE_DIGEST,
            phase="execute",
            observe_current=observe_current,
            vector_space=request.vector_space,
            allowed_vectors=tuple(
                MessageVectorCandidate(item.message_id, item.content_object_id) for item in vectors
            ),
        )
        reserved = ProjectionOperationRecord(
            request.job_id,
            parent.inflight_operation,
            EXECUTE_DIGEST,
            None,
            Operation.RESERVED,
            False,
            0,
            None,
        )
        return controller, reserved

    def settle(self, completed):
        # Only the test owner settles these explicitly synthetic receipts.
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(completed.job_id)
            store.advance_checkpoint(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=completed.operation.operation_id,
                operation_kind=completed.operation.operation_kind,
                batch_digest=completed.operation.batch_digest,
                indexed_through_revision=16,
                coverage=Coverage.COMPLETE,
                ranking_descriptor=parent.ranking_descriptor,
                provider_receipt_digest="sha256:" + hashlib.sha256(RESPONSE).hexdigest(),
                now=NOW,
            )

    def test_scoped_publication_feeds_native_index_and_exact_candidate_reads(self):
        request, vectors, _ = self.prepared_request(count=16)
        self.provisioner.prepare_message_layout(request)
        controller, reserved = self.open_provider_operation(request, Kind.APPLY, vectors)
        building = ProjectionGenerationRecord(
            request.job_id,
            None,
            reserved.operation.operation_id,
            reserved.operation.operation_id,
            Generation.BUILDING,
            0,
            False,
            0,
        )

        def reserve(state):
            state.save_operation(reserved, previous=None)
            state.save_generation(building, previous=None)

        controller.with_transaction(reserve)
        dispatched = replace(
            reserved,
            state=Operation.EMBEDDING_DISPATCHED,
            embedding_was_dispatched=True,
            revision=1,
        )
        controller.with_transaction(
            lambda state: state.save_operation(dispatched, previous=reserved)
        )
        completed = replace(
            dispatched, state=Operation.COMPLETED, response_utf8=RESPONSE, revision=2
        )
        progressed = replace(building, indexed_through_revision=16, revision=1)

        def publish(state):
            state.publish_vectors(vectors)
            state.save_operation(completed, previous=dispatched)
            state.save_generation(progressed, previous=building)

        controller.with_transaction(publish)
        self.settle(completed)
        controller.revoke()
        controller, reserved = self.open_provider_operation(request, Kind.FINALIZE)
        controller.with_transaction(lambda state: state.save_operation(reserved, previous=None))
        controller.require_outside_transaction()
        self.provisioner.build_message_index(request)
        completed = replace(reserved, state=Operation.COMPLETED, response_utf8=RESPONSE, revision=1)
        ready = replace(
            progressed,
            last_operation_id=reserved.operation.operation_id,
            state=Generation.READY,
            revision=2,
        )

        def finalize(state):
            state.save_operation(completed, previous=reserved)
            state.save_generation(ready, previous=progressed)

        controller.with_transaction(finalize)
        self.settle(completed)
        controller.revoke()
        with self.provider.session() as session, session.transaction():
            parent = session.relevance_projections.get(request.job_id)
            for method in (
                session.relevance_projections.reserve_promotion,
                session.relevance_projections.promote,
            ):
                parent = method(
                    job_id=parent.job_id,
                    authorization_digest=parent.authorization_digest,
                    expected_acquisition_generation=parent.acquisition_generation,
                    expected_checkpoint_revision=parent.checkpoint.revision,
                    expected_target_revision=parent.checkpoint.target_revision,
                    now=NOW,
                )
        query = MessageVectorSearch(
            parent.as_promoted_base_generation(),
            parent.authorization_digest,
            request.vector_space,
            vectors[0].vector_f32le,
            5,
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            nominated = session.message_vectors.search_native(query)
            hydrated = session.message_vectors.read_candidates(
                job_id=request.job_id, vector_space=request.vector_space, candidates=nominated
            )
            self.assertEqual(session.relevance_generations.get(job_id=request.job_id), ready)
        expected = {item.message_id: item for item in vectors}
        self.assertEqual(len(nominated), 5)
        self.assertEqual(hydrated, tuple(expected[item.message_id] for item in nominated))
        self.assertIn(vectors[0], hydrated)
        self.assertFalse((self.home / "data" / "plugins").exists())


class SQLiteRecordProviderStateTests(SQLiteVectorFixture, unittest.TestCase):
    reserve = ProviderStateContract.reserve
    dispatch = ProviderStateContract.dispatch
    finish = ProviderStateContract.finish
    retire_fixture_job = ProjectionJournalContract.retire_fixture_job
    open_operation = ProjectionJournalContract.open_operation

    def arrange(self):
        from tests.integration.relevance.runtime.test_selected_record_retrieval import (
            RecordVectorContract,
        )

        job_id, self.space, self.vectors, _ = RecordVectorContract.vectors_fixture(
            self, open_apply=False
        )
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(job_id)
            parent = store.acquire(
                job_id=job_id,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                now=NOW,
            )
            self.parent = self.open_operation(store, parent, Kind.APPLY)
            self.history = session.history.require_current(None)
        operation = self.parent.inflight_operation
        self.reserved = ProjectionOperationRecord(
            job_id, operation, EXECUTE_DIGEST, None, Operation.RESERVED, False, 0, None
        )
        self.building = ProjectionGenerationRecord(
            job_id,
            None,
            operation.operation_id,
            operation.operation_id,
            Generation.BUILDING,
            0,
            False,
            0,
        )
        self.controller = self.bind()
        self.addCleanup(self.controller.revoke)

    def bind(self, *, allowed=None):
        return SelectedProjectionStateController(
            provider=self.provider,
            history=self.history,
            record=self.parent,
            request_digest=EXECUTE_DIGEST,
            phase="execute",
            vector_space=self.space,
            allowed_records=tuple(row.source for row in self.vectors)
            if allowed is None
            else allowed,
            observe_current=lambda session: session.relevance_projections.get(self.parent.job_id),
        )

    def test_record_vectors_receipt_and_progress_commit_together(self):
        self.arrange()
        self.reserve()
        self.dispatch()
        completed, progressed = self.controller.with_transaction(self.finish)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.record_vectors.read_page(job_id=self.parent.job_id), self.vectors
            )
            self.assertEqual(
                session.relevance_generations.get(job_id=self.parent.job_id), progressed
            )
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=self.parent.job_id,
                    operation_id=self.reserved.operation.operation_id,
                ),
                completed,
            )

    def test_explicit_retirement_removes_record_vectors_and_preserves_content(self):
        self.arrange()
        self.reserve()
        self.dispatch()
        completed, _ = self.controller.with_transaction(self.finish)
        self.parent = ProjectionGenerationContract.freeze(self, self.parent.job_id)
        retirement = ProviderStateContract.bind_retirement(self)
        receipt = retirement.with_transaction(lambda state: state.retire_generation())
        self.assertEqual(receipt.job_id, self.parent.job_id)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_vectors.count(job_id=self.parent.job_id), 0)
            self.assertEqual(session.relevance_projections.get(self.parent.job_id), self.parent)
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=self.parent.job_id, operation_id=self.reserved.operation.operation_id
                ),
                completed,
            )
            for vector in self.vectors:
                source = vector.source
                self.assertIsNotNone(session.branes.get_brane(source.record_id))
                self.assertIsNotNone(session.branes.get_brane(source.version_id))

    def test_unsealed_record_facet_poison_rolls_back_the_whole_publication(self):
        self.arrange()
        self.reserve()
        self.dispatch()
        narrow = self.bind(allowed=(self.vectors[0].source,))
        self.addCleanup(narrow.revoke)

        def publish(state):
            state.publish_vectors((self.vectors[0],))
            with self.assertRaises(ProjectionStorageUnavailable):
                state.publish_vectors((self.vectors[1],))
            return "caught"

        with self.assertRaises(ProjectionStorageUnavailable):
            narrow.with_transaction(publish)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_vectors.count(job_id=self.parent.job_id), 0)
            self.assertEqual(
                session.relevance_generations.get(job_id=self.parent.job_id), self.building
            )
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=self.parent.job_id,
                    operation_id=self.reserved.operation.operation_id,
                ),
                self.dispatched,
            )
