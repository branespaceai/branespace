"""Oracle's configured-space and generation predicates on a local relational fixture."""

import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.relevance.vectors.records import SPACE_COLUMNS, space_values
from branespace.data_layer.oracle.models import embedding_spaces, message_vectors
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from tests.integration.relevance.storage.test_message_vectors import vector_space


def _read_row(connection, statement, parameters):
    binds = {str(i): value for i, value in enumerate(parameters, 1)}
    return connection.execute(statement, binds).fetchone()


class OracleNativeSpaceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.space = vector_space()
        self.table = embedding_spaces.table_name(self.space)
        self.event = str(uuid4())
        self.db.execute(
            "CREATE TABLE message_embedding_spaces(space_digest,table_name,ready_event_id)"
        )
        self.db.execute(
            "INSERT INTO message_embedding_spaces VALUES(?,?,?)",
            (self.space.digest, self.table, self.event),
        )

    def test_only_the_exact_configured_space_and_usable_index_are_ready(self):
        self.db.create_function(
            "SYS_CONTEXT",
            2,
            lambda context, name: (
                "QA" if (context, name) == ("USERENV", "CURRENT_SCHEMA") else None
            ),
        )
        self.db.execute(
            "CREATE TABLE all_indexes(owner,index_name,table_name,index_type,"
            "index_subtype,status,visibility)"
        )
        self.db.execute(
            "INSERT INTO all_indexes VALUES(?,?,?,?,?,?,?)",
            (
                "QA",
                self.table + "_A",
                self.table,
                "VECTOR",
                "INMEMORY_NEIGHBOR_GRAPH_HNSW",
                "VALID",
                "VISIBLE",
            ),
        )
        different_revision = ModelEmbeddingVectorSpace.from_payload(
            {**self.space.payload, "revision_id": "2"}
        )
        with patch.object(embedding_spaces, "row", _read_row):
            self.db.execute("PRAGMA query_only=ON")
            self.assertEqual(embedding_spaces.require_ready(self.db, self.space), self.event)
            with self.assertRaises(NativeVectorLayoutUnavailable):
                embedding_spaces.require_ready(self.db, different_revision)
            for change in (
                "DELETE FROM message_embedding_spaces",
                "UPDATE message_embedding_spaces SET ready_event_id=NULL",
                "UPDATE message_embedding_spaces SET table_name='unrelated'",
                "DELETE FROM all_indexes",
                "UPDATE all_indexes SET owner='OTHER'",
                "UPDATE all_indexes SET index_name='UNRELATED_A'",
                "UPDATE all_indexes SET table_name='UNRELATED'",
                "UPDATE all_indexes SET index_type='NORMAL'",
                "UPDATE all_indexes SET index_subtype='IVF'",
                "UPDATE all_indexes SET status='UNUSABLE'",
                "UPDATE all_indexes SET visibility='INVISIBLE'",
            ):
                with self.subTest(change=change):
                    self.db.execute("PRAGMA query_only=OFF")
                    self.db.execute("SAVEPOINT missing_fact")
                    self.db.execute(change)
                    self.db.execute("PRAGMA query_only=ON")
                    try:
                        with self.assertRaises(NativeVectorLayoutUnavailable):
                            embedding_spaces.require_ready(self.db, self.space)
                    finally:
                        self.db.execute("ROLLBACK TO missing_fact")
                        self.db.execute("RELEASE missing_fact")

    def test_shared_payload_requires_generation_membership_and_current_eligible_source(self):
        self.db.executescript(
            "CREATE TABLE relevance_vector_generations(job_id,space_digest);"
            f"CREATE TABLE relevance_vector_spaces(space_digest,{','.join(SPACE_COLUMNS)});"
            "CREATE TABLE relevance_message_vectors(job_id,message_id,facet_id,facet_digest,"
            "material_evidence_digest,artifact_digest);"
            "CREATE TABLE relevance_vector_message_versions(message_id,content_object_id);"
            "CREATE TABLE conversation_relevance_messages(message_id,content_object_id,eligible);"
            f'CREATE TABLE "{self.table}"(artifact_digest,vector_data)'
        )
        values = space_values(self.space)
        self.db.execute(
            f"INSERT INTO relevance_vector_spaces VALUES({','.join('?' for _ in values)})", values
        )
        empty, current, successor, missing = (str(uuid4()) for _ in range(4))
        self.db.executemany(
            "INSERT INTO relevance_vector_generations VALUES(?,?)",
            [(job, self.space.digest) for job in (empty, current, successor, missing)],
        )
        for message, version, eligible in (
            ("current", "v1", 1),
            ("next", "v1", 1),
            ("changed", "v2", 1),
            ("excluded", "v1", 0),
            ("missing", "v1", 1),
        ):
            self.db.execute(
                "INSERT INTO relevance_vector_message_versions VALUES(?,?)", (message, "v1")
            )
            self.db.execute(
                "INSERT INTO conversation_relevance_messages VALUES(?,?,?)",
                (message, version, eligible),
            )
            if message != "missing":
                self.db.execute(f'INSERT INTO "{self.table}" VALUES(?,?)', (message, b"vector"))
        memberships = [
            (current, "current"),
            (successor, "current"),
            (successor, "next"),
            (successor, "changed"),
            (successor, "excluded"),
            (missing, "missing"),
        ]
        self.db.executemany(
            "INSERT INTO relevance_message_vectors(job_id,message_id,facet_id,artifact_digest) "
            "VALUES(?,?,'message.text',?)",
            [(job, message, message) for job, message in memberships],
        )
        store = message_vectors.OracleMessageVectorStore(
            self.db,
            None,
            coordination=None,
            generations=SimpleNamespace(_artifacts=None),
            require_readable=lambda: None,
        )
        self.db.execute("PRAGMA query_only=ON")
        with patch.object(message_vectors, "row", _read_row):
            self.assertEqual(store.count(job_id=empty), 0)
            self.assertEqual(store.count(job_id=current), 1)
            self.assertEqual(store.count(job_id=successor), 2)
            with self.assertRaisesRegex(MessageVectorStorageError, "payload is unavailable"):
                store.count(job_id=missing)
