"""One bounded PostgreSQL/pgvector physical layout; names and SQL never come from plugins."""

import struct
from hashlib import sha256

from psycopg import sql

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.storage import storage_payload_digest
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorIndexCapability,
    NativeVectorLayoutUnavailable,
    supports_message_text_layout,
)

INDEX_KIND = "postgresql.hnsw.float32.cosine.v1"
INDEX_RECIPE = {
    "index_kind": INDEX_KIND,
    "representation": "float32",
    "metric": "cosine",
    "algorithm": "hnsw",
    "m": 16,
    "ef_construction": 64,
    "ef_search": 64,
    "max_scan_tuples": 20000,
    "scan_mem_multiplier": 1,
    "query_work_mem_kib": 4096,
    "build_work_mem_kib": 65536,
    "parallel_build_workers": 0,
    "iterative_scan": "strict_order",
    "layout_version": 1,
}
INDEX_DIGEST = "sha256:" + storage_payload_digest(INDEX_RECIPE)
INDEX_CAPABILITY = NativeVectorIndexCapability(
    INDEX_KIND, INDEX_DIGEST, "hnsw", "float32", "cosine", "unit_l2", 1, 2000
)


def layout_name(job_id):
    # The full Job identity is checked in the table constraint and retained
    # intent. A truncated-name collision is an error, never shared custody.
    return "bnv_" + sha256(job_id.encode("ascii")).hexdigest()[:24]


def require_job(request, record, *, allow_finalize=False):
    if record is None:
        raise NativeVectorLayoutUnavailable("Native vector preparation Job is unavailable.")
    facts, descriptor = record.authorization.payload, record.ranking_descriptor
    space = request.vector_space
    if (
        record.job_id != request.job_id
        or record.authorization_digest != request.authorization_digest
        or record.acquisition_generation != request.acquisition_generation
        or record.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE
        or (
            record.inflight_operation is not None
            and not (
                allow_finalize
                and record.inflight_operation.operation_kind
                is RelevanceHostProjectionOperationKind.FINALIZE
            )
        )
        or facts["source_authority_id"] != MESSAGE_SOURCE_AUTHORITY_ID
        or facts["source_corpus_id"] != MESSAGE_SOURCE_CORPUS_ID
        or facts["source_plugin_id"] != MESSAGE_SOURCE_PLUGIN_ID
        or not supports_message_text_layout(record.facet_set)
        or descriptor.index_kind_id != INDEX_KIND
        or descriptor.index_kind_digest != INDEX_DIGEST
        or descriptor.vector_space_digest != space.digest
        or descriptor.dimensions != space.dimensions
        or descriptor.normalization != space.payload["normalization"]
        or descriptor.metric != "cosine"
        or not INDEX_CAPABILITY.supports(space)
    ):
        raise NativeVectorLayoutUnavailable("Native vector preparation differs from its Job.")


def request_facts(request, revision, history, runtime_user):
    # Acquisition changes are checked live, not used to give an old intent a
    # different identity when a replacement maintenance owner reconciles it.
    return {
        "job_id": request.job_id,
        "authorization_digest": request.authorization_digest,
        "vector_space": dict(request.vector_space.payload),
        "storage_revision": revision.to_payload(),
        "history": history.to_payload(),
        "runtime_user": runtime_user,
        "index_recipe": INDEX_RECIPE,
    }


def object_lock_key(namespace, job_id):
    return "branespace.native-vector:" + namespace + ":" + job_id


def index_name(job_id):
    return layout_name(job_id) + "_a"


def create_layout_sql(request, extension_schema, *, scope_digest):
    from branespace.data_layer.postgresql.transactions.change_tracking import tracked_create_sql

    table = layout_name(request.job_id)
    statement = sql.SQL(
        'CREATE TABLE {} (scope_digest TEXT COLLATE "C" NOT NULL, '
        'message_id TEXT COLLATE "C" NOT NULL, artifact_digest TEXT COLLATE "C" NOT NULL, '
        "vector_data {}.vector({}) NOT NULL, "
        "CONSTRAINT {} PRIMARY KEY(scope_digest,message_id), "
        "CONSTRAINT {} CHECK(scope_digest={}), "
        "CONSTRAINT {} FOREIGN KEY(artifact_digest,message_id) "
        "REFERENCES relevance_vector_payloads(artifact_digest,version_id) ON DELETE CASCADE, "
        "CONSTRAINT {} FOREIGN KEY(artifact_digest,scope_digest) "
        "REFERENCES relevance_vector_artifacts(artifact_digest,scope_digest))"
    ).format(
        sql.Identifier(table),
        sql.Identifier(extension_schema),
        sql.Literal(request.vector_space.dimensions),
        sql.Identifier(table + "_p"),
        sql.Identifier(table + "_s"),
        sql.Literal(scope_digest),
        sql.Identifier(table + "_f"),
        sql.Identifier(table + "_c"),
    )
    return tracked_create_sql(table, statement)


def create_index_sql(request, extension_schema):
    return sql.SQL(
        "CREATE INDEX CONCURRENTLY {} ON {} USING hnsw (vector_data {}.vector_cosine_ops) "
        "WITH (m=16, ef_construction=64)"
    ).format(
        sql.Identifier(index_name(request.job_id)),
        sql.Identifier(layout_name(request.job_id)),
        sql.Identifier(extension_schema),
    )


def to_native(value):
    return list(struct.unpack("<" + str(len(value) // 4) + "f", value))


def from_native(value):
    return struct.pack("<" + str(len(value)) + "f", *value)
