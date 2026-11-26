"""Configured conversation embedding spaces and rebuilt Memory generations survive recovery."""

import os
import unittest

from branespace.data_layer.oracle.agents.composition.provider import OracleConversationProofProvider
from branespace.data_layer.oracle.agents.memory.native_layout import layout_name as memory_table
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.statements import execute, rows
from branespace.data_layer.oracle.models.embedding_spaces import table_name
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
)
from branespace.data_layer.oracle.models.native_vector_provisioning import (
    OracleNativeVectorLayoutProvisioner,
)
from branespace.data_layer.oracle.models.native_vector_values import from_native
from tests.integration.memory.revectorization_storage import (
    test_oracle_native_provisioning as rebuilt,
)
from tests.integration.relevance.native_vectors.fixture import NativeMessageVectorFixture
from tests.integration.substrate.restore.oracle_native.fixture import NativeOracleRecoveryFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE


@unittest.skipUnless(
    ORACLE_AVAILABLE and os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"),
    "requires disposable Oracle with a Data Pump directory",
)
class OracleRebuildRecoveryTests(NativeOracleRecoveryFixture, unittest.TestCase):
    prepared_request = rebuilt.OracleMemoryNativeProvisioningTests.prepared_request
    publish = rebuilt.OracleMemoryNativeProvisioningTests.publish
    commit_vectors = rebuilt.OracleMemoryNativeProvisioningTests.commit_vectors
    ready_index_request = rebuilt.OracleMemoryNativeProvisioningTests.ready_index_request

    def test_promoted_memory_generation_survives_replacement(self):
        request, owner, ready = self.ready_index_request()
        self.provisioner.build_rebuild_index(request)
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.promote_rebuild(owner=owner, job_id=request.job_id, scope=scope)
        table = memory_table(request.job_id)
        with open_connection(self.operator) as connection:
            before = rows(
                connection, f'SELECT memory_id,vector_data FROM "{table}" ORDER BY memory_id'
            )
        self.begin_recovery()
        artifact = self.capture()
        self.assertEqual(self.manifest()[0]["family"], "memory-rebuild")
        self.assertEqual(self.manifest()[0]["partitions"], 8)
        with open_connection(self.operator) as connection:
            execute(connection, f'DELETE FROM "{table}"')
            connection.commit()
        current = self.restore(artifact)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                rows(connection, f'SELECT memory_id,vector_data FROM "{table}" ORDER BY memory_id'),
                before,
            )
        provider = OracleConversationProofProvider(
            self.runtime, self.initialization_identity.store_id, expected_history=current
        )
        self.addCleanup(provider.close)
        with provider.session(readonly=True) as session, session.read_snapshot():
            snapshot = session.memory_corpus.snapshot(owner=owner)
            self.assertEqual(snapshot.generation, ready.target)
            profile = session.memory_corpus.native_search_profile(
                owner=owner, generation_pin=ready.target.generation_pin
            )
            found = session.memory_corpus.search_native(
                owner=owner,
                generation_pin=ready.target.generation_pin,
                high_water_sequence=snapshot.high_water_sequence,
                exclude_causal_id="excluded",
                profile=profile,
                query_f32le=from_native(before[0]["vector_data"]),
                limit=32,
            )
            self.assertEqual({v.item.memory_id for v in found}, {v["memory_id"] for v in before})


@unittest.skipUnless(
    ORACLE_AVAILABLE and os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"),
    "requires disposable Oracle with a Data Pump directory",
)
class OracleMessageRecoveryTests(
    NativeOracleRecoveryFixture, NativeMessageVectorFixture, unittest.TestCase
):
    def retire_fixture_job(self, job_id):
        if not hasattr(self, "history"):
            NativeMessageVectorFixture.retire_fixture_job(self, job_id)

    def test_indexed_message_space_and_vector_bytes_survive_replacement(self):
        self.index_kind = (INDEX_KIND, INDEX_DIGEST)
        self.provisioner = OracleNativeVectorLayoutProvisioner(
            self.operator, self.runtime, self.revision
        )
        request, vectors = self.populated(count=16)
        self.promote_native_fixture(request)
        self.begin_recovery()
        artifact = self.capture()
        (saved,) = self.manifest()
        table = table_name(request.vector_space)
        self.assertEqual(
            (saved["family"], saved["table"], saved["identity"], saved["indexed"]),
            ("message-space", table, request.vector_space.digest, True),
        )
        with open_connection(self.operator) as connection:
            execute(connection, f'DELETE FROM "{table}"')
            connection.commit()
        self.restore(artifact)
        with open_connection(self.operator) as connection:
            actual = rows(connection, f'SELECT message_id,vector_data FROM "{table}"')
        self.assertEqual(
            {v["message_id"]: from_native(v["vector_data"]) for v in actual},
            {v.message_id: v.vector_f32le for v in vectors},
        )
