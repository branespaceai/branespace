"""Bounded candidate hydration through each selected database's typed session."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVectorCandidate,
    MessageVectorStorageError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.relevance.storage.test_message_vectors import MessageVectorContract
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
