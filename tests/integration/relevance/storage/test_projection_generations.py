"""Real selected-database publication, receipt and ancestry relationships."""

import re
import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorCandidate,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionGenerationRecord,
    ProjectionRetirementRecord,
    ProjectionSourceTombstone,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionPublicationState as State,
)
from branespace.kernel.ports.relevance.projection_journal import ProjectionJournalError
from branespace.kernel.ports.relevance.projection_journal import ProjectionOperationState as Journal
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.fixture import (
    IsolatedOracleVectorFixture,
    MySQLVectorFixture,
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

    def complete_batch(self, session, scope, completed, vectors=()):
        session.relevance_generations.complete_batch(
            job_id=completed.job_id,
            operation=completed.operation,
            message_sources=tuple(
                MessageVectorCandidate(item.message_id, item.content_object_id) for item in vectors
            ),
            record_sources=(),
            tombstones=(),
            scope=scope,
        )

    def advance(self, reserved, building, vectors=()):
        completed = self.complete(reserved)
        progressed = replace(
            building,
            revision=building.revision + 1,
            indexed_through_revision=reserved.operation.through_revision,
            last_operation_id=reserved.operation.operation_id,
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_journal.save(record=completed, previous=reserved, scope=scope)
            self.complete_batch(session, scope, completed, vectors)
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

    def freeze(self, job_id):
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(job_id)
            return store.freeze_after_unknown_provider_effect(
                job_id=job_id,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                expected_inflight_operation=parent.inflight_operation,
                terminal_provider_outcome_digest=RECOVERY_DIGEST,
                now=NOW,
            )

    def retire(self, job_id, *, digest=RECOVERY_DIGEST):
        record = ProjectionRetirementRecord(job_id, digest)
        with self.provider.session() as session, session.transaction() as scope:
            return session.relevance_generations.retire(record=record, scope=scope)

    def test_retirement_removes_derived_vectors_and_preserves_uncertain_history(self):
        reserved, building, space, vectors = self.initial(with_vectors=True)
        dispatched = self.dispatch(reserved)
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=reserved.job_id, vector_space=space, vectors=vectors, scope=scope
            )
        frozen = self.freeze(reserved.job_id)
        receipt = self.retire(reserved.job_id)
        self.assertEqual(self.retire(reserved.job_id), receipt)
        self.assertEqual(self.read(dispatched), dispatched)
        self.assertEqual(
            self.read_generation(reserved.job_id),
            replace(building, state=State.ABANDONED, revision=1),
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(reserved.job_id), frozen)
            self.assertEqual(session.message_vectors.count(job_id=reserved.job_id), 0)
            self.assertEqual(
                session.relevance_generations.get_retirement(job_id=reserved.job_id), receipt
            )
            for vector in vectors:
                self.assertIsNotNone(
                    session.structured_content.read(
                        brane_id=vector.message_id,
                        schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                        object_id=vector.content_object_id,
                        max_bytes=4096,
                    )
                )
        with self.assertRaises(ProjectionJournalError):
            self.save(self.complete(dispatched), dispatched)
        with self.assertRaises(ProjectionGenerationError):
            self.save_generation(building)
        with (
            self.provider.session() as session,
            session.transaction() as scope,
            self.assertRaises(MessageVectorStorageError),
        ):
            session.message_vectors.publish(
                job_id=reserved.job_id, vector_space=space, vectors=vectors, scope=scope
            )

    def test_retirement_preserves_existing_abort_when_core_never_received_it(self):
        reserved, building, _, _ = self.initial()
        aborted = replace(
            reserved,
            state=Journal.ABORTED,
            revision=1,
            recovery_request_digest=RECOVERY_DIGEST,
            response_utf8=RESPONSE,
        )
        self.save(aborted, reserved)
        abandoned = replace(building, state=State.ABANDONED, revision=1)
        self.save_generation(abandoned, building)
        self.freeze(reserved.job_id)
        self.retire(reserved.job_id)
        self.assertEqual(self.read(aborted), aborted)
        self.assertEqual(self.read_generation(reserved.job_id), abandoned)

    def test_retirement_never_invents_missing_generation_or_replaces_receipt(self):
        reserved, _, _ = self.fixture()
        with self.assertRaises(ProjectionGenerationError):
            self.retire(reserved.job_id)
        frozen = self.freeze(reserved.job_id)
        receipt = self.retire(reserved.job_id)
        self.assertIsNone(self.read_generation(reserved.job_id))
        self.assertIsNone(self.read(reserved))
        with self.assertRaises(ProjectionJournalError):
            self.save(reserved)
        with self.assertRaises(ProjectionGenerationError):
            self.retire(reserved.job_id, digest="sha256:" + "0" * 64)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(reserved.job_id), frozen)
            self.assertEqual(
                session.relevance_generations.get_retirement(job_id=reserved.job_id), receipt
            )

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

    def published_vectors(self):
        reserved, building, space, vectors = self.initial(with_vectors=True)
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=reserved.job_id, vector_space=space, vectors=vectors, scope=scope
            )
        finalized, ready = self.finalize(*self.advance(reserved, building, vectors))
        base = self.promote(finalized)
        return reserved, base, finalized, ready, space, vectors

    def reserve_seed(self, reserved, base, generation=2):
        selected = RelevanceHostProjectionJobMetadata.from_parts(
            **{
                **{
                    key: base.authorization.payload[key]
                    for key in (
                        "operation_route_digest",
                        "source_authority_id",
                        "source_corpus_id",
                        "privacy_scope_digest",
                        "tenant_scope_digest",
                        "source_plugin_id",
                        "provider_id",
                        "provider_plugin_id",
                        "provider_runtime_artifact_digest",
                        "embedding_target_digest",
                        "embedding_binding_digest",
                        "maintenance_authority_scope_digest",
                    )
                },
                "facet_set": base.facet_set,
                "ranking_descriptor": replace(base.ranking_descriptor, index_generation=generation),
                "target_generation": RelevanceHostProjectionGeneration(
                    generation,
                    base.authorization.target_generation.maintenance_route_digest,
                    base.ranking_descriptor.projection_space_digest,
                    base.as_promoted_base_generation().digest,
                ),
                "base_generation": base.as_promoted_base_generation(),
            }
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
        return seed, child

    def test_inheritance_rollback_idempotence_and_source_erasure_keep_logical_count(self):
        reserved, base, _, _, space, vectors = self.published_vectors()
        seed, child = self.reserve_seed(reserved, base)
        exact = dict(
            job_id=seed.job_id,
            base=base.as_promoted_base_generation(),
            operation=seed.operation,
            vector_space=space,
        )

        class Interrupted(Exception):
            pass

        with (
            self.assertRaises(Interrupted),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.relevance_generations.inherit_base(**exact, scope=scope)
            raise Interrupted()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.count(job_id=seed.job_id), 0)
            row = session.relevance_generations._row
            self.assertEqual(
                row("SELECT COUNT(*) AS n FROM relevance_base_inheritances", ())["n"], 0
            )

        completed = self.complete(seed)
        inherited = replace(
            child, indexed_through_revision=2, base_inheritance_complete=True, revision=1
        )
        with self.provider.session() as session, session.transaction() as scope:
            generations = session.relevance_generations
            receipt = generations.inherit_base(**exact, scope=scope)
            self.assertEqual(generations.inherit_base(**exact, scope=scope), receipt)
            self.assertEqual(receipt.inherited_count, 2)
            self.assertEqual(
                generations._row("SELECT COUNT(*) AS n FROM relevance_vector_payloads", ())["n"], 2
            )
            self.assertEqual(session.message_vectors.read_page(job_id=seed.job_id), vectors)
            session.relevance_journal.save(record=completed, previous=seed, scope=scope)
            generations.save(record=inherited, previous=child, scope=scope)

        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            for job in (base.job_id, seed.job_id):
                self.assertEqual(session.message_vectors.read_page(job_id=job), (vectors[1],))
            row = session.relevance_generations._row
            self.assertEqual(
                row("SELECT COUNT(*) AS n FROM relevance_vector_artifacts", ())["n"], 2
            )
            self.assertEqual(row("SELECT COUNT(*) AS n FROM relevance_vector_payloads", ())["n"], 1)
            retained = row("SELECT inherited_count FROM relevance_base_inheritances", ())
            self.assertEqual(retained["inherited_count"], 2)
        self.freeze(seed.job_id)
        self.retire(seed.job_id)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=base.job_id), (vectors[1],))

    def test_empty_published_generation_is_inherited_without_copying_payloads(self):
        reserved, building, space, _ = self.initial(with_vectors=True)
        finalized, _ = self.finalize(*self.advance(reserved, building))
        base = self.promote(finalized)
        seed, child = self.reserve_seed(reserved, base)
        completed = self.complete(seed)
        inherited = replace(
            child, indexed_through_revision=2, base_inheritance_complete=True, revision=1
        )
        with self.provider.session() as session, session.transaction() as scope:
            receipt = session.relevance_generations.inherit_base(
                job_id=seed.job_id,
                base=base.as_promoted_base_generation(),
                operation=seed.operation,
                vector_space=space,
                scope=scope,
            )
            self.assertEqual(receipt.inherited_count, 0)
            session.relevance_journal.save(record=completed, previous=seed, scope=scope)
            session.relevance_generations.save(record=inherited, previous=child, scope=scope)
            for job_id in (base.job_id, seed.job_id):
                self.assertEqual(session.message_vectors.count(job_id=job_id), 0)
            self.assertEqual(session.message_vectors.read_page(job_id=seed.job_id), ())
            self.assertEqual(
                session.relevance_generations._row(
                    "SELECT COUNT(*) AS n FROM relevance_vector_payloads", ()
                )["n"],
                0,
            )

    def test_tombstone_is_private_until_promotion_and_keeps_historical_membership(self):
        reserved, base, _, _, space, vectors = self.published_vectors()
        seed, child = self.reserve_seed(reserved, base)
        seeded = self.complete(seed)
        inherited = replace(
            child, indexed_through_revision=2, base_inheritance_complete=True, revision=1
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_generations.inherit_base(
                job_id=seed.job_id,
                base=base.as_promoted_base_generation(),
                operation=seed.operation,
                vector_space=space,
                scope=scope,
            )
            session.relevance_journal.save(record=seeded, previous=seed, scope=scope)
            session.relevance_generations.save(record=inherited, previous=child, scope=scope)
        self.settle(seeded)
        with self.provider.session() as session, session.transaction():
            parent = self.open_operation(
                session.relevance_projections,
                session.relevance_projections.get(seed.job_id),
                Kind.APPLY,
            )
        applying = replace(seed, operation=parent.inflight_operation)
        self.save(applying)
        applied = self.complete(applying)
        facet = parent.facet_set.declarations[0]
        tombstone = ProjectionSourceTombstone(
            vectors[0].message_id,
            vectors[0].message_id,
            facet.facet_id,
            facet.facet_declaration_digest,
        )
        progressed = replace(
            inherited,
            last_operation_id=applied.operation.operation_id,
            indexed_through_revision=3,
            revision=2,
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.relevance_journal.save(record=applied, previous=applying, scope=scope)
            args = dict(
                job_id=seed.job_id,
                operation=applied.operation,
                message_sources=(),
                record_sources=(),
                tombstones=(tombstone,),
                scope=scope,
            )
            session.relevance_generations.complete_batch(**args)
            session.relevance_generations.complete_batch(**args)
            with self.assertRaises(ProjectionGenerationError):
                session.relevance_generations.complete_batch(**{**args, "tombstones": ()})
            session.relevance_generations.save(record=progressed, previous=inherited, scope=scope)
            self.assertEqual(session.message_vectors.read_page(job_id=base.job_id), vectors)
            self.assertEqual(session.message_vectors.read_page(job_id=seed.job_id), (vectors[1],))
        finalized, _ = self.finalize(applied, progressed)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=base.job_id), vectors)
            self.assertEqual(
                session.relevance_projections.get(base.job_id).lifecycle_state, Lifecycle.PROMOTED
            )
        self.promote(finalized)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=base.job_id), vectors)
            self.assertEqual(session.message_vectors.read_page(job_id=seed.job_id), (vectors[1],))
            self.assertEqual(
                session.relevance_generations._row(
                    "SELECT COUNT(*) AS n FROM relevance_vector_payloads", ()
                )["n"],
                2,
            )

    def test_tombstone_only_batch_rejects_conflicting_retained_facet_identity(self):
        reserved, building, _, vectors = self.initial(with_vectors=True)
        completed = self.complete(reserved)
        self.save(completed, reserved)
        with self.provider.session() as session, session.transaction() as scope:
            parent = session.relevance_projections.get(building.job_id)
            facet = parent.facet_set.declarations[0]
            self._native(
                session,
                "INSERT INTO relevance_vector_facets(facet_digest,source_plugin_id,facet_id) VALUES (?,?,?)",
                (facet.facet_declaration_digest, "test.foreign.plugin", facet.facet_id),
            )
            with self.assertRaises(ProjectionGenerationError):
                session.relevance_generations.complete_batch(
                    job_id=reserved.job_id,
                    operation=completed.operation,
                    message_sources=(),
                    record_sources=(),
                    tombstones=(
                        ProjectionSourceTombstone(
                            vectors[0].message_id,
                            vectors[0].message_id,
                            facet.facet_id,
                            facet.facet_declaration_digest,
                        ),
                    ),
                    scope=scope,
                )
            self.assertEqual(
                session.relevance_generations._row(
                    "SELECT COUNT(*) AS n FROM relevance_vector_batch_completions", ()
                )["n"],
                0,
            )
        self.assertEqual(self.read_generation(reserved.job_id), building)


class SQLiteProjectionGenerationTests(
    ProjectionGenerationContract, SQLiteVectorFixture, unittest.TestCase
):
    engine = "sqlite"


class PostgreSQLProjectionGenerationTests(ProjectionGenerationContract, PostgreSQLVectorFixture):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleProjectionGenerationTests(
    ProjectionGenerationContract, IsolatedOracleVectorFixture, unittest.TestCase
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
