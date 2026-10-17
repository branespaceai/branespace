"""Oracle-specific setup around the shared real-Job vector fixture."""

from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from tests.integration.relevance.native_vectors.fixture import NativeMessageVectorFixture
from tests.integration.relevance.storage.fixture import OracleVectorFixture


class NativeOracleVectorFixture(OracleVectorFixture, NativeMessageVectorFixture):
    def setUp(self):
        super().setUp()
        from branespace.data_layer.oracle.models.native_vector_layout import (
            INDEX_DIGEST,
            INDEX_KIND,
        )
        from branespace.data_layer.oracle.models.native_vector_provisioning import (
            OracleNativeVectorLayoutProvisioner,
        )

        self.index_kind = (INDEX_KIND, INDEX_DIGEST)
        self.revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.provisioner = OracleNativeVectorLayoutProvisioner(
            self.owner, self.runtime, self.revision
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
