"""Real selected-database publication, receipt and ancestry relationships."""

import re
import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionGenerationRecord,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionPublicationState as State,
)
from branespace.kernel.ports.relevance.projection_journal import ProjectionOperationState as Journal
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.relevance.storage.test_projection_journal import (
    RECOVERY_DIGEST,
    RESPONSE,
    ProjectionJournalContract,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class ProjectionGenerationContract:
    fixture = ProjectionJournalContract.fixture
    retire_fixture_job = ProjectionJournalContract.retire_fixture_job
    open_operation = ProjectionJournalContract.open_operation
    save = ProjectionJournalContract.save
    read = ProjectionJournalContract.read
    complete = ProjectionJournalContract.complete
    dispatch = ProjectionJournalContract.dispatch
    settle = ProjectionJournalContract.settle

    def generation(self, reservation, *, base_job_id=None):
        return ProjectionGenerationRecord(
            reservation.job_id,
            base_job_id,
            reservation.operation.operation_id,
            reservation.operation.operation_id,
            State.BUILDING,
            0,
            False,
            0,
        )

    def initial(self, *, with_vectors=False):
        reserved, space, vectors = self.fixture(with_vectors=with_vectors)
        self.save(reserved)
        building = self.generation(reserved)
        self.save_generation(building)
        return reserved, building, space, vectors

    def save_generation(self, record, previous=None):
        with self.provider.session() as session, session.transaction() as scope:
            return session.relevance_generations.save(record=record, previous=previous, scope=scope)

    def read_generation(self, job_id):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.relevance_generations.get(job_id=job_id)

    def advance(self, reserved, building):
        completed = self.complete(reserved)
        progressed = replace(building, revision=1, indexed_through_revision=2)
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_journal.save(record=completed, previous=reserved, scope=scope)
            session.relevance_generations.save(record=progressed, previous=building, scope=scope)
        return completed, progressed

    def finalize(self, completed, progressed):
        self.settle(completed)
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = self.open_operation(store, store.get(progressed.job_id), Kind.FINALIZE)
        reserved = replace(
            completed,
            operation=parent.inflight_operation,
            revision=0,
            state=Journal.RESERVED,
            response_utf8=None,
            embedding_was_dispatched=False,
        )
        self.save(reserved)
        finalized = self.complete(reserved, response=b'{"synthetic_finalization":true}')
        ready = replace(
            progressed,
            last_operation_id=reserved.operation.operation_id,
            revision=progressed.revision + 1,
            state=State.READY,
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_journal.save(record=finalized, previous=reserved, scope=scope)
            session.relevance_generations.save(record=ready, previous=progressed, scope=scope)
        return finalized, ready

    def promote(self, finalized):
        self.settle(finalized)
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(finalized.job_id)
            for method in (store.reserve_promotion, store.promote):
                parent = method(
                    job_id=parent.job_id,
                    authorization_digest=parent.authorization_digest,
                    expected_acquisition_generation=parent.acquisition_generation,
                    expected_checkpoint_revision=parent.checkpoint.revision,
                    expected_target_revision=parent.checkpoint.target_revision,
                    now=NOW,
                )
            return parent

    def _native(self, session, statement, values=()):
        position = 0

        def marker(_):
            nonlocal position
            position += 1
            return {
                "sqlite": "?",
                "postgresql": "%s",
                "oracle": ":" + str(position),
                "mysql": "%(" + str(position) + ")s",
                "sqlserver": "%(" + str(position) + ")s",
            }[self.engine]

        return session.relevance_generations._execute(re.sub(r"\?", marker, statement), values)

    def test_publication_reopens_and_does_not_promote_core(self):
        reserved, building, _, _ = self.initial()
        self.assertEqual(self.read_generation(building.job_id), building)
        self.assertEqual(self.save_generation(building), building)
        completed, progressed = self.advance(reserved, building)
        finalized, ready = self.finalize(completed, progressed)
        self.assertEqual(self.read_generation(ready.job_id), ready)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            parent = session.relevance_projections.get(ready.job_id)
            self.assertEqual(parent.lifecycle_state, Lifecycle.ACTIVE)
            self.assertEqual(parent.inflight_operation, finalized.operation)
            self.assertIsNone(parent.promotion)
        self.promote(finalized)
        self.assertEqual(self.save_generation(ready, progressed), ready)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(replace(ready, state=State.BUILDING, revision=3), ready)

    def test_no_generation_without_exact_reserved_journal(self):
        reserved, _, _ = self.fixture()
        initial = self.generation(reserved)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(initial)
        self.save(reserved)
        for updates in (
            {"job_id": str(uuid4())},
            {"last_operation_id": str(uuid4())},
            {"created_operation_id": str(uuid4())},
            {"indexed_through_revision": 1},
            {"revision": 1},
            {"state": State.READY},
            {"base_job_id": str(uuid4())},
        ):
            with self.subTest(updates=updates), self.assertRaises(ProjectionGenerationError):
                self.save_generation(replace(initial, **updates))
        self.assertIsNone(self.read_generation(reserved.job_id))

    def test_progress_requires_completed_exact_operation(self):
        reserved, building, _, _ = self.initial()
        progressed = replace(building, indexed_through_revision=2, revision=1)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(progressed, building)
        dispatched = self.dispatch(reserved)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(progressed, building)
        completed = self.complete(dispatched)
        self.save(completed, dispatched)
        for updates in (
            {"indexed_through_revision": 1},
            {"indexed_through_revision": 3},
            {"state": State.READY},
        ):
            with self.subTest(updates=updates), self.assertRaises(ProjectionGenerationError):
                self.save_generation(replace(progressed, **updates), building)
        self.save_generation(progressed, building)
        self.assertEqual(self.read_generation(building.job_id), progressed)

    def test_stale_writer_preserves_progress_and_outer_transaction(self):
        reserved, building, _, _ = self.initial()
        _, progressed = self.advance(reserved, building)
        with self.provider.session() as session, session.transaction() as scope:
            with self.assertRaises(ProjectionGenerationError):
                session.relevance_generations.save(
                    record=replace(progressed, revision=2),
                    previous=building,
                    scope=scope,
                )
            self.assertEqual(session.relevance_generations.get(job_id=building.job_id), progressed)

    def test_vectors_journal_and_progress_commit_or_roll_back_together(self):
        reserved, building, space, vectors = self.initial(with_vectors=True)
        dispatched = self.dispatch(reserved)
        completed = self.complete(dispatched)
        progressed = replace(building, indexed_through_revision=2, revision=1)
        for interrupt in (True, False):
            try:
                with self.provider.session() as session, session.transaction() as scope:
                    session.message_vectors.publish(
                        job_id=building.job_id,
                        vector_space=space,
                        vectors=vectors,
                        scope=scope,
                    )
                    session.relevance_journal.save(
                        record=completed, previous=dispatched, scope=scope
                    )
                    session.relevance_generations.save(
                        record=progressed, previous=building, scope=scope
                    )
                    if interrupt:
                        raise RuntimeError("Synthetic pre-commit interruption")
            except RuntimeError as error:
                if not interrupt or str(error) != "Synthetic pre-commit interruption":
                    raise
            if interrupt:
                self.assertEqual(self.read_generation(building.job_id), building)
                self.assertEqual(self.read(dispatched), dispatched)
                with (
                    self.provider.session(readonly=True) as session,
                    session.read_snapshot(),
                    self.assertRaises(MessageVectorStorageError),
                ):
                    session.message_vectors.read_page(job_id=building.job_id)
        self.assertEqual(self.read_generation(building.job_id), progressed)
        self.assertEqual(self.read(completed), completed)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=building.job_id), vectors)

    def test_abort_is_retained_and_unresolved_cannot_authorize_abandonment(self):
        reserved, building, _, _ = self.initial()
        abandoned = replace(building, state=State.ABANDONED, revision=1)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(abandoned, building)
        aborted = replace(
            reserved,
            state=Journal.ABORTED,
            revision=1,
            recovery_request_digest=RECOVERY_DIGEST,
            response_utf8=RESPONSE,
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_journal.save(record=aborted, previous=reserved, scope=scope)
            session.relevance_generations.save(record=abandoned, previous=building, scope=scope)
        self.assertEqual(self.read_generation(building.job_id), abandoned)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(replace(abandoned, revision=2, state=State.BUILDING), abandoned)
        second, building2, _, _ = self.initial()
        dispatched = self.dispatch(second)
        unresolved = replace(
            dispatched,
            revision=2,
            state=Journal.EFFECT_UNRESOLVED,
            recovery_request_digest=RECOVERY_DIGEST,
            response_utf8=RESPONSE,
        )
        self.save(unresolved, dispatched)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(replace(building2, state=State.ABANDONED, revision=1), building2)
        self.assertEqual(self.read_generation(building2.job_id), building2)

    def test_seed_references_exact_published_base_without_copying_its_identity(self):
        reserved, building, _, _ = self.initial()
        finalized, ready = self.finalize(*self.advance(reserved, building))
        base = self.promote(finalized)
        selected = metadata(
            2,
            base=base.as_promoted_base_generation(),
            source_plugin_id=base.authorization.payload["source_plugin_id"],
        )
        with self.provider.session() as session, session.transaction() as scope:
            job = session.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
            )
            store = session.relevance_projections
            parent = store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=selected
                ),
                target_corpus_revision=3,
                now=NOW,
            )
            parent = store.acquire(
                job_id=job.id,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                now=NOW,
            )
            parent = store.begin_operation(
                job_id=job.id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=str(uuid4()),
                operation_kind=Kind.SEED,
                from_revision=0,
                through_revision=2,
                batch_digest=None,
                now=NOW,
            )
        seed = replace(reserved, job_id=job.id, operation=parent.inflight_operation)
        self.save(seed)
        child = self.generation(seed, base_job_id=base.job_id)
        self.save_generation(child)
        completed = self.complete(seed)
        materialized = replace(
            child, indexed_through_revision=2, inherited_state_materialized=True, revision=1
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_journal.save(record=completed, previous=seed, scope=scope)
            session.relevance_generations.save(record=materialized, previous=child, scope=scope)
        self.assertEqual(self.read_generation(job.id), materialized)
        self.assertEqual(self.read_generation(base.job_id), ready)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(
                replace(materialized, revision=2, inherited_state_materialized=False), materialized
            )

    def test_native_relationships_and_immutable_history(self):
        reserved, building, _, _ = self.initial()
        other, _, _ = self.fixture()
        self.save(other)
        statements = (
            (
                "INSERT INTO relevance_projection_generations (job_id,base_job_id,created_operation_id,"
                "last_operation_id,state,indexed_through_revision,inherited_state_materialized,revision) "
                "VALUES (?,NULL,?,?,'building',0,0,0)",
                (other.job_id, reserved.operation.operation_id, other.operation.operation_id),
            ),
            (
                "INSERT INTO relevance_projection_generations (job_id,base_job_id,created_operation_id,"
                "last_operation_id,state,indexed_through_revision,inherited_state_materialized,revision) "
                "VALUES (?,?,?,?,'building',0,0,0)",
                (
                    other.job_id,
                    str(uuid4()),
                    other.operation.operation_id,
                    other.operation.operation_id,
                ),
            ),
            (
                "UPDATE relevance_projection_generations SET base_job_id=? WHERE job_id=?",
                (str(uuid4()), building.job_id),
            ),
            (
                "UPDATE relevance_projection_generations SET revision=9 WHERE job_id=?",
                (building.job_id,),
            ),
            ("DELETE FROM relevance_projection_generations WHERE job_id=?", (building.job_id,)),
        )
        for statement, values in statements:
            with (
                self.provider.session() as session,
                session.transaction(),
                self.assertRaises(self.native_error),
                session.relevance_generations._atomic(),
            ):
                self._native(session, statement, values)
        self.assertEqual(self.read_generation(building.job_id), building)

    def test_writer_snapshot_and_record_shape_are_bounded(self):
        _, building, _, _ = self.initial()
        with self.provider.session() as session:
            with self.assertRaises(TransactionScopeError):
                session.relevance_generations.save(record=building, previous=None, scope=None)
            with self.assertRaises(TransactionScopeError):
                session.relevance_generations.get(job_id=building.job_id)
        for updates in (
            {"revision": True},
            {"revision": -1},
            {"base_job_id": building.job_id},
            {"indexed_through_revision": 2**53},
            {"inherited_state_materialized": True},
        ):
            with self.subTest(updates=updates), self.assertRaises(ProjectionGenerationError):
                replace(building, **updates)


class SQLiteProjectionGenerationTests(
    ProjectionGenerationContract, SQLiteVectorFixture, unittest.TestCase
):
    engine = "sqlite"


class PostgreSQLProjectionGenerationTests(ProjectionGenerationContract, PostgreSQLVectorFixture):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleProjectionGenerationTests(
    ProjectionGenerationContract, OracleVectorFixture, unittest.TestCase
):
    engine = "oracle"


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLProjectionGenerationTests(
    ProjectionGenerationContract, MySQLVectorFixture, unittest.TestCase
):
    engine = "mysql"


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerProjectionGenerationTests(
    ProjectionGenerationContract, SQLServerVectorFixture, unittest.TestCase
):
    engine = "sqlserver"
