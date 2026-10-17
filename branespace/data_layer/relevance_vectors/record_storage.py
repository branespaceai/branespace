"""Common record-vector custody checks; native SQL stays in engine adapters."""

import re

from branespace.data_layer.relevance_vectors.records import require_vector_bytes
from branespace.kernel.domain.domain_records.changes import (
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
    DOMAIN_RECORD_EVENT_SOURCE,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalTerm,
    MessageVectorStorageError,
    require_message_vector_id,
)
from branespace.kernel.ports.relevance.record_vectors import RecordVector, RecordVectorReference


class RecordVectorStorage:
    """Shared record/value orchestration over one selected native participant.

    The descriptor participant and this one have the same connection, transaction
    manager and Job store. They are adapter implementation details, not plugin
    callbacks or a generic SQL facade.
    """

    def __init__(self, descriptors):
        self._descriptors = descriptors
        self._connection = descriptors._connection
        self._transactions = descriptors._transactions
        self._coordination = descriptors._coordination
        self._require_readable = descriptors._require_readable

    def publish(self, *, job_id, vector_space, vectors, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        require_message_vector_id(job_id)
        record = self._coordination.get(job_id)
        if (
            type(vector_space) is not ModelEmbeddingVectorSpace
            or type(vectors) is not tuple
            or not 1 <= len(vectors) <= 32
            or any(type(item) is not RecordVector for item in vectors)
            or len({item.source.key for item in vectors}) != len(vectors)
            or record is None
            or record.authorization.payload["source_authority_id"]
            != CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID
            or record.authorization.payload["source_corpus_id"] != DOMAIN_RECORD_EVENT_SOURCE
            or record.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE
            or record.ranking_descriptor.vector_space_digest != vector_space.digest
            or record.ranking_descriptor.dimensions != vector_space.dimensions
            or record.ranking_descriptor.normalization != vector_space.payload["normalization"]
            or record.ranking_descriptor.metric != "cosine"
        ):
            raise MessageVectorStorageError("Record vector Job or space differs.")
        plugin = record.authorization.payload["source_plugin_id"]
        facets = {
            item.facet_declaration_digest: item.facet_id for item in record.facet_set.declarations
        }
        for item in vectors:
            if facets.get(item.source.facet_declaration_digest) != item.source.facet_id:
                raise MessageVectorStorageError("Record facet is outside the Job.")
            require_vector_bytes(item.vector_f32le, vector_space)
        with self._descriptors._atomic():
            self._descriptors._retain_generation(job_id, vector_space)
            sources = {row["version_id"]: row for row in self._sources(plugin, vectors)}
            for item in vectors:
                source = item.source
                current = sources.get(source.version_id)
                if current is None or (current["record_id"], current["content_object_id"]) != (
                    source.record_id,
                    source.content_object_id.value,
                ):
                    raise MessageVectorStorageError("Exact current record content is unavailable.")
                if current["stored_record_id"] is not None and (
                    current["stored_record_id"],
                    current["stored_content_id"],
                ) != (source.record_id, source.content_object_id.value):
                    raise MessageVectorStorageError("Record source version conflicts.")
            retained = self._existing_facets(job_id, vectors)
            new_facets, memberships = [], []
            for digest, facet_id in sorted(
                {
                    item.source.facet_declaration_digest: item.source.facet_id for item in vectors
                }.items()
            ):
                old = retained.get(digest)
                if old is None:
                    new_facets.append((digest, plugin, facet_id))
                    memberships.append((job_id, digest))
                elif (old["source_plugin_id"], old["facet_id"]) != (plugin, facet_id):
                    raise MessageVectorStorageError("Record facet descriptor conflicts.")
                elif old["member_job_id"] is None:
                    memberships.append((job_id, digest))
            old_vectors = {
                (row["version_id"], row["facet_digest"]): row
                for row in self._existing_vectors(job_id, vectors)
            }
            old_terms = self._terms(job_id, tuple(item.source.key for item in vectors))
            versions, publications, terms = {}, [], []
            for item in vectors:
                source = item.source
                if sources[source.version_id]["stored_record_id"] is None:
                    versions[source.version_id] = (
                        source.version_id,
                        source.record_id,
                        source.content_object_id.value,
                    )
                old = old_vectors.get(source.key)
                if old is None:
                    publications.append(
                        (
                            job_id,
                            source.version_id,
                            source.facet_declaration_digest,
                            self._encode(item.vector_f32le),
                        )
                    )
                    terms.extend(
                        (job_id, *source.key, term.token, term.count) for term in item.lexical_terms
                    )
                elif (
                    self._decode(old["vector_data"]) != item.vector_f32le
                    or old_terms.get(source.key, ()) != item.lexical_terms
                ):
                    raise MessageVectorStorageError("Record vector or lexical bytes conflict.")
            self._insert(new_facets, memberships, list(versions.values()), publications, terms)

    def count(self, *, job_id):
        self._require_readable()
        require_message_vector_id(job_id)
        return self._count(job_id)

    def read_page(self, *, job_id, after=None, limit=32):
        self._require_readable()
        require_message_vector_id(job_id)
        if type(limit) is not int or not 1 <= limit <= 32:
            raise MessageVectorStorageError("Record vector page bound is invalid.")
        if after is not None:
            if type(after) is not tuple or len(after) != 2:
                raise MessageVectorStorageError("Record vector cursor is invalid.")
            require_message_vector_id(after[0])
            if type(after[1]) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", after[1]) is None:
                raise MessageVectorStorageError("Record vector cursor is invalid.")
        space = self._space(job_id)
        rows = self._page(job_id, after, limit)
        terms = self._terms(job_id, tuple((row["version_id"], row["facet_digest"]) for row in rows))
        values = []
        for row in rows:
            raw = self._decode(row["vector_data"])
            require_vector_bytes(raw, space)
            source = RecordVectorReference(
                row["record_id"],
                row["version_id"],
                ObjectId(row["content_object_id"]),
                row["facet_id"],
                row["facet_digest"],
            )
            values.append(RecordVector(source, raw, terms.get(source.key, ())))
        return tuple(values)

    def _terms(self, job_id, keys):
        result = {}
        for row in self._term_rows(job_id, keys) if keys else ():
            terms = result.setdefault((row["version_id"], row["facet_digest"]), [])
            if len(terms) >= 2048:
                raise MessageVectorStorageError("Stored record lexical terms exceed the bound.")
            terms.append(MessageLexicalTerm(row["token"], row["term_count"]))
        return {key: tuple(value) for key, value in result.items()}
