"""Bounded candidate payload hydration and selective artifact custody."""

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
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorCandidate,
    MessageVectorStorageError,
)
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

    def test_missing_candidates_are_omitted_and_content_mismatch_fails(self):
        job, space, vectors, _ = self.fixture(count=3)
        self.publish(job, space, (vectors[0], vectors[2]))
        missing = MessageVectorCandidate(str(uuid4()), vectors[1].content_object_id)
        requested = (missing, *candidates(tuple(reversed(vectors))))
        self.assertEqual(self.hydrate(job, space, requested), (vectors[2], vectors[0]))
        wrong = replace(candidates(vectors)[0], content_object_id=vectors[1].content_object_id)
        with self.assertRaisesRegex(MessageVectorStorageError, "content differs"):
            self.hydrate(job, space, (candidates(vectors)[2], wrong))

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
