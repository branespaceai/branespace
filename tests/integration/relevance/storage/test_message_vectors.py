"""One contract exercises real publication, references, rollback and reopening."""

import re
import struct
import unittest
from array import array
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
    record_message_graph_in_current_transaction,
)
from branespace.app.services.agents.conversations.messages.storage import registry_for
from branespace.data_layer.relevance.vectors.artifact_values import (
    artifact_value,
    scope_coordinates,
)
from branespace.data_layer.relevance.vectors.records import (
    SPACE_COLUMNS,
    space_from_row,
    space_values,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    derive_relevance_host_projection_maintenance_route_digest,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageRasterFacet,
    MessageVector,
    MessageVectorCandidate,
    MessageVectorStorageError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.contract.models.embedding.test_model_multimodal_embedding_contract import (
    resolved_target,
)
from tests.contract.models.embedding.test_model_multimodal_embedding_contract import (
    vector_space as multimodal_space,
)
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
    native_immutable_guard,
    reserve_vector_apply,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


def vector_space(dimensions=3):
    return ModelEmbeddingVectorSpace.from_parts(
        provider_id="test.embedding",
        provider_plugin_id="test.model",
        provider_artifact_digest="sha256:" + "a" * 64,
        model_id="synthetic-only",
        revision_kind="immutable",
        revision_id="1",
        dimensions=dimensions,
        query_preprocessing_id="q1",
        document_preprocessing_id="d1",
        normalization="unit_l2",
    )


def job_metadata(space, facet_id="message.text", *, index_kind=None):
    original = metadata(1)
    payload = dict(original.payload)
    descriptor = replace(
        original.ranking_descriptor,
        vector_space_digest=space.digest,
        dimensions=space.dimensions,
        normalization=space.payload["normalization"],
    )
    if index_kind is not None:
        descriptor = replace(
            descriptor, index_kind_id=index_kind[0], index_kind_digest=index_kind[1]
        )
    facets = RelevanceHostProjectionFacetSet.from_declarations(
        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
        declarations=tuple(
            RelevanceHostProjectionFacetDeclaration(name, "sha256:" + format(8 + index, "x") * 64)
            for index, name in enumerate((facet_id,) if isinstance(facet_id, str) else facet_id)
        ),
    )
    payload.update(
        source_authority_id=MESSAGE_SOURCE_AUTHORITY_ID,
        source_corpus_id=MESSAGE_SOURCE_CORPUS_ID,
        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
        facet_set=facets,
        ranking_descriptor=descriptor,
    )
    # A distinct synthetic provider isolates Jobs even in the shared disposable Oracle schema.
    payload["provider_id"] = "test.vector.a" + uuid4().hex
    route_keys = (
        "operation_route_digest",
        "source_authority_id",
        "source_corpus_id",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "source_plugin_id",
        "facet_set",
        "provider_id",
        "provider_plugin_id",
        "provider_runtime_artifact_digest",
        "maintenance_authority_scope_digest",
    )
    route = derive_relevance_host_projection_maintenance_route_digest(
        **{k: payload[k] for k in route_keys}
    )
    payload["target_generation"] = RelevanceHostProjectionGeneration(
        1, route, descriptor.projection_space_digest, None
    )
    payload["base_generation"] = None
    return RelevanceHostProjectionJobMetadata.from_parts(
        **{
            k: payload[k]
            for k in (
                *route_keys,
                "embedding_target_digest",
                "embedding_binding_digest",
                "target_generation",
                "base_generation",
                "ranking_descriptor",
            )
        }
    )


class MessageVectorContract:
    def fixture(
        self,
        count=2,
        dimensions=3,
        space=None,
        facet_id="message.text",
        *,
        index_kind=None,
        open_apply=True,
    ):
        space = vector_space(dimensions) if space is None else space
        dimensions = space.dimensions
        with self.provider.session() as session, session.transaction() as scope:
            registry = registry_for(session)
            conversation = registry.create_brane_in_current_transaction(
                scope=scope, brane_type="core.conversation", actor_id=None
            ).id
            vectors = []
            for number in range(count):
                prepared = prepare_text_blocks_content((f"Synthetic vector source {number}",))
                message = record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=conversation,
                    content=prepared,
                    content_store=session.structured_content,
                    actor_id=None,
                )
                session.events.append(
                    event_type="kernel.conversation.turn.accepted",
                    source="kernel.conversation.runtime",
                    actor_id=None,
                    payload={
                        "conversation_id": conversation,
                        "turn_id": str(uuid4()),
                        "submitted_message_id": message.message_id,
                        "submitted_content_object_id": prepared.object_id.value,
                    },
                )
                values = [0.0] * dimensions
                values[number % dimensions] = 1.0
                vectors.append(
                    MessageVector(
                        message.message_id,
                        prepared.object_id,
                        struct.pack("<" + str(dimensions) + "f", *values),
                        (MessageLexicalTerm("u:" + format(number, "024x"), number + 1),),
                    )
                )
            selected = job_metadata(space, facet_id, index_kind=index_kind)
            job = session.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
            )
            parent = session.relevance_projections.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=selected
                ),
                target_corpus_revision=count,
                now=NOW,
            )
            if open_apply and count:
                reserve_vector_apply(session, parent, count, NOW)
        self.addCleanup(self.retire_fixture_job, job.id)
        return job.id, space, tuple(sorted(vectors, key=lambda item: item.message_id)), conversation

    def retire_fixture_job(self, job_id):
        # Oracle's disposable schema is shared by this test class. Close the
        # previous source build through its owner before the next test starts.
        with self.provider.session() as session, session.transaction():
            record = session.relevance_projections.get(job_id)
            store = session.relevance_projections
            if record.lifecycle_state.value == "invalidated":
                return
            if record.inflight_operation is not None:
                # This fixture invokes no embedding provider. Its actual outcome
                # is known, so close that exact operation before invalidation.
                store.invalidate_after_terminal_provider_outcome(
                    job_id=job_id,
                    authorization_digest=record.authorization_digest,
                    expected_lifecycle_state=record.lifecycle_state,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    expected_inflight_operation=record.inflight_operation,
                    terminal_provider_outcome="not_committed",
                    terminal_provider_outcome_digest="sha256:" + "9" * 64,
                    now=NOW,
                )
                return
            store.invalidate(
                job_id=job_id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                now=NOW,
            )

    def publish(self, job, space, vectors):
        with self.provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=job, vector_space=space, vectors=vectors, scope=scope
            )

    def read(self, job, **kwargs):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.message_vectors.read_page(job_id=job, **kwargs)

    def artifact(self, job, space, vector):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            parent = session.relevance_projections.get(job)
            return artifact_value(parent, space, vector, scope_digest=scope_coordinates(parent)[0])

    def _native_statement(self, session, statement, values=()):
        # Test-only dialect binding. Bypass the typed writer to challenge native constraints.
        index = 0

        def marker(_):
            nonlocal index
            index += 1
            return {
                "sqlite": "?",
                "postgresql": "%s",
                "oracle": ":" + str(index),
                "mysql": "%(" + str(index) + ")s",
                "sqlserver": "%(" + str(index) + ")s",
            }[self.engine]

        session.message_vectors._execute(re.sub(r"\?", marker, statement), values)

    def test_exact_bytes_reopen_and_idempotent_publication(self):
        job, space, vectors, _ = self.fixture()
        self.publish(job, space, vectors)
        self.publish(job, space, vectors)
        self.assertEqual(self.read(job), vectors)
        self.assertEqual(self.read(job, limit=1), (vectors[0],))
        self.assertEqual(self.read(job, after_message_id=vectors[0].message_id), (vectors[1],))
        self.assertFalse((self.home / "objects").exists())
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_multimodal_space_reopens_without_losing_semantics(self):
        space = multimodal_space(target=resolved_target(dimensions=3))
        job, _, vectors, _ = self.fixture(space=space)
        self.publish(job, space, vectors)
        self.publish(job, space, vectors)
        self.assertEqual(self.read(job), vectors)
        candidates = tuple(
            MessageVectorCandidate(item.message_id, item.content_object_id) for item in vectors
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.message_vectors.read_candidates(
                    job_id=job, vector_space=space, candidates=candidates
                ),
                vectors,
            )
            for changes in (
                {"text_query_preprocessing_id": "another.text.query"},
                {"text_document_preprocessing_id": "another.text.document"},
                {"raster_query_preprocessing_id": "another.raster.query"},
                {"raster_document_preprocessing_id": "another.raster.document"},
                {"retrieval_pairings": ["text:text", "text:raster_image"]},
            ):
                changed = ModelMultimodalEmbeddingVectorSpace.from_payload(
                    {**space.payload, **changes}
                )
                with self.subTest(changes=changes), self.assertRaises(MessageVectorStorageError):
                    session.message_vectors.read_candidates(
                        job_id=job, vector_space=changed, candidates=candidates
                    )

    def test_raster_facets_reopen_and_native_material_guards_hold(self):
        space = multimodal_space(target=resolved_target(dimensions=3))
        identities = iter((str(uuid4()), "00000000-0000-0000-0000-000000000000"))
        with patch("branespace.kernel.services.branes.service.new_id",
                   side_effect=lambda: next(identities, str(uuid4()))):
            job, _, vectors, _ = self.fixture(
                count=1, space=space, facet_id=("message.text", "message.image.first")
            )
        self.assertEqual(vectors[0].message_id, "00000000-0000-0000-0000-000000000000")
        image = replace(
            vectors[0],
            lexical_terms=(),
            image_facet=MessageRasterFacet(
                "message.image.first",
                "sha256:" + "9" * 64,
                "sha256:" + "a" * 64,
            ),
        )
        self.publish(job, space, (*vectors, image))
        self.publish(job, space, (*vectors, image))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            page = session.message_vectors.read_facet_page(job_id=job, limit=1)
            self.assertEqual(page, (image,))
            self.assertEqual(
                session.message_vectors.read_facet_page(job_id=job, after=image.key), vectors
            )
            self.assertEqual(session.message_vectors.count(job_id=job), 2)
        self.assertEqual(self.read(job), vectors)
        artifact = self.artifact(job, space, image)
        text_artifact = self.artifact(job, space, vectors[0])
        self.retire_fixture_job(job)
        text_job, text_space, text_vectors, _ = self.fixture(count=1)
        self.publish(text_job, text_space, text_vectors)
        invalid = (
            replace(artifact, material_evidence_digest=None),
            replace(artifact, material_evidence_digest="sha256:" + "z" * 64),
            replace(text_artifact, material_evidence_digest="sha256:" + "a" * 64),
            replace(artifact, space_digest=text_space.digest),
        )
        for index, value in enumerate(invalid):
            value = replace(value, artifact_digest="sha256:" + format(index, "064x"))
            sql = "INSERT INTO relevance_vector_artifacts VALUES (?,?,?,?,?,?,?,?,?)"
            if index == 1:
                with (
                    self.subTest(index=index),
                    self.provider.session() as session,
                    session.transaction(),
                    self.assertRaises(self.native_error),
                    session.message_vectors._atomic(),
                ):
                    self._native_statement(session, sql, value.metadata)
            else:
                with (
                    self.subTest(index=index),
                    native_immutable_guard(self, sqlserver_code=50024) as session,
                    session.message_vectors._atomic(),
                ):
                    self._native_statement(session, sql, value.metadata)
        with (
            native_immutable_guard(self, sqlserver_code=50024) as session,
            session.message_vectors._atomic(),
        ):
            self._native_statement(
                session,
                "INSERT INTO relevance_artifact_terms(artifact_digest,token,term_count) VALUES (?,?,?)",
                (artifact.artifact_digest, "u:" + "a" * 24, 1),
            )

    def test_multimodal_space_preserves_a_restricted_pairing_set(self):
        space = multimodal_space(
            target=resolved_target(
                dimensions=3, retrieval_pairings=["text:text", "text:raster_image"]
            )
        )
        job, _, vectors, _ = self.fixture(space=space)
        self.publish(job, space, vectors)
        self.publish(job, space, vectors)
        self.assertEqual(self.read(job), vectors)

    def test_native_space_profile_constraints_cannot_mix_text_and_raster(self):
        columns = ("space_digest", *SPACE_COLUMNS)
        text = dict(zip(columns, space_values(vector_space()), strict=True))
        raster = dict(zip(columns, space_values(multimodal_space()), strict=True))
        invalid = (
            {**text, "space_schema_id": "unsupported.space.v1"},
            {**text, "raster_query_preprocessing_id": "raster.query"},
            {**text, "raster_document_preprocessing_id": "raster.document"},
            {**text, "pairing_text_text": 1},
            {**raster, "raster_query_preprocessing_id": None},
            {**raster, "raster_document_preprocessing_id": None},
            {**raster, "raster_query_preprocessing_id": ""},
            {**raster, "raster_document_preprocessing_id": ""},
            {**raster, "pairing_text_raster": 0, "pairing_raster_text": 0},
            {**raster, "pairing_text_text": 2},
            {**raster, "pairing_text_raster": 2},
            {**raster, "pairing_raster_text": 2},
            {**raster, "pairing_raster_raster": 2},
        )
        statement = (
            "INSERT INTO relevance_vector_spaces("
            + ",".join(columns)
            + ") VALUES ("
            + ",".join("?" for _ in columns)
            + ")"
        )
        with self.provider.session() as session, session.transaction():
            for row in invalid:
                with (
                    self.subTest(row=row),
                    self.assertRaises(self.native_error),
                    session.message_vectors._atomic(),
                ):
                    self._native_statement(session, statement, tuple(row[key] for key in columns))

    def test_wrong_content_and_missing_message_leave_no_generation(self):
        job, space, vectors, _ = self.fixture()
        cases = (
            replace(vectors[1], content_object_id=vectors[0].content_object_id),
            replace(vectors[1], message_id=str(uuid4())),
        )
        for bad in cases:
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(MessageVectorStorageError):
                    session.message_vectors.publish(
                        job_id=job, vector_space=space, vectors=(vectors[0], bad), scope=scope
                    )
                with self.assertRaises(MessageVectorStorageError):
                    session.message_vectors.read_page(job_id=job)

    def test_lexical_empty_and_full_bound_round_trip(self):
        job, space, vectors, _ = self.fixture()
        terms = tuple(MessageLexicalTerm("b:" + format(i, "024x"), 32768) for i in range(2048))
        expected = (replace(vectors[0], lexical_terms=()), replace(vectors[1], lexical_terms=terms))
        self.publish(job, space, expected)
        self.publish(job, space, expected)
        self.assertEqual(self.read(job), expected)
        with self.assertRaises(MessageVectorStorageError):
            replace(vectors[0], lexical_terms=(*terms, MessageLexicalTerm("u:" + "f" * 24, 1)))

    def test_lexical_conflict_does_not_publish_other_messages(self):
        job, space, vectors, _ = self.fixture()
        self.publish(job, space, (vectors[1],))
        for terms in ((), (replace(vectors[1].lexical_terms[0], count=7),)):
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(MessageVectorStorageError):
                    session.message_vectors.publish(
                        job_id=job,
                        vector_space=space,
                        vectors=(vectors[0], replace(vectors[1], lexical_terms=terms)),
                        scope=scope,
                    )
                self.assertEqual(session.message_vectors.read_page(job_id=job), (vectors[1],))
        self.assertEqual(self.read(job), (vectors[1],))

    def test_lexical_write_failure_rolls_back_vectors_and_terms(self):
        job, space, vectors, _ = self.fixture()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.message_vectors
            artifacts = store._artifacts
            original = artifacts.stage

            def fail_after_terms(parent, changes):
                original(parent, changes)
                raise OSError("Synthetic failure after artifact and lexical publication.")

            with (
                patch.object(artifacts, "stage", side_effect=fail_after_terms),
                self.assertRaises(OSError),
            ):
                store.publish(job_id=job, vector_space=space, vectors=vectors, scope=scope)
            with self.assertRaises(MessageVectorStorageError):
                store.read_page(job_id=job)
            self.assertEqual(store._read_terms(job, tuple(v.message_id for v in vectors)), {})
        self.publish(job, space, vectors)
        self.assertEqual(self.read(job), vectors)

    def test_native_lexical_keys_tokens_and_counts_are_enforced(self):
        job, space, vectors, _ = self.fixture()
        self.publish(job, space, (vectors[0],))
        artifact = self.artifact(job, space, vectors[0]).artifact_digest
        missing = self.artifact(job, space, vectors[1]).artifact_digest
        token = "b:" + "0" * 24
        failures = (
            ("sha256:" + "f" * 64, token, 1),
            (missing, token, 1),
            (artifact, vectors[0].lexical_terms[0].token, 1),
            (artifact, token, 0),
            (artifact, token, 32769),
            (artifact, "x:" + "0" * 24, 1),
            (artifact, "b:" + "G" * 24, 1),
            (artifact, "b:" + "A" * 24, 1),
            (artifact, "b:" + "0" * 23, 1),
        )
        for values in failures:
            with (
                self.provider.session() as session,
                session.transaction(),
                self.assertRaises(self.native_error),
                session.message_vectors._atomic(),
            ):
                self._native_statement(
                    session,
                    "INSERT INTO relevance_artifact_terms(artifact_digest,token,term_count) "
                    "VALUES (?,?,?)",
                    values,
                )
        self.assertEqual(self.read(job), (vectors[0],))

    def test_caught_late_conflict_rolls_back_earlier_batch_writes(self):
        job, space, vectors, _ = self.fixture()
        self.publish(job, space, (vectors[1],))
        bad = replace(vectors[1], vector_f32le=struct.pack("<3f", 0, 0, 1))
        with self.provider.session() as session, session.transaction() as scope:
            with self.assertRaises(MessageVectorStorageError):
                session.message_vectors.publish(
                    job_id=job, vector_space=space, vectors=(vectors[0], bad), scope=scope
                )
            self.assertEqual(session.message_vectors.read_page(job_id=job), (vectors[1],))
        self.assertEqual(self.read(job), (vectors[1],))

    def test_caught_storage_failure_rolls_back_the_whole_publication(self):
        job, space, vectors, _ = self.fixture()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.message_vectors
            with (
                patch.object(
                    store._artifacts,
                    "stage",
                    side_effect=OSError(
                        "Synthetic failure after payload custody before membership."
                    ),
                ),
                self.assertRaises(OSError),
            ):
                store.publish(job_id=job, vector_space=space, vectors=vectors, scope=scope)
            with self.assertRaises(MessageVectorStorageError):
                store.read_page(job_id=job)
        self.publish(job, space, vectors)
        self.assertEqual(self.read(job), vectors)

    def test_dimension_finite_norm_and_job_identity_checks(self):
        job, space, vectors, _ = self.fixture()
        for raw in (
            struct.pack("<2f", 1, 0),
            struct.pack("<3f", float("nan"), 0, 0),
            struct.pack("<3f", 2, 0, 0),
            struct.pack("<3f", 0, 0, 0),
        ):
            with self.assertRaises(MessageVectorStorageError):
                self.publish(job, space, (replace(vectors[0], vector_f32le=raw),))
        with self.assertRaises(MessageVectorStorageError):
            self.publish(str(uuid4()), space, vectors)
        with self.assertRaises(MessageVectorStorageError):
            self.publish(job, vector_space(2), vectors)

    def test_native_keys_and_dimensions_reject_orphan_or_mismatched_rows(self):
        job, space, vectors, _ = self.fixture()
        self.publish(job, space, (vectors[0],))
        with self.provider.session() as session, session.transaction() as scope:
            # An additional valid content reference must not substitute for the
            # exact content recorded by the conversation source projection.
            body = session.structured_content.read(
                brane_id=vectors[0].message_id,
                schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                object_id=vectors[0].content_object_id,
                max_bytes=4096,
            )
            session.structured_content.publish(
                brane_id=vectors[1].message_id,
                schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                content=body,
                scope=scope,
            )
        failures = (
            (
                "INSERT INTO relevance_vector_generations(job_id,space_digest) VALUES (?,?)",
                (str(uuid4()), space.digest),
            ),
            (
                "INSERT INTO relevance_vector_message_versions(message_id,content_object_id) VALUES (?,?)",
                (vectors[1].message_id, vectors[0].content_object_id.value),
            ),
        )
        for sql, args in failures:
            with (
                self.provider.session() as session,
                session.transaction(),
                self.assertRaises(self.native_error),
                session.message_vectors._atomic(),
            ):
                self._native_statement(session, sql, args)
        artifact = self.artifact(job, space, vectors[1])
        with self.provider.session() as session, session.transaction():
            self._native_statement(
                session,
                "INSERT INTO relevance_vector_message_versions(message_id,content_object_id) VALUES (?,?)",
                (vectors[1].message_id, vectors[1].content_object_id.value),
            )
            self._native_statement(
                session,
                "INSERT INTO relevance_vector_artifacts(artifact_digest,scope_digest,source_kind,"
                "source_id,version_id,facet_digest,content_object_id,space_digest,material_evidence_digest) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                artifact.metadata,
            )
            # Valid artifact/source/space foreign keys isolate the native byte
            # dimension constraint; no read-only view rejection can satisfy it.
            with self.assertRaises(self.native_error), session.message_vectors._atomic():
                self._native_statement(
                    session,
                    "INSERT INTO relevance_vector_payloads(artifact_digest,version_id,content_object_id,vector_data) "
                    "VALUES (?,?,?,?)",
                    (
                        artifact.artifact_digest,
                        artifact.version_id,
                        artifact.content_object_id,
                        struct.pack("<2f", 1, 0),
                    ),
                )
        self.assertEqual(self.read(job), (vectors[0],))

    def test_native_immutable_facts_cannot_be_updated(self):
        job, space, vectors, _ = self.fixture()
        self.publish(job, space, vectors)
        artifact = self.artifact(job, space, vectors[0]).artifact_digest
        for sql, args in (
            (
                "UPDATE relevance_vector_spaces SET dimensions=dimensions WHERE space_digest=?",
                (space.digest,),
            ),
            (
                "UPDATE relevance_vector_generations SET space_digest=space_digest WHERE job_id=?",
                (job,),
            ),
            (
                "UPDATE relevance_vector_message_versions SET content_object_id=content_object_id WHERE message_id=?",
                (vectors[0].message_id,),
            ),
            (
                "UPDATE relevance_vector_payloads SET vector_data=vector_data WHERE artifact_digest=?",
                (artifact,),
            ),
            (
                "UPDATE relevance_artifact_terms SET term_count=term_count WHERE artifact_digest=?",
                (artifact,),
            ),
        ):
            with (
                native_immutable_guard(self, sqlserver_code=50024) as session,
                session.message_vectors._atomic(),
            ):
                self._native_statement(session, sql, args)
            self.assertEqual(self.read(job), vectors)

    def test_lexical_pages_preserve_exact_sources_without_reading_vectors(self):
        job, space, vectors, conversation = self.fixture(count=3)
        self.publish(job, space, vectors)
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.session(readonly=True) as session,
        ):
            session.message_vectors.read_lexical_page(job_id=job)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.message_vectors
            read_rows = store._rows
            selected_columns = set()

            def observe(statement, parameters):
                rows = read_rows(statement, parameters)
                for item in rows:
                    selected_columns.update(item.keys())
                return rows

            with patch.object(store, "_rows", observe):
                first = store.read_lexical_page(job_id=job, limit=2)
                last = store.read_lexical_page(
                    job_id=job, after_message_id=first[-1].message_id
                )
            actual = first + last
            self.assertEqual(
                [(v.message_id, v.content_object_id, v.lexical_terms) for v in actual],
                [(v.message_id, v.content_object_id, v.lexical_terms) for v in vectors],
            )
            self.assertTrue(all(not hasattr(v, "vector_f32le") for v in actual))
            self.assertIn("message_id", selected_columns)
            self.assertNotIn("vector_data", selected_columns)
            for kwargs in ({"limit": True}, {"limit": 33}, {"after_message_id": "bad"}):
                with self.assertRaises(MessageVectorStorageError):
                    store.read_lexical_page(job_id=job, **kwargs)
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.session.archived",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload={"session_id": conversation},
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.read_lexical_page(job_id=job), ())

    def test_source_archive_filters_and_content_deletion_removes_vectors(self):
        job, space, vectors, conversation = self.fixture()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.count(job_id=job), 0)
        self.publish(job, space, vectors)
        with self.provider.session() as session, session.transaction():
            self.assertEqual(session.message_vectors.count(job_id=job), 2)
            session.events.append(
                event_type="kernel.conversation.session.archived",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload={"session_id": conversation},
            )
        self.assertEqual(self.read(job), ())
        with self.provider.session() as session, session.transaction() as scope:
            self.assertEqual(session.message_vectors.count(job_id=job), 0)
            session.events.append(
                event_type="kernel.conversation.session.restored",
                source="kernel.conversation.runtime",
                actor_id=None,
                payload={"session_id": conversation},
            )
            session.structured_content.remove_references(
                brane_id=vectors[0].message_id, scope=scope
            )
            self.assertEqual(session.message_vectors._read_terms(job, (vectors[0].message_id,)), {})
        self.assertEqual(self.read(job), (vectors[1],))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.message_vectors.count(job_id=job), 1)

    def test_writer_scope_and_read_snapshot_are_required(self):
        job, space, vectors, _ = self.fixture()
        with self.assertRaises(TransactionScopeError), self.provider.session() as session:
            session.message_vectors.publish(
                job_id=job, vector_space=space, vectors=vectors, scope=None
            )
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.session(readonly=True) as session,
        ):
            session.message_vectors.read_page(job_id=job)
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.session(readonly=True) as session,
        ):
            session.message_vectors.count(job_id=job)
        self.publish(job, space, vectors)
        for bound in (0, 33, True):
            with self.assertRaises(MessageVectorStorageError):
                self.read(job, limit=bound)

    def test_large_vector_round_trip_uses_same_database(self):
        job, space, vectors, _ = self.fixture(count=32, dimensions=8192)
        self.publish(job, space, vectors)
        self.assertEqual(self.read(job), vectors)

    def test_models_and_dimensions_coexist_without_cross_space_reuse(self):
        publications = []
        source = None
        for model_id, dimensions in (("model-a", 768), ("model-b", 1536), ("model-c", 1536)):
            space = ModelEmbeddingVectorSpace.from_payload(
                {**vector_space(dimensions).payload, "model_id": model_id}
            )
            job, _, vectors, _ = self.fixture(count=1, space=space)
            source = vectors[0] if source is None else source
            # Index the same immutable source in each exact embedding space.
            vector = replace(
                vectors[0], message_id=source.message_id, content_object_id=source.content_object_id
            )
            self.publish(job, space, (vector,))
            publications.append((job, space, vector))
            other_model = ModelEmbeddingVectorSpace.from_payload(
                {**space.payload, "model_id": "different-" + model_id}
            )
            # Equal lengths do not make two models' spaces interchangeable.
            with self.assertRaises(MessageVectorStorageError):
                self.publish(job, other_model, (vector,))
            with self.assertRaises(MessageVectorStorageError):
                self.publish(job, space, (replace(vector, vector_f32le=vector.vector_f32le[:-4]),))
            # Honor the existing one-building-Job rule before selecting another
            # space. Retained vectors coexist; this does not grant query access.
            self.retire_fixture_job(job)
        self.assertEqual(len({space.digest for _, space, _ in publications}), 3)
        for job, space, vector in publications:
            with self.subTest(model=space.model_id, dimensions=space.dimensions):
                self.assertEqual(self.read(job), (vector,))
                self.assertEqual(len(vector.vector_f32le), space.dimensions * 4)
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_descriptor_preserves_the_full_unicode_contract(self):
        base = vector_space()
        space = ModelEmbeddingVectorSpace.from_payload(
            {**base.payload, "model_id": "\U0001f30c" * 255, "revision_id": "\U0001f30c" * 255}
        )
        job, _, vectors, _ = self.fixture(count=1, space=space)
        self.publish(job, space, vectors)
        self.assertEqual(self.read(job), vectors)

    def test_text_vector_storage_rejects_a_different_job_facet(self):
        job, space, vectors, _ = self.fixture(facet_id="message.image")
        with self.assertRaises(MessageVectorStorageError):
            self.publish(job, space, vectors)
        with self.assertRaises(MessageVectorStorageError):
            self.read(job)


class SQLiteMessageVectorTests(MessageVectorContract, SQLiteVectorFixture, unittest.TestCase):
    engine = "sqlite"

    def test_existing_text_space_survives_forward_migration(self):
        from contextlib import closing

        from branespace.data_layer.sqlite.database.manager import (
            connect_database,
            load_migrations,
            run_migrations,
        )

        migrations = load_migrations()
        preceding = tuple(item for item in migrations if item.version < "0037")
        space = vector_space()
        with closing(connect_database(self.home / "space-upgrade.sqlite3")) as database:
            run_migrations(database, preceding)
            columns = tuple(
                key
                for key in space.payload
                if key not in ("schema_id", "encoding", "distance_metric")
            )
            with database:
                database.execute(
                    "INSERT INTO relevance_vector_spaces(space_digest,"
                    + ",".join(columns)
                    + ") VALUES ("
                    + ",".join("?" for _ in range(len(columns) + 1))
                    + ")",
                    (space.digest, *(space.payload[key] for key in columns)),
                )
            self.assertEqual(run_migrations(database, migrations), len(migrations) - len(preceding))
            row = database.execute("SELECT * FROM relevance_vector_spaces").fetchone()
            self.assertEqual(space_from_row(row), space)
            self.assertEqual(run_migrations(database, migrations), 0)

    def test_lexical_representation_rejects_invalid_and_ambiguous_terms(self):
        for token, count in (
            ("u:" + "0" * 24, True),
            ("u:" + "0" * 24, 1.0),
            ("u:" + "0" * 24, 0),
            ("u:" + "0" * 24, 32769),
            ("u:" + "0" * 24 + "\n", 1),
            ("u:" + "A" * 24, 1),
            (None, 1),
        ):
            with self.assertRaises(MessageVectorStorageError):
                MessageLexicalTerm(token, count)
        _, _, vectors, _ = self.fixture(count=1)
        first, second = (
            MessageLexicalTerm("b:" + "0" * 24, 1),
            MessageLexicalTerm("u:" + "0" * 24, 1),
        )
        for terms in ((first, first), (second, first), [first], (object(),)):
            with self.assertRaises(MessageVectorStorageError):
                replace(vectors[0], lexical_terms=terms)

    def test_overfull_native_term_set_is_rejected_on_read(self):
        job, space, vectors, _ = self.fixture(count=1)
        vector = replace(vectors[0], lexical_terms=())
        self.publish(job, space, (vector,))
        artifact = self.artifact(job, space, vector).artifact_digest
        with self.provider.session() as session, session.transaction():
            session.message_vectors._execute_many(
                "INSERT INTO relevance_artifact_terms(artifact_digest,token,term_count) "
                "VALUES (?,?,?)",
                [(artifact, "b:" + format(i, "024x"), 1) for i in range(2049)],
            )
        with self.assertRaises(MessageVectorStorageError):
            self.read(job)
        with self.assertRaises(MessageVectorStorageError):
            self.publish(job, space, (vector,))


class PostgreSQLMessageVectorTests(MessageVectorContract, PostgreSQLVectorFixture):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleMessageVectorTests(MessageVectorContract, OracleVectorFixture, unittest.TestCase):
    engine = "oracle"

    def test_native_float32_preserves_extreme_values_and_signed_zero(self):
        space = ModelEmbeddingVectorSpace.from_payload(
            {**vector_space(8).payload, "normalization": "none"}
        )
        job, _, vectors, _ = self.fixture(count=1, space=space)
        raw = struct.pack(
            "<8I",
            0x80000000,  # Negative zero.
            0x3DCCCCCD,  # Float32 rounding of 0.1.
            0x00000001,  # Smallest positive subnormal.
            0x00800000,  # Smallest positive normal.
            0x7F7FFFFF,  # Largest finite positive value.
            0x80800000,
            0xFF7FFFFF,
            0x3F800000,
        )
        vector = replace(vectors[0], vector_f32le=raw)
        self.publish(job, space, (vector,))
        self.publish(job, space, (vector,))
        self.assertEqual(self.read(job), (vector,))

    def test_native_vector_dimensions_and_cosine_sql(self):
        from branespace.data_layer.oracle.models.embedding_spaces import table_name
        from branespace.data_layer.oracle.models.native_vector_layout import (
            INDEX_DIGEST,
            INDEX_KIND,
        )
        from branespace.data_layer.oracle.models.native_vector_provisioning import (
            OracleNativeVectorLayoutProvisioner,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision
        from branespace.kernel.ports.relevance.native_vector_layouts import (
            NativeVectorLayoutRequest,
        )

        job, space, vectors, _ = self.fixture(
            space=ModelEmbeddingVectorSpace.from_payload(
                {**vector_space().payload, "model_id": "native-distance"}
            ),
            index_kind=(INDEX_KIND, INDEX_DIGEST),
            open_apply=False,
        )
        with self.provider.session() as session, session.transaction():
            parent = session.relevance_projections.get(job)
            parent = session.relevance_projections.acquire(
                job_id=job,
                authorization_digest=parent.authorization_digest,
                expected_lifecycle_state=parent.lifecycle_state,
                expected_acquisition_generation=parent.acquisition_generation,
                now=NOW,
            )
        request = NativeVectorLayoutRequest(
            job, parent.authorization_digest, parent.acquisition_generation, space
        )
        revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        provisioner = OracleNativeVectorLayoutProvisioner(self.owner, self.runtime, revision)
        provisioner.configure_message_space(space)
        provisioner.prepare_message_layout(request)
        with self.provider.session() as session, session.transaction():
            reserve_vector_apply(session, session.relevance_projections.get(job), len(vectors), NOW)
        self.publish(job, space, vectors)
        query = array("f", struct.unpack("<3f", vectors[0].vector_f32le))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            rows = session.message_vectors._rows(
                "SELECT v.message_id,VECTOR_DIMENSION_COUNT(v.vector_data) AS dimensions,"
                "VECTOR_DIMENSION_FORMAT(v.vector_data) AS format,"
                "VECTOR_DISTANCE(v.vector_data,:1,COSINE) AS distance "
                f'FROM "{table_name(space)}" v JOIN relevance_vector_members m '
                "ON m.artifact_digest=v.artifact_digest WHERE m.job_id=:2 ORDER BY distance,v.message_id",
                (query, job),
            )
        self.assertEqual([row["message_id"] for row in rows], [item.message_id for item in vectors])
        self.assertEqual([row["dimensions"] for row in rows], [3, 3])
        self.assertEqual([row["format"] for row in rows], ["FLOAT32", "FLOAT32"])
        self.assertAlmostEqual(rows[0]["distance"], 0.0)
        self.assertAlmostEqual(rows[1]["distance"], 1.0)


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLMessageVectorTests(MessageVectorContract, MySQLVectorFixture, unittest.TestCase):
    engine = "mysql"


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerMessageVectorTests(MessageVectorContract, SQLServerVectorFixture, unittest.TestCase):
    engine = "sqlserver"
