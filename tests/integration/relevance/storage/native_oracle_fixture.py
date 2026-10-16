"""Shared real-Job fixture for native Oracle vector preparation and indexing."""

import hashlib
import math
import random
import struct
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutRequest
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationRecord,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionPublicationState as Publication,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationRecord,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationState as Operation,
)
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

    def populated(self, *, count=16, dimensions=768):
        request, original, _ = self.prepared_request(count=count, dimensions=dimensions)
        self.provisioner.prepare_message_layout(request)
        rng = random.Random(417)
        vectors = []
        for i, item in enumerate(original):
            values = [rng.uniform(-0.01, 0.01) for _ in range(dimensions)]
            values[i % 8] = 1
            if i == 0:
                values = [1.0] + [0.0] * (dimensions - 1)
            norm = math.sqrt(sum(value * value for value in values))
            vectors.append(
                replace(
                    item,
                    vector_f32le=struct.pack(
                        f"<{dimensions}f", *(value / norm for value in values)
                    ),
                )
            )
        for offset in range(0, count, 32):
            self.publish(request, tuple(vectors[offset : offset + 32]))
        return request, tuple(vectors)

    def publish(self, request, vectors):
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=request.job_id,
                vector_space=request.vector_space,
                vectors=vectors,
                scope=scope,
            )

    def promote_native_fixture(self, request, *, build_index=True):
        """Test owner completes synthetic receipts through actual store methods.

        No model is called; this fixture does not replace production validation
        of provider receipts, source coverage, or grants.
        """
        with self.provider.session() as session, session.read_snapshot():
            target = session.relevance_projections.get(
                request.job_id
            ).checkpoint.target_corpus_revision
        publication = None
        for kind in (Kind.APPLY, Kind.FINALIZE) if target else (Kind.FINALIZE,):
            with self.provider.session() as session, session.transaction() as scope:
                store = session.relevance_projections
                parent = store.get(request.job_id)
                parent = store.begin_operation(
                    job_id=parent.job_id,
                    authorization_digest=parent.authorization_digest,
                    expected_acquisition_generation=parent.acquisition_generation,
                    expected_checkpoint_revision=parent.checkpoint.revision,
                    expected_target_revision=parent.checkpoint.target_revision,
                    operation_id=str(uuid4()),
                    operation_kind=kind,
                    from_revision=1 if kind is Kind.APPLY else target,
                    through_revision=target,
                    batch_digest="sha256:" + "4" * 64 if kind is Kind.APPLY else None,
                    now=NOW,
                )
                reserved = ProjectionOperationRecord(
                    request.job_id,
                    parent.inflight_operation,
                    "sha256:" + "5" * 64,
                    None,
                    Operation.RESERVED,
                    False,
                    0,
                    None,
                )
                session.relevance_journal.save(record=reserved, previous=None, scope=scope)
                if publication is None:
                    publication = ProjectionGenerationRecord(
                        request.job_id,
                        None,
                        reserved.operation.operation_id,
                        reserved.operation.operation_id,
                        Publication.BUILDING,
                        0,
                        False,
                        0,
                    )
                    session.relevance_generations.save(
                        record=publication, previous=None, scope=scope
                    )
            if kind is Kind.FINALIZE and build_index:
                self.provisioner.build_message_index(request)
            with self.provider.session() as session, session.transaction() as scope:
                response = b'{"synthetic_receipt":true}'
                completed = replace(
                    reserved, state=Operation.COMPLETED, revision=1, response_utf8=response
                )
                session.relevance_journal.save(record=completed, previous=reserved, scope=scope)
                advanced = replace(
                    publication,
                    last_operation_id=reserved.operation.operation_id,
                    state=Publication.READY if kind is Kind.FINALIZE else Publication.BUILDING,
                    indexed_through_revision=target,
                    revision=publication.revision + 1,
                )
                session.relevance_generations.save(
                    record=advanced, previous=publication, scope=scope
                )
                publication = advanced
                parent = session.relevance_projections.advance_checkpoint(
                    job_id=parent.job_id,
                    authorization_digest=parent.authorization_digest,
                    expected_acquisition_generation=parent.acquisition_generation,
                    expected_checkpoint_revision=parent.checkpoint.revision,
                    expected_target_revision=parent.checkpoint.target_revision,
                    operation_id=reserved.operation.operation_id,
                    operation_kind=kind,
                    batch_digest=reserved.operation.batch_digest,
                    indexed_through_revision=target,
                    coverage=Coverage.COMPLETE,
                    ranking_descriptor=parent.ranking_descriptor,
                    provider_receipt_digest="sha256:" + hashlib.sha256(response).hexdigest(),
                    now=NOW,
                )
        with self.provider.session() as session, session.transaction():
            for method in (
                session.relevance_projections.reserve_promotion,
                session.relevance_projections.promote,
            ):
                parent = method(
                    job_id=parent.job_id,
                    authorization_digest=parent.authorization_digest,
                    expected_acquisition_generation=parent.acquisition_generation,
                    expected_checkpoint_revision=parent.checkpoint.revision,
                    expected_target_revision=parent.checkpoint.target_revision,
                    now=NOW,
                )
        return parent
