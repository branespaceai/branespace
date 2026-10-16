"""Shared real-Job fixture for native Oracle vector preparation and indexing."""

from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutRequest
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.integration.relevance.storage.test_message_vectors import MessageVectorContract


class NativeOracleVectorFixture(OracleVectorFixture):
    fixture = MessageVectorContract.fixture

    def setUp(self):
        super().setUp()
        from branespace.data_layer.oracle.models.native_vector_provisioning import (
            OracleNativeVectorLayoutProvisioner,
        )

        self.revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.provisioner = OracleNativeVectorLayoutProvisioner(
            self.owner, self.runtime, self.revision
        )

    def retire_fixture_job(self, job_id):
        with self.provider.session() as session, session.read_snapshot():
            active = session.relevance_projections.get(job_id).lifecycle_state.value == "active"
        if active:
            MessageVectorContract.retire_fixture_job(self, job_id)

    def prepared_request(self, *, dimensions=768, space=None, native=True, count=2):
        from branespace.data_layer.oracle.models.native_vector_layout import (
            INDEX_DIGEST,
            INDEX_KIND,
        )

        job, space, vectors, conversation = self.fixture(
            dimensions=dimensions,
            space=space,
            count=count,
            index_kind=(INDEX_KIND, INDEX_DIGEST) if native else None,
        )
        with self.provider.session() as session, session.transaction():
            record = session.relevance_projections.get(job)
            acquired = session.relevance_projections.acquire(
                job_id=job,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                now=NOW,
            )
        return (
            NativeVectorLayoutRequest(
                job, acquired.authorization_digest, acquired.acquisition_generation, space
            ),
            vectors,
            conversation,
        )

    def steps(self, request):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import rows

        with open_connection(self.owner) as connection:
            return rows(
                connection,
                "SELECT step,intent_event_id,completion_event_id FROM relevance_native_vector_steps "
                "WHERE job_id=:id ORDER BY step",
                {"id": request.job_id},
            )

    def publish(self, request, vectors):
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=request.job_id,
                vector_space=request.vector_space,
                vectors=vectors,
                scope=scope,
            )
