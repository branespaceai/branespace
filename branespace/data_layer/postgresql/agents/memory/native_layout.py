"""One adapter-owned native shape for an authorized Memory shadow generation."""

from hashlib import sha256

from psycopg import sql
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.memory_corpus.store import SelectedMemoryCorpusStore
from branespace.data_layer.postgresql.agents.memory.native_indexes import recipe_identity
from branespace.data_layer.postgresql.governance.composition.reads import decode
from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_definition
from branespace.data_layer.postgresql.substrate.memory_corpus import PostgreSQLMemoryCorpusStore
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from branespace.kernel.ports.memory.native_vector_layouts import (
    MemoryNativeVectorPreconditionUnavailable,
)


def layout_name(job_id):
    return "bmv_" + sha256(job_id.encode("ascii")).hexdigest()[:24]


def require_target(connection, transactions, request, authorizations, *, building_index=False):
    record = authorizations.get(request.job_id)
    if (
        record is None
        or record.authorization_digest != request.authorization_digest
        or record.acquisition_generation != request.acquisition_generation
        or (record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE)
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout Job authority changed."
        )
    job = connection.execute(
        "SELECT job_type,state,payload_json FROM jobs WHERE id=%(id)s", {"id": request.job_id}
    ).fetchone()
    if (
        job is None
        or job["job_type"] != "memory.revectorize.v1"
        or job["state"] not in ("queued", "running")
    ):
        raise MemoryNativeVectorPreconditionUnavailable("Memory native layout Job is unavailable.")
    metadata = MemoryRevectorizeJobMetadata.from_payload(decode(job["payload_json"]))
    facts = record.authorization.payload
    if metadata.digest != facts["job_metadata_digest"] or any(
        metadata.payload[field] != facts[field]
        for field in (
            "job_type",
            "provider",
            "memory_scope",
            "target_embedding",
            "desired_settings_revision",
            "binding",
            "authority_scope",
        )
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout Job metadata differs."
        )
    owner = MemoryCorpusOwner(record.provider_plugin_id, record.memory_scope_id)
    store = PostgreSQLMemoryCorpusStore(
        connection, transactions, require_readable=lambda: require_snapshot(connection)
    )
    rebuild = store.read_rebuild(owner=owner, job_id=request.job_id)
    target = facts["target_embedding"]
    expected_states = (
        ("building", "ready")
        if building_index is None
        else (("ready",) if building_index else ("building",))
    )
    if (
        rebuild is None
        or rebuild.state not in expected_states
        or rebuild.target.generation_pin != request.target_generation_pin
        or (rebuild.target.desired_settings_revision != facts["desired_settings_revision"])
        or (rebuild.target.vector_space.digest != target["vector_space"]["digest"])
        or (rebuild.target.vector_space.payload["schema_id"] != target["vector_space"]["schema_id"])
        or (rebuild.target.vector_space.payload["provider_id"] != target["provider"]["provider_id"])
        or (
            rebuild.target.vector_space.payload["provider_plugin_id"]
            != target["provider"]["provider_plugin_id"]
        )
        or (rebuild.target.vector_space.model_id != target["model"]["model_id"])
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout target differs from its Job."
        )
    snapshot = store.snapshot(owner=owner)
    key = SelectedMemoryCorpusStore._key(owner)
    fence = connection.execute(
        "SELECT job_id,phase FROM memory_corpus_write_fences WHERE scope_key=%(key)s", {"key": key}
    ).fetchone()
    if snapshot.generation != rebuild.source or fence != {
        "job_id": request.job_id,
        "phase": rebuild.state,
    }:
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout source or write fence changed."
        )
    source = metadata.payload["source"]
    if (
        rebuild.source.vector_space.digest != source["vector_space_digest"]
        or rebuild.source.vector_space.payload["schema_id"] != source["vector_space_schema_id"]
        or rebuild.source.vector_space.model_id != source["embedding_model_id"]
        or (rebuild.source.vector_space.payload["provider_id"] != source["embedding_provider_id"])
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout source differs from its Job."
        )
    return (key, owner, rebuild)


def layout_facts(request, revision, history, runtime_user, key, owner, rebuild):
    return {
        "corpus": "memory",
        "layout_version": 1,
        **recipe_identity(),
        "job_id": request.job_id,
        "authorization_digest": request.authorization_digest,
        "scope_key": key,
        "plugin_id": owner.plugin_id,
        "memory_scope_id": owner.memory_scope_id,
        "generation_pin": rebuild.target.generation_pin,
        "vector_space": rebuild.target.vector_space.payload,
        "desired_settings_revision": rebuild.target.desired_settings_revision,
        "storage_revision": revision.to_payload(),
        "history": history.to_payload(),
        "runtime_user": runtime_user,
    }


def require_snapshot(connection):
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise CoreStorageUnavailable("Memory native inspection requires a snapshot.")


def require_space(space):
    # Memory already admits both raw and unit-normalized embedding spaces.
    # Cosine HNSW handles either; the stored float32 values remain unchanged.
    if (
        type(space) is not ModelEmbeddingVectorSpace
        or not 1 <= space.dimensions <= 2000
        or space.payload["distance_metric"] != "cosine"
        or space.payload["normalization"] not in {"none", "unit_l2"}
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native vectors require float32 cosine vectors with 1..2000 dimensions."
        )


def object_lock_key(namespace, identity):
    return "branespace.memory-vector:" + namespace + ":" + identity


def generation_definition(table, key, generation):
    require_space(generation.vector_space)

    def literal(value):
        return "'" + value.replace("'", "''") + "'::text"

    return dict(
        table=table,
        columns=(
            ("scope_key", "text", -1, "C"),
            ("generation_pin", "text", -1, "C"),
            ("memory_id", "text", -1, "C"),
            ("revision", "bigint", -1, None),
            ("vector_data", "vector", generation.vector_space.dimensions, None),
        ),
        check_definition="CHECK (scope_key = "
        + literal(key)
        + " AND generation_pin = "
        + literal(generation.generation_pin)
        + ")",
        referenced_table="memory_corpus_vectors",
    )


def inspect_layout(connection, request, key, rebuild, *, allow_index=False):
    return inspect_definition(
        connection,
        **generation_definition(layout_name(request.job_id), key, rebuild.target),
        allow_index=allow_index,
    )


def create_generation_sql(table, key, generation, extension_schema):
    from branespace.data_layer.postgresql.transactions.change_tracking import tracked_create_sql

    require_space(generation.vector_space)
    statement = sql.SQL(
        'CREATE TABLE {} (scope_key TEXT COLLATE "C" NOT NULL, generation_pin TEXT COLLATE '
        '"C" NOT NULL, memory_id TEXT COLLATE "C" NOT NULL, revision BIGINT NOT NULL, '
        "vector_data {}.vector({}) NOT NULL, CONSTRAINT {} PRIMARY "
        "KEY(scope_key,generation_pin,memory_id,revision), CONSTRAINT {} CHECK(scope_key={} "
        "AND generation_pin={}), CONSTRAINT {} FOREIGN "
        "KEY(scope_key,generation_pin,memory_id,revision) REFERENCES "
        "memory_corpus_vectors(scope_key,generation_pin,memory_id,revision) ON DELETE "
        "CASCADE)"
    ).format(
        sql.Identifier(table),
        sql.Identifier(extension_schema),
        sql.Literal(generation.vector_space.dimensions),
        sql.Identifier(table + "_p"),
        sql.Identifier(table + "_s"),
        sql.Literal(key),
        sql.Literal(generation.generation_pin),
        sql.Identifier(table + "_f"),
    )
    return tracked_create_sql(table, statement)
