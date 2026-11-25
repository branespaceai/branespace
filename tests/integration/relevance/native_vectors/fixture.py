"""Shared real-Job fixture for native Oracle vector preparation and indexing."""

import hashlib
import math
import random
import struct
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVectorCandidate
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
from tests.integration.relevance.storage.test_message_vectors import MessageVectorContract


class NativeMessageVectorFixture:
    fixture = MessageVectorContract.fixture

    def successor(self, base, space, *, generation=None, transform_metadata=None):
        if generation is None:
            generation = base.authorization.target_generation.generation + 1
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
                    base.maintenance_route_digest,
                    base.ranking_descriptor.projection_space_digest,
                    base.as_promoted_base_generation().digest,
                ),
                "base_generation": base.as_promoted_base_generation(),
            }
        )
        if transform_metadata is not None:
            selected = transform_metadata(selected)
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
                target_corpus_revision=base.checkpoint.indexed_through_revision + 1,
                now=NOW,
            )
            parent = store.acquire(
                job_id=job.id,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                now=NOW,
            )
        return NativeVectorLayoutRequest(
            job.id, parent.authorization_digest, parent.acquisition_generation, space
        )

    def seed(self, request, base):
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
                operation_kind=Kind.SEED,
                from_revision=0,
                through_revision=base.checkpoint.indexed_through_revision,
                batch_digest=None,
                now=NOW,
            )
            reserved = ProjectionOperationRecord(
                parent.job_id,
                parent.inflight_operation,
                "sha256:" + "5" * 64,
                None,
                Operation.RESERVED,
                False,
                0,
                None,
            )
            session.relevance_journal.save(record=reserved, previous=None, scope=scope)
            initial = ProjectionGenerationRecord(
                parent.job_id,
                base.job_id,
                reserved.operation.operation_id,
                reserved.operation.operation_id,
                Publication.BUILDING,
                0,
                False,
                0,
            )
            session.relevance_generations.save(record=initial, previous=None, scope=scope)
            inherited = session.relevance_generations.inherit_base(
                job_id=parent.job_id,
                operation=reserved.operation,
                base=base.as_promoted_base_generation(),
                vector_space=request.vector_space,
                scope=scope,
            )
            response = b'{"synthetic_receipt":true}'
            session.relevance_journal.save(
                record=replace(
                    reserved, state=Operation.COMPLETED, response_utf8=response, revision=1
                ),
                previous=reserved,
                scope=scope,
            )
            session.relevance_generations.save(
                record=replace(
                    initial,
                    base_inheritance_complete=True,
                    revision=1,
                    indexed_through_revision=reserved.operation.through_revision,
                ),
                previous=initial,
                scope=scope,
            )
            store.advance_checkpoint(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=reserved.operation.operation_id,
                operation_kind=Kind.SEED,
                batch_digest=None,
                indexed_through_revision=reserved.operation.through_revision,
                coverage=Coverage.LAGGING,
                ranking_descriptor=parent.ranking_descriptor,
                provider_receipt_digest="sha256:" + hashlib.sha256(response).hexdigest(),
                now=NOW,
            )
            return inherited

    def retire_fixture_job(self, job_id):
        with self.provider.session() as session, session.read_snapshot():
            active = session.relevance_projections.get(job_id).lifecycle_state.value == "active"
        if active:
            MessageVectorContract.retire_fixture_job(self, job_id)

    def prepared_request(self, *, dimensions=768, space=None, native=True, count=2):
        INDEX_KIND, INDEX_DIGEST = self.index_kind

        job, space, vectors, conversation = self.fixture(
            dimensions=dimensions,
            space=space,
            count=count,
            index_kind=(INDEX_KIND, INDEX_DIGEST) if native else None,
            open_apply=False,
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

    def populated(self, *, count=16, dimensions=768):
        request, original, _ = self.prepared_request(count=count, dimensions=dimensions)
        configure = getattr(self.provisioner, "configure_message_space", None)
        if configure is not None:
            configure(request.vector_space)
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
        self.complete_apply(request)
        return request, tuple(vectors)

    def reserve_apply(self, request, vectors):
        pending = getattr(self, "_native_pending", None)
        if pending is None:
            self._native_pending = pending = {}
        if request.job_id in pending:
            previous = pending[request.job_id][2]
            if {value.message_id for value in previous} == {value.message_id for value in vectors}:
                return
            self.complete_apply(request)
        with self.provider.session() as session, session.transaction() as scope:
            store = session.relevance_projections
            parent = store.get(request.job_id)
            first = parent.checkpoint.indexed_through_revision + 1
            through = min(first + len(vectors) - 1, parent.checkpoint.target_corpus_revision)
            parent = store.begin_operation(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=str(uuid4()),
                operation_kind=Kind.APPLY,
                from_revision=first,
                through_revision=through,
                batch_digest="sha256:" + "4" * 64,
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
            publication = session.relevance_generations.get(job_id=request.job_id)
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
                session.relevance_generations.save(record=publication, previous=None, scope=scope)
        pending[request.job_id] = reserved, publication, tuple(vectors)

    def publish(self, request, vectors):
        self.reserve_apply(request, vectors)
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=request.job_id,
                vector_space=request.vector_space,
                vectors=vectors,
                scope=scope,
            )

    def complete_apply(self, request, *, tombstones=()):
        pending = getattr(self, "_native_pending", {})
        if request.job_id not in pending:
            return
        reserved, publication, vectors = pending[request.job_id]
        with self.provider.session() as session, session.transaction() as scope:
            parent = session.relevance_projections.get(request.job_id)
            response = b'{"synthetic_receipt":true}'
            completed = replace(
                reserved, state=Operation.COMPLETED, revision=1, response_utf8=response
            )
            session.relevance_journal.save(record=completed, previous=reserved, scope=scope)
            session.relevance_generations.complete_batch(
                job_id=request.job_id,
                operation=reserved.operation,
                message_sources=tuple(
                    MessageVectorCandidate(value.message_id, value.content_object_id)
                    for value in (() if tombstones else vectors)
                ),
                record_sources=(),
                tombstones=tombstones,
                scope=scope,
            )
            advanced = replace(
                publication,
                last_operation_id=reserved.operation.operation_id,
                indexed_through_revision=reserved.operation.through_revision,
                revision=publication.revision + 1,
            )
            session.relevance_generations.save(record=advanced, previous=publication, scope=scope)
            session.relevance_projections.advance_checkpoint(
                job_id=parent.job_id,
                authorization_digest=parent.authorization_digest,
                expected_acquisition_generation=parent.acquisition_generation,
                expected_checkpoint_revision=parent.checkpoint.revision,
                expected_target_revision=parent.checkpoint.target_revision,
                operation_id=reserved.operation.operation_id,
                operation_kind=Kind.APPLY,
                batch_digest=reserved.operation.batch_digest,
                indexed_through_revision=reserved.operation.through_revision,
                coverage=Coverage.COMPLETE
                if reserved.operation.through_revision == parent.checkpoint.target_corpus_revision
                else Coverage.LAGGING,
                ranking_descriptor=parent.ranking_descriptor,
                provider_receipt_digest="sha256:" + hashlib.sha256(response).hexdigest(),
                now=NOW,
            )
        del pending[request.job_id]

    def promote_native_fixture(self, request, *, build_index=True):
        """Test owner completes synthetic receipts through actual store methods.

        No model is called; this fixture does not replace production validation
        of provider receipts, source coverage, or grants.
        """
        self.complete_apply(request)
        with self.provider.session() as session, session.read_snapshot():
            publication = session.relevance_generations.get(job_id=request.job_id)
            target = session.relevance_projections.get(
                request.job_id
            ).checkpoint.target_corpus_revision
        for kind in (Kind.FINALIZE,):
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
