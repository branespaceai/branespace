"""Bounded candidate payload hydration and selective artifact custody."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVectorCandidate,
    MessageVectorStorageError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.fixture import (
    IsolatedOracleVectorFixture,
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.relevance.storage.test_message_vectors import MessageVectorContract
from tests.integration.relevance.storage.test_projection_generations import (
    ProjectionGenerationContract,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


def candidates(vectors):
    return tuple(
        MessageVectorCandidate(item.message_id, item.content_object_id) for item in vectors
    )


class CandidateReadContract:
    fixture = MessageVectorContract.fixture
    retire_fixture_job = MessageVectorContract.retire_fixture_job
    publish = MessageVectorContract.publish

    def hydrate(self, job, space, selected):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.message_vectors.read_candidates(
                job_id=job, vector_space=space, candidates=selected
            )

    def test_sparse_selection_preserves_order_vectors_and_lexical_counts(self):
        job, space, vectors, _ = self.fixture(count=64, dimensions=768)
        for start in range(0, len(vectors), 32):
            self.publish(job, space, vectors[start : start + 32])
        selected = tuple(vectors[index] for index in (63, 0, 33, 31, 45, 12))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            before = session.relevance_projections.get(job)
            with patch.object(
                session.message_vectors, "read_page", side_effect=AssertionError("corpus paging")
            ):
                result = session.message_vectors.read_candidates(
                    job_id=job, vector_space=space, candidates=candidates(selected)
                )
            self.assertEqual(result, selected)
            self.assertEqual(session.relevance_projections.get(job), before)
        self.assertEqual(self.hydrate(job, space, candidates(selected)), selected)
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_missing_candidates_are_omitted_and_content_mismatch_fails(self):
        job, space, vectors, _ = self.fixture(count=3)
        self.publish(job, space, (vectors[0], vectors[2]))
        missing = MessageVectorCandidate(str(uuid4()), vectors[1].content_object_id)
        requested = (missing, *candidates(tuple(reversed(vectors))))
        self.assertEqual(self.hydrate(job, space, requested), (vectors[2], vectors[0]))
        wrong = replace(candidates(vectors)[0], content_object_id=vectors[1].content_object_id)
        with self.assertRaisesRegex(MessageVectorStorageError, "content differs"):
            self.hydrate(job, space, (candidates(vectors)[2], wrong))

    def test_exact_generation_and_space_required_even_when_dimensions_match(self):
        job, space, vectors, _ = self.fixture(count=1)
        self.publish(job, space, vectors)
        other = ModelEmbeddingVectorSpace.from_payload(
            {**space.payload, "model_id": "different-model-same-dimensions"}
        )
        for selected_job, selected_space in ((str(uuid4()), space), (job, other)):
            with (
                self.subTest(job_exists=selected_job == job),
                self.assertRaises(MessageVectorStorageError),
            ):
                self.hydrate(selected_job, selected_space, candidates(vectors))
        # Empty nomination needs no retained vector row, including an empty build.
        self.assertEqual(self.hydrate(str(uuid4()), space, ()), ())

    def test_archive_restore_and_source_deletion_control_candidate_visibility(self):
        job, space, vectors, conversation = self.fixture()
        self.publish(job, space, vectors)
        requested = candidates(vectors)
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.session.archived",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload={"session_id": conversation},
            )
            self.assertEqual(
                session.message_vectors.read_candidates(
                    job_id=job, vector_space=space, candidates=requested
                ),
                (),
            )
        self.assertEqual(self.hydrate(job, space, requested), ())
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.session.restored",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload={"session_id": conversation},
            )
        self.assertEqual(self.hydrate(job, space, requested), vectors)
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
        self.assertEqual(self.hydrate(job, space, requested), (vectors[1],))

    def test_writer_sees_own_changes_and_rollback_preserves_committed_candidates(self):
        job, space, vectors, _ = self.fixture()
        self.publish(job, space, (vectors[0],))
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.message_vectors.publish(
                job_id=job, vector_space=space, vectors=(vectors[1],), scope=scope
            )
            self.assertEqual(
                session.message_vectors.read_candidates(
                    job_id=job, vector_space=space, candidates=candidates(vectors)
                ),
                vectors,
            )
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            self.assertEqual(
                session.message_vectors.read_candidates(
                    job_id=job, vector_space=space, candidates=candidates(vectors)
                ),
                (vectors[1],),
            )
            raise RuntimeError("rollback")
        self.assertEqual(self.hydrate(job, space, candidates(vectors)), (vectors[0],))

    def test_maximum_vector_batch_and_lexical_term_bound_are_preserved(self):
        job, space, vectors, _ = self.fixture(count=32, dimensions=8192)
        terms = tuple(MessageLexicalTerm("b:" + format(i, "024x"), 32768) for i in range(2048))
        vectors = (
            replace(vectors[0], lexical_terms=terms),
            replace(vectors[1], lexical_terms=()),
            *vectors[2:],
        )
        self.publish(job, space, vectors)
        expected = tuple(reversed(vectors))
        self.assertEqual(self.hydrate(job, space, candidates(expected)), expected)

    def test_snapshot_and_bounded_unique_typed_input_required(self):
        job, space, vectors, _ = self.fixture(count=33)
        requested = candidates(vectors)
        with self.provider.session() as session:
            for values in ((), requested[:1]):
                with self.assertRaises(TransactionScopeError):
                    session.message_vectors.read_candidates(
                        job_id=job, vector_space=space, candidates=values
                    )
        for invalid in (requested, requested[:1] * 2, list(requested[:1]), (object(),), None):
            with (
                self.subTest(kind=type(invalid).__name__),
                self.assertRaises(MessageVectorStorageError),
            ):
                self.hydrate(job, space, invalid)
        for selected_job, selected_space in (("invalid", space), (job, None)):
            with self.assertRaises(MessageVectorStorageError):
                self.hydrate(selected_job, selected_space, ())


class SQLiteVectorCandidateTests(CandidateReadContract, SQLiteVectorFixture, unittest.TestCase):
    pass


class PostgreSQLVectorCandidateTests(CandidateReadContract, PostgreSQLVectorFixture):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleVectorCandidateTests(CandidateReadContract, OracleVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLVectorCandidateTests(CandidateReadContract, MySQLVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerVectorCandidateTests(
    CandidateReadContract, SQLServerVectorFixture, unittest.TestCase
):
    pass


class ArtifactPayloadCustodyContract:
    fixture = ProjectionGenerationContract.fixture
    retire_fixture_job = ProjectionGenerationContract.retire_fixture_job
    open_operation = ProjectionGenerationContract.open_operation
    save = ProjectionGenerationContract.save
    read = ProjectionGenerationContract.read
    complete = ProjectionGenerationContract.complete
    dispatch = ProjectionGenerationContract.dispatch
    settle = ProjectionGenerationContract.settle
    generation = ProjectionGenerationContract.generation
    initial = ProjectionGenerationContract.initial
    save_generation = ProjectionGenerationContract.save_generation
    complete_batch = ProjectionGenerationContract.complete_batch
    advance = ProjectionGenerationContract.advance
    freeze = ProjectionGenerationContract.freeze
    retire = ProjectionGenerationContract.retire

    def _publish(self, job, space, vectors):
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=job, vector_space=space, vectors=vectors, scope=scope
            )

    def _counts(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return tuple(
                session.relevance_generations._row("SELECT COUNT(*) AS n FROM " + table, ())["n"]
                for table in ("relevance_vector_artifacts", "relevance_vector_payloads")
            )

    def _next_apply(self, reserved, building, vectors):
        completed, progressed = self.advance(reserved, building, vectors)
        self.settle(completed)
        with self.provider.session() as session, session.transaction():
            store = session.relevance_projections
            parent = store.get(reserved.job_id)
            parent = store.coalesce_target(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_target_revision=parent.checkpoint.target_revision,
                target_corpus_revision=parent.checkpoint.target_corpus_revision + 1,
                now=NOW,
            )
            parent = self.open_operation(store, parent, Kind.APPLY)
        following = replace(reserved, operation=parent.inflight_operation)
        self.save(following)
        return following, progressed

    def test_replaced_private_payload_is_collected_atomically_before_retirement(self):
        reserved, building, space, vectors = self.initial(with_vectors=True)
        self._publish(reserved.job_id, space, vectors)
        following, _ = self._next_apply(reserved, building, vectors)
        changed = replace(
            vectors[0], vector_f32le=vectors[1].vector_f32le, lexical_terms=vectors[1].lexical_terms
        )
        with (
            self.assertRaisesRegex(RuntimeError, "Synthetic rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.message_vectors.publish(
                job_id=reserved.job_id, vector_space=space, vectors=(changed,), scope=scope
            )
            self.assertEqual(
                session.relevance_generations._row(
                    "SELECT COUNT(*) AS n FROM relevance_vector_payloads", ()
                )["n"],
                2,
            )
            raise RuntimeError("Synthetic rollback")
        self.assertEqual(self._counts(), (2, 2))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=reserved.job_id), vectors)
        self._publish(reserved.job_id, space, (changed,))
        self.assertEqual(self._counts(), (3, 2))
        dispatched = self.dispatch(following)
        frozen = self.freeze(reserved.job_id)
        self.retire(reserved.job_id)
        self.assertEqual(self._counts(), (3, 0))
        self.assertEqual(self.read(dispatched), dispatched)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(reserved.job_id), frozen)

    def _next_private_job(self, reserved):
        with self.provider.session() as session, session.transaction() as scope:
            store = session.relevance_projections
            old = store.get(reserved.job_id)
            store.invalidate(
                job_id=old.job_id,
                authorization_digest=old.authorization_digest,
                expected_lifecycle_state=old.lifecycle_state,
                expected_acquisition_generation=old.acquisition_generation,
                expected_checkpoint_revision=old.checkpoint.revision,
                expected_target_revision=old.checkpoint.target_revision,
                now=NOW,
            )
            selected = RelevanceHostProjectionJobMetadata.from_parts(
                **{
                    **{
                        key: old.authorization.payload[key]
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
                    "facet_set": old.facet_set,
                    "ranking_descriptor": replace(old.ranking_descriptor, index_generation=2),
                    "target_generation": RelevanceHostProjectionGeneration(
                        2,
                        old.maintenance_route_digest,
                        old.ranking_descriptor.projection_space_digest,
                        None,
                    ),
                    "base_generation": None,
                }
            )
            job = session.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
            )
            parent = store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=selected
                ),
                target_corpus_revision=2,
                now=NOW,
            )
            parent = store.acquire(
                job_id=job.id,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                now=NOW,
            )
            parent = self.open_operation(store, parent, Kind.APPLY)
        following = replace(reserved, job_id=job.id, operation=parent.inflight_operation)
        self.save(following)
        building = self.generation(following)
        self.save_generation(building)
        return following, building

    def test_replacement_and_retirement_preserve_another_jobs_private_payload(self):
        original, building, space, vectors = self.initial(with_vectors=True)
        self._publish(original.job_id, space, vectors)
        completed, _ = self.advance(original, building, vectors)
        self.settle(completed)
        following, building = self._next_private_job(original)
        self._publish(following.job_id, space, vectors)
        self.assertEqual(self._counts(), (2, 2))
        self._next_apply(following, building, vectors)
        changed = replace(
            vectors[0], vector_f32le=vectors[1].vector_f32le, lexical_terms=vectors[1].lexical_terms
        )
        self._publish(following.job_id, space, (changed,))
        self.assertEqual(self._counts(), (3, 3))
        self.freeze(following.job_id)
        self.retire(following.job_id)
        self.assertEqual(self._counts(), (3, 2))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_page(job_id=original.job_id), vectors)


class SQLiteArtifactPayloadCustodyTests(
    ArtifactPayloadCustodyContract, SQLiteVectorFixture, unittest.TestCase
):
    pass


class PostgreSQLArtifactPayloadCustodyTests(
    ArtifactPayloadCustodyContract, PostgreSQLVectorFixture
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleArtifactPayloadCustodyTests(
    ArtifactPayloadCustodyContract, IsolatedOracleVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLArtifactPayloadCustodyTests(
    ArtifactPayloadCustodyContract, MySQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerArtifactPayloadCustodyTests(
    ArtifactPayloadCustodyContract, SQLServerVectorFixture, unittest.TestCase
):
    pass
