"""Shared selected record-vector storage assertions for each backend."""

from __future__ import annotations

import json
import struct
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.storage import registry_for
from branespace.kernel.domain.domain_records.projections import DomainRecordCurrentRow
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    derive_relevance_host_projection_maintenance_route_digest,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.record_vectors import RecordVector, RecordVectorReference
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.relevance.storage.fixture import advance_vector_apply, reserve_vector_apply
from tests.integration.relevance.storage.test_message_vectors import (
    MessageVectorContract,
    vector_space,
)


class RecordVectorContract:
    _native_statement = MessageVectorContract._native_statement
    artifact = MessageVectorContract.artifact
    retire_fixture_job = MessageVectorContract.retire_fixture_job

    def vectors_fixture(self, *, dimensions=3, long_identities=False, open_apply=True):
        space = vector_space(dimensions)
        suffix = ".long_" + "a" * 5000 if long_identities else ""
        plugin = "test.records.a" + uuid4().hex + suffix
        original = metadata(1, source_plugin_id=plugin, provider_id="test.vector.a" + uuid4().hex)
        descriptor = replace(
            original.ranking_descriptor, vector_space_digest=space.digest, dimensions=dimensions
        )
        facets = RelevanceHostProjectionFacetSet.from_declarations(
            source_plugin_id=plugin,
            declarations=tuple(
                RelevanceHostProjectionFacetDeclaration(
                    "record." + name + suffix,
                    "sha256:" + sha256((plugin + name).encode()).hexdigest(),
                )
                for name in ("title", "note")
            ),
        )
        payload = dict(original.payload)
        route = derive_relevance_host_projection_maintenance_route_digest(
            **{
                key: (facets if key == "facet_set" else payload[key])
                for key in (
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
            }
        )
        target = RelevanceHostProjectionGeneration(
            1, route, descriptor.projection_space_digest, None
        )
        payload.update(
            maintenance_route_digest=route,
            facet_set=facets.payload,
            ranking_descriptor=descriptor.payload,
            target_generation=target.payload,
        )
        selected = RelevanceHostProjectionJobMetadata.from_payload(payload)
        with self.provider.session() as session, session.transaction() as scope:
            registry = registry_for(session)
            vectors, source_rows = [], []
            for number in range(2):
                stable = registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="test.record", actor_id=None
                )
                version = registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="test.record.version", actor_id=None
                )
                content = session.structured_content.publish(
                    brane_id=version.id,
                    schema_id="test.record.v1",
                    content=json.dumps({"title": f"Synthetic {number}"}).encode(),
                    scope=scope,
                )
                event = session.events.append(
                    event_type="test.record.created",
                    source="test.record.fixture",
                    actor_id=None,
                    payload={"record_id": stable.id, "version_id": version.id},
                )
                row = session.domain_records.create(
                    DomainRecordCurrentRow(
                        declaring_plugin_id=plugin,
                        record_type_id="test.record.v1",
                        record_id=stable.id,
                        declaration_digest="sha256:" + "9" * 64,
                        stable_brane_type="test.record",
                        version_brane_type="test.record.version",
                        revision=1,
                        current_version_brane_id=version.id,
                        content_object_id=content.object_id.value,
                        lifecycle_state="active",
                        label="Synthetic",
                        summary="",
                        semantic_text="" if number == 0 else "Synthetic",
                        created_event_id=event.id,
                        created_event_sequence=event.sequence,
                        created_event_at=event.created_at,
                        changed_event_id=event.id,
                        changed_event_sequence=event.sequence,
                        changed_event_at=event.created_at,
                    )
                )
                self.assertEqual(row.summary, "")
                self.assertEqual(row.semantic_text, "" if number == 0 else "Synthetic")
                source_rows.append(row)
                for facet in facets.declarations:
                    source = RecordVectorReference(
                        stable.id,
                        version.id,
                        content.object_id,
                        facet.facet_id,
                        facet.facet_declaration_digest,
                    )
                    raw = struct.pack("<" + str(dimensions) + "f", 1.0, *([0.0] * (dimensions - 1)))
                    vectors.append(
                        RecordVector(
                            source,
                            raw,
                            (MessageLexicalTerm("u:" + format(number, "024x"), number + 1),),
                        )
                    )
            job = session.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
            )
            parent = session.relevance_projections.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=selected
                ),
                target_corpus_revision=2,
                now=NOW,
            )
            if open_apply:
                reserve_vector_apply(session, parent, 2, NOW)
        self.addCleanup(self.retire_fixture_job, job.id)
        return job.id, space, tuple(sorted(vectors, key=lambda v: v.source.key)), source_rows

    def publish_records(self, job, space, vectors):
        with self.provider.session() as session, session.transaction() as scope:
            session.record_vectors.publish(
                job_id=job, vector_space=space, vectors=vectors, scope=scope
            )

    def read_records(self, job, **values):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.record_vectors.read_page(job_id=job, **values)

    def test_record_facets_preserve_bytes_pagination_and_current_versions(self):
        job, space, vectors, rows = self.vectors_fixture()
        self.publish_records(job, space, vectors)
        self.publish_records(job, space, vectors)
        self.assertEqual(self.read_records(job), vectors)
        first = self.read_records(job, limit=1)
        self.assertEqual(first, vectors[:1])
        self.assertEqual(self.read_records(job, after=first[0].source.key), vectors[1:])
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.session(readonly=True) as session,
        ):
            session.record_vectors.count(job_id=job)
        # A rejected read may retire its participant; valid reads use a new owner.
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_vectors.count(job_id=job), 4)
        row = rows[0]
        with self.provider.session() as session, session.transaction():
            event = session.events.append(
                event_type="test.record.tombstoned",
                source="test.record.fixture",
                actor_id=None,
                payload={"record_id": row.record_id},
            )
            session.domain_records.tombstone(
                declaring_plugin_id=row.declaring_plugin_id,
                record_type_id=row.record_type_id,
                record_id=row.record_id,
                declaration_digest=row.declaration_digest,
                expected_revision=1,
                changed_event_id=event.id,
                changed_event_sequence=event.sequence,
                changed_event_at=event.created_at,
            )
        self.assertEqual(
            self.read_records(job), tuple(v for v in vectors if v.source.record_id != row.record_id)
        )
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, space, vectors)
        second_job, second_space, second_vectors, _ = self.vectors_fixture(dimensions=5)
        self.publish_records(second_job, second_space, second_vectors)
        self.assertEqual(self.read_records(second_job), second_vectors)

    def test_long_source_and_facet_identities_are_not_truncated(self):
        job, space, vectors, _ = self.vectors_fixture(long_identities=True)
        self.assertGreater(len(vectors[0].source.facet_id), 4000)
        self.publish_records(job, space, vectors)
        self.assertEqual(self.read_records(job), vectors)

    def test_wrong_record_content_facet_space_and_conflict_publish_nothing(self):
        job, space, vectors, _ = self.vectors_fixture()
        for source in (
            replace(vectors[1].source, record_id=str(uuid4())),
            replace(vectors[1].source, version_id=str(uuid4())),
            replace(vectors[1].source, content_object_id=ObjectId("0" * 64)),
            replace(vectors[1].source, facet_id="other"),
            replace(vectors[1].source, facet_declaration_digest="sha256:" + "0" * 64),
        ):
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(MessageVectorStorageError):
                    session.record_vectors.publish(
                        job_id=job,
                        vector_space=space,
                        vectors=(vectors[0], replace(vectors[1], source=source)),
                        scope=scope,
                    )
                self.assertEqual(session.record_vectors.count(job_id=job), 0)
                with self.assertRaises(MessageVectorStorageError):
                    session.record_vectors.read_page(job_id=job)
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, vector_space(5), vectors)
        self.publish_records(job, space, vectors[:1])
        for bad in (
            replace(vectors[0], lexical_terms=()),
            replace(vectors[0], vector_f32le=struct.pack("<3f", 0, 1, 0)),
        ):
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(MessageVectorStorageError):
                    session.record_vectors.publish(
                        job_id=job, vector_space=space, vectors=(bad, vectors[1]), scope=scope
                    )
                self.assertEqual(session.record_vectors.read_page(job_id=job), vectors[:1])

    def replace_record_version(self, row):
        with self.provider.session() as session, session.transaction() as scope:
            registry = registry_for(session)
            version = registry.create_brane_in_current_transaction(
                scope=scope, brane_type="test.record.version", actor_id=None
            )
            body = session.structured_content.publish(
                brane_id=version.id,
                schema_id="test.record.v1",
                content=b'{"title":"Replacement"}',
                scope=scope,
            )
            event = session.events.append(
                event_type="test.record.replaced",
                source="test.record.fixture",
                actor_id=None,
                payload={"record_id": row.record_id, "version_id": version.id},
            )
            session.domain_records.replace(
                declaring_plugin_id=row.declaring_plugin_id,
                record_type_id=row.record_type_id,
                record_id=row.record_id,
                declaration_digest=row.declaration_digest,
                expected_revision=1,
                current_version_brane_id=version.id,
                content_object_id=body.object_id.value,
                label="Replacement",
                summary="",
                semantic_text="",
                changed_event_id=event.id,
                changed_event_sequence=event.sequence,
                changed_event_at=event.created_at,
            )
        return version, body

    def test_native_record_vector_constraints_and_source_cascade(self):
        job, space, vectors, rows = self.vectors_fixture()
        self.publish_records(job, space, vectors[:1])
        source = vectors[0].source
        artifact = self.artifact(job, space, vectors[0])
        foreign = list(artifact.metadata)
        foreign[0], foreign[5] = "sha256:" + "f" * 64, "sha256:" + "0" * 64
        tests = (
            (
                "INSERT INTO relevance_vector_record_versions(version_id,record_id,content_object_id) "
                "VALUES (?,?,?)",
                (str(uuid4()), source.record_id, source.content_object_id.value),
            ),
            (
                "INSERT INTO relevance_vector_artifacts(artifact_digest,scope_digest,source_kind,"
                "source_id,version_id,facet_digest,content_object_id,space_digest,material_evidence_digest) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                tuple(foreign),
            ),
            (
                "INSERT INTO relevance_artifact_terms(artifact_digest,token,term_count) VALUES (?,?,?)",
                (artifact.artifact_digest, "u:" + "f" * 24, 0),
            ),
            (
                "UPDATE relevance_vector_artifacts SET version_id=? WHERE artifact_digest=?",
                (str(uuid4()), artifact.artifact_digest),
            ),
        )
        for statement, values in tests:
            with (
                self.provider.session() as session,
                session.transaction(),
                self.assertRaises(self.native_error),
                session.message_vectors._atomic(),
            ):
                self._native_statement(session, statement, values)
        # A current record still owns its body. Replace it canonically before
        # releasing the old version; otherwise the current-record FK must deny it.
        self.replace_record_version(next(row for row in rows if row.record_id == source.record_id))
        with self.provider.session() as session, session.transaction() as scope:
            # The source owner releases its body reference; vectors and lexical
            # terms must disappear with it without a provider-specific cleanup.
            self.assertEqual(len(session.record_vectors._existing_vectors(job, vectors[:1])), 1)
            session.structured_content.remove_references(brane_id=source.version_id, scope=scope)
            retained = session.record_vectors._existing_vectors(job, vectors[:1])
            self.assertEqual(len(retained), 1)
            self.assertIsNone(retained[0]["vector_data"])
            self.assertEqual(len(session.record_vectors._term_rows(job, (source.key,))), 0)
            self.assertEqual(session.record_vectors.count(job_id=job), 0)
        self.assertEqual(self.read_records(job), ())

    def test_record_batch_fault_rolls_back_shared_descriptors_and_all_rows(self):
        job, space, vectors, _ = self.vectors_fixture()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.message_vectors
            with (
                patch.object(
                    store._artifacts,
                    "stage",
                    side_effect=RuntimeError("Synthetic private stage failure"),
                ),
                self.assertRaises(RuntimeError),
            ):
                session.record_vectors.publish(
                    job_id=job, vector_space=space, vectors=vectors, scope=scope
                )
            self.assertEqual(session.record_vectors.count(job_id=job), 0)
            with self.assertRaises(MessageVectorStorageError):
                session.record_vectors.read_page(job_id=job)
        self.publish_records(job, space, vectors)
        self.assertEqual(self.read_records(job), vectors)

    def test_replacement_and_another_plugin_cannot_reuse_old_vectors(self):
        job, space, vectors, rows = self.vectors_fixture()
        other_job, _, other_vectors, _ = self.vectors_fixture()
        foreign = replace(
            other_vectors[0].source,
            facet_id=vectors[0].source.facet_id,
            facet_declaration_digest=vectors[0].source.facet_declaration_digest,
        )
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, space, (replace(vectors[0], source=foreign),))
        self.publish_records(job, space, vectors)
        with self.provider.session() as session, session.transaction():
            advance_vector_apply(session, job, NOW)
        row = rows[0]
        version, body = self.replace_record_version(row)
        retained = tuple(item for item in vectors if item.source.record_id != row.record_id)
        self.assertEqual(self.read_records(job), retained)
        with self.assertRaises(MessageVectorStorageError):
            self.publish_records(job, space, vectors)
        changed = tuple(
            replace(
                item,
                source=replace(
                    item.source, version_id=version.id, content_object_id=body.object_id
                ),
            )
            for item in vectors
            if item.source.record_id == row.record_id
        )
        self.publish_records(job, space, changed)
        self.assertEqual(
            self.read_records(job),
            tuple(sorted((*retained, *changed), key=lambda item: item.source.key)),
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_vectors.count(job_id=other_job), 0)

    def test_native_record_dimensions_fail_without_weakening_other_references(self):
        job, space, vectors, _ = self.vectors_fixture()
        self.publish_records(job, space, vectors[:1])
        artifact = self.artifact(job, space, vectors[0])
        with self.provider.session() as session, session.transaction():
            with self.assertRaises(self.native_error), session.message_vectors._atomic():
                self._native_statement(
                    session,
                    "DELETE FROM relevance_vector_payloads WHERE artifact_digest=?",
                    (artifact.artifact_digest,),
                )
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
            self.assertEqual(session.record_vectors.read_page(job_id=job), vectors[:1])

    def test_foreign_record_participant_and_invalid_page_are_rejected(self):
        job, space, vectors, _ = self.vectors_fixture()
        self.publish_records(job, space, vectors)
        for options in (
            {"limit": 0},
            {"limit": 33},
            {"limit": True},
            {"after": ["bad"]},
            {"after": (str(uuid4()), "bad")},
        ):
            with self.assertRaises(MessageVectorStorageError):
                self.read_records(job, **options)
        with self.provider.session() as first, self.provider.session(readonly=True) as second:
            first.record_vectors = second.record_vectors
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("Foreign record-vector participant entered selected snapshot")
        with (
            self.provider.session() as first,
            self.provider.session(readonly=True) as second,
            first.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            second.record_vectors.publish(
                job_id=job, vector_space=space, vectors=vectors, scope=scope
            )
