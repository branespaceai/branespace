"""Record encoding only: no driver, database selection, SQL or effect authority."""

import math
import struct

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalDocument,
    MessageLexicalTerm,
    MessageRasterFacet,
    MessageVector,
    MessageVectorCandidate,
    MessageVectorSearch,
    MessageVectorStorageError,
    require_message_vector_id,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionPublicationState

_TEXT_SPACE_COLUMNS = (
    "provider_id",
    "provider_plugin_id",
    "provider_artifact_digest",
    "model_id",
    "revision_kind",
    "revision_id",
    "dimensions",
    "query_preprocessing_id",
    "document_preprocessing_id",
    "normalization",
)
_PAIRING_COLUMNS = (
    ("pairing_text_text", "text:text"),
    ("pairing_text_raster", "text:raster_image"),
    ("pairing_raster_text", "raster_image:text"),
    ("pairing_raster_raster", "raster_image:raster_image"),
)
SPACE_COLUMNS = (
    *_TEXT_SPACE_COLUMNS,
    "space_schema_id",
    "raster_query_preprocessing_id",
    "raster_document_preprocessing_id",
    *(name for name, _ in _PAIRING_COLUMNS),
)


def require_native_search(request, record, publication):
    if type(request) is not MessageVectorSearch:
        raise MessageVectorStorageError("Native message vector search is invalid.")
    space = request.vector_space
    if (
        record is None
        or record.lifecycle_state is not RelevanceHostProjectionLifecycleState.PROMOTED
        or record.authorization_digest != request.authorization_digest
        or record.as_promoted_base_generation() != request.generation
        or publication is None
        or publication.job_id != record.job_id
        or publication.state is not ProjectionPublicationState.READY
        or publication.indexed_through_revision != request.generation.indexed_through_revision
        or (publication.base_job_id is not None and not publication.base_inheritance_complete)
    ):
        raise MessageVectorStorageError("Exact promoted message vector generation is unavailable.")
    facts, descriptor = record.authorization.payload, record.ranking_descriptor
    if (
        facts["source_authority_id"] != MESSAGE_SOURCE_AUTHORITY_ID
        or facts["source_corpus_id"] != MESSAGE_SOURCE_CORPUS_ID
        or facts["source_plugin_id"] != MESSAGE_SOURCE_PLUGIN_ID
        or not any(item.facet_id == "message.text" for item in record.facet_set.declarations)
        or descriptor.vector_space_digest != space.digest
        or descriptor.dimensions != space.dimensions
        or descriptor.normalization != space.payload["normalization"]
        or descriptor.metric != "cosine"
    ):
        raise MessageVectorStorageError("Native message vector search space differs.")
    require_vector_bytes(request.query_f32le, space)


def require_publication(job_id, vector_space, vectors, record):
    require_message_vector_id(job_id)
    if (
        type(vector_space) not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or type(vectors) is not tuple
        or not 1 <= len(vectors) <= 32
        or any(type(item) is not MessageVector for item in vectors)
        or len({item.key for item in vectors}) != len(vectors)
        or record is None
    ):
        raise MessageVectorStorageError("Message vector publication is invalid.")
    facts = record.authorization.payload
    descriptor = record.ranking_descriptor
    if (
        facts["job_id"] != job_id
        or facts["source_authority_id"] != MESSAGE_SOURCE_AUTHORITY_ID
        or facts["source_corpus_id"] != MESSAGE_SOURCE_CORPUS_ID
        or facts["source_plugin_id"] != MESSAGE_SOURCE_PLUGIN_ID
        or descriptor.vector_space_digest != vector_space.digest
        or descriptor.dimensions != vector_space.dimensions
        or descriptor.normalization != vector_space.payload["normalization"]
        or descriptor.metric != "cosine"
        or not any(item.facet_id == "message.text" for item in record.facet_set.declarations)
        or record.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE
    ):
        raise MessageVectorStorageError("Message vector Job or space differs.")
    for item in vectors:
        image = item.image_facet
        if image is not None and (
            type(vector_space) is not ModelMultimodalEmbeddingVectorSpace
            or not {"text:text", "text:raster_image"}.issubset(
                vector_space.payload["retrieval_pairings"]
            )
            or not any(
                (facet.facet_id, facet.facet_declaration_digest)
                == (image.facet_id, image.facet_declaration_digest)
                for facet in record.facet_set.declarations
            )
        ):
            raise MessageVectorStorageError("Message raster facet or alignment differs.")
        require_vector_bytes(item.vector_f32le, vector_space)


def eligible_message_sources(source_rows, vectors):
    sources = {item["message_id"]: item for item in source_rows}
    if {key: row["content_object_id"] for key, row in sources.items()} != {
        item.message_id: item.content_object_id.value for item in vectors
    }:
        raise MessageVectorStorageError("Exact eligible message content is unavailable.")
    return sources


def missing_message_versions(vectors, sources):
    versions = []
    for item in vectors:
        existing = sources[item.message_id]
        if existing["stored_content_id"] is None:
            versions.append((item.message_id, item.content_object_id.value))
        elif existing["stored_content_id"] != item.content_object_id.value:
            raise MessageVectorStorageError("Message vector source version conflicts.")
    return versions


def require_vector_bytes(raw, vector_space):
    if type(raw) is not bytes or len(raw) != vector_space.dimensions * 4:
        raise MessageVectorStorageError("Message vector dimensions differ.")
    values = struct.unpack("<" + str(vector_space.dimensions) + "f", raw)
    squared = math.fsum(value * value for value in values)
    if (
        not all(math.isfinite(value) for value in values)
        or squared == 0
        or (vector_space.payload["normalization"] == "unit_l2" and abs(squared - 1) > 1e-4)
    ):
        raise MessageVectorStorageError("Message vector values are invalid.")


def space_values(vector_space):
    if type(vector_space) not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace):
        raise MessageVectorStorageError("Vector space is invalid.")
    payload = vector_space.payload
    values = {
        **payload,
        "space_schema_id": payload["schema_id"],
        "raster_query_preprocessing_id": None,
        "raster_document_preprocessing_id": None,
        **{name: 0 for name, _ in _PAIRING_COLUMNS},
    }
    if type(vector_space) is ModelMultimodalEmbeddingVectorSpace:
        values.update(
            query_preprocessing_id=payload["text_query_preprocessing_id"],
            document_preprocessing_id=payload["text_document_preprocessing_id"],
            raster_query_preprocessing_id=payload["raster_query_preprocessing_id"],
            raster_document_preprocessing_id=payload["raster_document_preprocessing_id"],
            **{
                name: int(pairing in payload["retrieval_pairings"])
                for name, pairing in _PAIRING_COLUMNS
            },
        )
    return (vector_space.digest, *(values[name] for name in SPACE_COLUMNS))


def space_from_row(row):
    payload = {
        "schema_id": row["space_schema_id"],
        "encoding": "base64-f32le",
        "distance_metric": "cosine",
        **{name: row[name] for name in _TEXT_SPACE_COLUMNS},
    }
    if any(row[name] not in (0, 1) for name, _ in _PAIRING_COLUMNS):
        raise MessageVectorStorageError("Stored vector space pairings are invalid.")
    pairings = [pairing for name, pairing in _PAIRING_COLUMNS if row[name] == 1]
    if payload["schema_id"] == "model.embed.vector_space.v1":
        if (
            pairings
            or row["raster_query_preprocessing_id"] is not None
            or row["raster_document_preprocessing_id"] is not None
        ):
            raise MessageVectorStorageError("Stored text vector space differs.")
        result = ModelEmbeddingVectorSpace.from_payload(payload)
    elif payload["schema_id"] == "model.embed.multimodal.vector_space.v1":
        payload.update(
            text_query_preprocessing_id=payload.pop("query_preprocessing_id"),
            text_document_preprocessing_id=payload.pop("document_preprocessing_id"),
            raster_query_preprocessing_id=row["raster_query_preprocessing_id"],
            raster_document_preprocessing_id=row["raster_document_preprocessing_id"],
            aligned_modalities=["text", "raster_image"],
            retrieval_pairings=pairings,
        )
        result = ModelMultimodalEmbeddingVectorSpace.from_payload(payload)
    else:
        raise MessageVectorStorageError("Stored vector space schema is invalid.")
    if result.digest != row["space_digest"]:
        raise MessageVectorStorageError("Stored vector space differs.")
    return result


def lexical_terms_from_rows(rows):
    result = {}
    for row in rows:
        terms = result.setdefault(row["message_id"], [])
        if len(terms) >= 2048:
            raise MessageVectorStorageError("Stored message lexical terms exceed the bound.")
        terms.append(MessageLexicalTerm(row["token"], row["term_count"]))
    return {key: tuple(sorted(value, key=lambda item: item.token)) for key, value in result.items()}


def text_facet_message_ids(values):
    return tuple(item["message_id"] for item in values if item["facet_id"] == "message.text")


def facet_terms(item, terms):
    return terms.get(item["message_id"], ()) if item["facet_id"] == "message.text" else ()


def message_from_row(row, vector_space, lexical_terms):
    if row["vector_data"] is None:
        raise MessageVectorStorageError("Live vector artifact payload is unavailable.")
    raw = bytes(row["vector_data"])
    require_vector_bytes(raw, vector_space)
    image = None
    if row.get("material_evidence_digest") is not None:
        if type(vector_space) is not ModelMultimodalEmbeddingVectorSpace or not {
            "text:text",
            "text:raster_image",
        }.issubset(vector_space.payload["retrieval_pairings"]):
            raise MessageVectorStorageError("Message raster vector alignment differs.")
        image = MessageRasterFacet(
            row["facet_id"], row["facet_digest"], row["material_evidence_digest"]
        )
    elif row.get("facet_id", "message.text") != "message.text":
        raise MessageVectorStorageError("Message raster evidence is unavailable.")
    return MessageVector(
        row["message_id"], ObjectId(row["content_object_id"]), raw, lexical_terms, image
    )


def require_facet_page(job_id, after, limit):
    if after is not None and (
        type(after) is not tuple
        or len(after) != 2
        or type(after[1]) is not str
        or not 1 <= len(after[1]) <= 255
    ):
        raise MessageVectorStorageError("Message facet page cursor is invalid.")
    require_page(job_id, None if after is None else after[0], limit)


def require_page(job_id, after_message_id, limit):
    require_message_vector_id(job_id)
    if after_message_id is not None:
        require_message_vector_id(after_message_id)
    if type(limit) is not int or not 1 <= limit <= 32:
        raise MessageVectorStorageError("Message vector page bound is invalid.")


def require_candidates(job_id, vector_space, candidates):
    require_message_vector_id(job_id)
    if (
        type(vector_space) not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or type(candidates) is not tuple
        or len(candidates) > 32
        or any(type(item) is not MessageVectorCandidate for item in candidates)
        or any(item.image_facet is not None for item in candidates)
        or len({item.message_id for item in candidates}) != len(candidates)
    ):
        raise MessageVectorStorageError("Message vector candidate batch is invalid.")


def candidate_vectors_from_rows(candidates, vector_space, values, terms):
    expected = {item.message_id: item.content_object_id.value for item in candidates}
    if (
        len(values) > len(candidates)
        or len({item["message_id"] for item in values}) != len(values)
        or any(expected.get(item["message_id"]) != item["content_object_id"] for item in values)
    ):
        raise MessageVectorStorageError("Message vector candidate content differs.")
    found = {
        item["message_id"]: message_from_row(item, vector_space, terms.get(item["message_id"], ()))
        for item in values
    }
    return tuple(found[item.message_id] for item in candidates if item.message_id in found)


def lexical_document_from_row(row, terms):
    return MessageLexicalDocument(row["message_id"], ObjectId(row["content_object_id"]), terms)
