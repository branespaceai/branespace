"""Durable host-index transitions through the selected Core session."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from contextvars import copy_context
from dataclasses import replace
from pathlib import Path
from sqlite3 import IntegrityError as SQLiteIntegrityError
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.relevance.persistence.projections import (
    RelevanceProjectionStorage,
    projection_storage_owner,
)
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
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
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.maintenance._fixtures import NOW, digest, metadata
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedProjectionContract:
    def projection_owner(self):
        self.initialize_projection_owner()
        return RelevanceProjectionStorage(self.projection_home, storage_provider=self.storage)

    @contextmanager
    def observe_phase_owners(self):
        original = self.storage.phase_session
        opened = []

        @contextmanager
        def phase(_provider, **options):
            with original(**options) as owner:
                opened.append(owner)
                yield owner

        with patch.object(type(self.storage), "phase_session", phase):
            yield opened

    def test_boundaries_release_fresh_sessions_and_observe_committed_writes(self):
        storage = self.projection_owner()
        shared = projection_storage_owner(
            self.projection_home,
            shared=storage,
            storage_provider=self.storage,
            expected_history=storage.history,
        )
        with self.observe_phase_owners() as opened:
            with storage.read() as selected:
                first = selected.source.session
            self.assertTrue(opened[-1]._closed)
            self.assertIsNone(first.transactions._storage_phase)
            with shared.write() as selected:
                event = selected.source.events.append_in_current_transaction(
                    scope=selected.scope,
                    event_type="synthetic.phase.changed",
                    source="synthetic.test",
                    actor_id="test-user",
                    payload={"schema_version": 1, "nonce": str(uuid4())},
                )
            self.assertTrue(opened[-1]._closed)
            with storage.read() as selected:
                self.assertIsNot(selected.source.session, first)
                self.assertEqual(selected.source.events.get_event(event.id), event)
            self.assertEqual(len(opened), 3)
            self.assertTrue(all(owner._closed for owner in opened))
            with storage.read() as selected:
                self.assertIsNot(selected.source.session, first)
                self.assertEqual(selected.source.events.get_event(event.id), event)
            self.assertEqual(len(opened), 4)

    def test_shared_owner_rejects_missing_or_substituted_admission(self):
        storage = self.projection_owner()
        history_id = str(uuid4())
        foreign_history = replace(
            storage.history,
            history_id=history_id,
            identity=replace(storage.history.identity, history_id=history_id),
        )
        selected = dict(
            app_home=self.projection_home,
            shared=storage,
            storage_provider=self.storage,
            expected_history=storage.history,
        )
        with patch.object(
            RelevanceProjectionStorage, "__init__", side_effect=AssertionError("new owner opened")
        ):
            self.assertIs(projection_storage_owner(**selected), storage)
            for changed in (
                dict(app_home=self.projection_home / "foreign"),
                dict(shared=object()),
                dict(storage_provider=None),
                dict(storage_provider=object()),
                dict(expected_history=None),
                dict(expected_history=foreign_history),
            ):
                with (
                    self.subTest(changed=tuple(changed)),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    projection_storage_owner(**(selected | changed))

    def test_failed_read_releases_its_session_before_the_next_boundary(self):
        storage = self.projection_owner()
        with self.observe_phase_owners() as opened:
            with (
                self.assertRaisesRegex(RuntimeError, "synthetic read failure"),
                storage.read() as selected,
            ):
                previous = selected.source.session
                raise RuntimeError("synthetic read failure")
            self.assertTrue(opened[0]._closed)
            with storage.read() as selected:
                self.assertIsNot(selected.source.session, previous)
            self.assertEqual(len(opened), 2)

    def test_nested_and_foreign_thread_reads_have_distinct_owners(self):
        storage = self.projection_owner()

        def read():
            with storage.read() as selected:
                return selected.source.session

        with self.observe_phase_owners() as opened:
            first = read()
            with storage.read() as outer, storage.read() as inner:
                self.assertIsNot(outer.source.session, first)
                self.assertIsNot(inner.source.session, outer.source.session)
                self.assertIsNot(inner.source.session, first)
            context = copy_context()
            with ThreadPoolExecutor(max_workers=1) as pool:
                foreign = pool.submit(context.run, read).result(timeout=15)
            self.assertIsNot(foreign, first)
            self.assertIsNot(read(), first)
            self.assertEqual(len(opened), 5)
            self.assertTrue(all(owner._closed for owner in opened))

    def test_copied_context_cannot_retain_an_expired_read_owner(self):
        storage = self.projection_owner()
        with self.observe_phase_owners() as opened:
            with self.assertRaisesRegex(RuntimeError, "synthetic attempt failure"):
                with storage.read() as selected:
                    previous = selected.source.session
                context = copy_context()
                raise RuntimeError("synthetic attempt failure")
            self.assertTrue(opened[0]._closed)

            def read():
                with storage.read() as selected:
                    self.assertIsNot(selected.source.session, previous)

            context.run(read)
            self.assertEqual(len(opened), 2)
            self.assertTrue(all(owner._closed for owner in opened))

    def test_unknown_commit_is_not_replayed_or_given_a_reused_writer(self):
        storage = self.projection_owner()
        with self.observe_phase_owners() as opened:
            with storage.write():
                pass
            owner_type = type(opened[0])
            original = owner_type.admitted_transaction

            @contextmanager
            def uncertain(current_owner, **options):
                with original(current_owner, **options) as current:
                    yield current
                raise TransactionCommitOutcomeUnknownError("synthetic lost commit response")

            with (
                patch.object(owner_type, "admitted_transaction", uncertain),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                storage.write() as selected,
            ):
                event = selected.source.events.append_in_current_transaction(
                    scope=selected.scope,
                    event_type="synthetic.phase.uncertain",
                    source="synthetic.test",
                    actor_id="test-user",
                    payload={"schema_version": 1, "nonce": str(uuid4())},
                )
            writer = opened[1]
            self.assertTrue(writer._closed)
            with storage.write() as selected:
                self.assertEqual(selected.source.events.get_event(event.id), event)
            self.assertEqual(len(opened), 3)
            self.assertIsNot(opened[2], writer)

    def initialize_projection_owner(self):
        self.projection_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.storage.session() as session, session.transaction() as scope:
            return initialize_local_identity_in_session(session, scope=scope)

    def test_admitted_read_shares_history_only_within_its_owned_phase(self):
        self.initialize_projection_owner()
        with self.storage.phase_session(readonly=True) as owner:
            acquire = owner._acquire_current
            with patch.object(owner, "_acquire_current", wraps=acquire) as acquisitions:
                for _ in range(2):
                    with (
                        owner.admitted_read() as (session, history),
                        patch.object(
                            session.history,
                            "require_current",
                            side_effect=AssertionError("ordinary read"),
                        ),
                    ):
                        source = RelevanceSourceStorage(
                            session=session, expected_history=history, existing_snapshot=True
                        )
                        for _ in range(32):
                            self.assertEqual(session.require_observed_history(history), history)
                        source._require_current()
                        with self.assertRaises(CoreStorageUnavailable):
                            session.require_observed_history(
                                replace(
                                    history,
                                    identity=replace(history.identity, store_id=str(uuid4())),
                                )
                            )
                    # Once the phase ends, the exact same request must use a fresh read.
                    with (
                        patch.object(
                            session.history,
                            "require_current",
                            side_effect=AssertionError("ordinary read"),
                        ),
                        self.assertRaisesRegex(AssertionError, "ordinary read"),
                    ):
                        session.require_observed_history(history)
                self.assertEqual(acquisitions.call_count, 2)

    def test_admitted_read_rejects_replaced_native_transaction(self):
        # SQLite rejects the raw boundary; server engines end the owner.
        # Neither a denied replacement nor a completed replacement may pass.
        with (
            self.storage.phase_session(readonly=True) as owner,
            self.assertRaises(TransactionError),
            owner.admitted_read() as (session, _),
            suppress(Exception),
        ):
            # Driver rollback can be a no-op with SQL Server's autocommit
            # transport, even while our explicit SQL transaction is active.
            cursor = session._connection.cursor()
            try:
                cursor.execute("ROLLBACK")
            finally:
                cursor.close()

    def test_explicit_read_completion_withholds_return_when_confirmation_fails(self):
        with self.storage.phase_session(readonly=True) as owner:
            reader = owner._confirmation_factory()
            with (
                patch.object(owner, "_confirmation_factory", return_value=reader),
                patch.object(
                    reader, "observe_current", side_effect=CoreStorageUnavailable("changed")
                ),
                self.assertRaisesRegex(CoreStorageUnavailable, "changed"),
                owner.admitted_read_with_completion(),
            ):
                pass

    def test_admitted_read_preserves_private_identity_check(self):
        identity = self.initialize_projection_owner()
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, history),
        ):
            source = RelevanceSourceStorage(
                session=session, expected_history=history, existing_snapshot=True
            )
            with (
                patch.object(
                    session.local_identity,
                    "read",
                    return_value=replace(identity, principal_id=str(uuid4())),
                ),
                self.assertRaisesRegex(CoreStorageUnavailable, "authority changed"),
            ):
                source._require_current()

    def test_admitted_read_cannot_outlive_owner_thread_or_oauth_restriction(self):
        with self.storage.phase_session(readonly=True) as owner:
            with ThreadPoolExecutor(max_workers=1) as pool:

                def foreign_read():
                    with owner.admitted_read():
                        self.fail("A foreign thread acquired the read owner")

                with self.assertRaises(TransactionScopeError):
                    pool.submit(foreign_read).result(timeout=10)
            with owner.admitted_read():
                pass
        with self.assertRaises(TransactionScopeError), owner.admitted_read():
            self.fail("A closed owner was reused")
        for restriction in ("restrict_to_oauth_refresh", "restrict_to_oauth_source_reads"):
            with self.storage.phase_session(readonly=True) as restricted:
                getattr(restricted, restriction)()
                with self.assertRaises(TransactionScopeError), restricted.admitted_read():
                    self.fail("A restricted OAuth owner released a generic session")

    def test_projection_read_uses_phase_history_without_rebuilding_it(self):
        self.initialize_projection_owner()
        with self.storage.session(readonly=True) as session:
            history_type = type(session.history)
        storage = RelevanceProjectionStorage(self.projection_home, storage_provider=self.storage)
        with (
            patch.object(
                history_type,
                "require_current",
                side_effect=AssertionError("duplicate history read"),
            ),
            storage.read() as selected,
        ):
            self.assertEqual(selected.source.history, storage.history)
            selected.source._require_current()

    def test_read_owner_pin_cannot_replace_configured_or_initial_history(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, current),
        ):
            self.assertEqual(current, history)
            self.assertEqual(session.require_observed_history(history), history)
        for changed in (
            replace(history, identity=replace(history.identity, store_id=str(uuid4()))),
            replace(history, anchor_id=str(uuid4()), anchor_digest="a" * 64),
        ):
            with (
                self.subTest(history=changed),
                self.assertRaises(CoreStorageUnavailable),
                self.storage.phase_session(readonly=True, expected_history=changed) as owner,
                owner.admitted_read(),
            ):
                self.fail("The caller replaced configured or initial history")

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
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()

    def test_ordinary_projection_read_owns_one_visibility_cut(self):
        from contextlib import contextmanager

        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        storage = self.projection_owner()
        original, acquisitions = SQLiteConnectionOwner.connection, []

        @contextmanager
        def borrow(owner, **options):
            acquisitions.append(owner)
            with original(owner, **options) as connection:
                yield connection

        with patch.object(SQLiteConnectionOwner, "connection", borrow), storage.read() as selected:
            self.assertEqual(selected.source.history, storage.history)
            self.assertIsNotNone(selected.source.principal)
        self.assertEqual(len(acquisitions), 1)
        self.assertFalse(selected.read_completed_unchanged())

    def test_failed_physical_read_cleanup_withholds_completion_and_preserves_body_error(self):
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        initial = self.projection_owner()
        with initial.read(confirm_completion=True) as healthy:
            self.assertFalse(healthy.read_completed_unchanged())
        self.assertTrue(healthy.read_completed_unchanged())

        for body_error in (None, LookupError("original projection read failure")):
            with self.subTest(body_failed=body_error is not None):
                owner = SQLiteConnectionOwner(self.storage.path)
                provider = replace(self.storage, connection_owner=owner)
                storage = RelevanceProjectionStorage(
                    self.projection_home,
                    storage_provider=provider,
                    expected_history=initial.history,
                )
                try:
                    expected = ConversationStorageError if body_error is None else LookupError
                    with (
                        patch.object(
                            SQLiteUnitOfWork,
                            "retire",
                            side_effect=RuntimeError("synthetic logical cleanup failure"),
                        ),
                        self.assertRaises(expected) as caught,
                        storage.read(confirm_completion=True) as selected,
                    ):
                        self.assertFalse(selected.read_completed_unchanged())
                        if body_error is not None:
                            raise body_error
                    if body_error is not None:
                        self.assertIs(caught.exception, body_error)
                    self.assertFalse(selected.read_completed_unchanged())
                    self.assertGreater(owner.state().cleanup_failures, 0)
                    with self.assertRaises(ConversationStorageError), storage.read():
                        self.fail("Fenced storage released another projection read")
                finally:
                    with self.assertRaises(CoreStorageUnavailable):
                        owner.close()
                    self.assertEqual(owner.state().owned, 0)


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
