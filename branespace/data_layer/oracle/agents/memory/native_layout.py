"""One adapter-owned native shape for an authorized Memory shadow generation."""

from hashlib import sha256

from branespace.data_layer.common.memory_corpus.store import SelectedMemoryCorpusStore
from branespace.data_layer.oracle.agents.memory.native_indexes import (
    index_name,
    inspect_index,
    recipe_identity,
)
from branespace.data_layer.oracle.database.snapshots import decode
from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.models.native_vector_catalog import inspect_definition
from branespace.data_layer.oracle.substrate.memory_corpus import OracleMemoryCorpusStore
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from branespace.kernel.ports.memory.native_vector_layouts import (
    MemoryNativeVectorPreconditionUnavailable,
)


def layout_name(job_id):
    return "BMV_" + sha256(job_id.encode("ascii")).hexdigest()[:24].upper()


def require_target(connection, transactions, request, authorizations, *, building_index=False):
    record = authorizations.get(request.job_id)
    if (
        record is None
        or record.authorization_digest != request.authorization_digest
        or record.acquisition_generation != request.acquisition_generation
        or record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout Job authority changed."
        )
    job = row(
        connection,
        "SELECT job_type,state,payload_json FROM jobs WHERE id=:id",
        {"id": request.job_id},
    )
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
    store = OracleMemoryCorpusStore(
        connection, transactions, require_readable=lambda: transactions.require_readable(connection)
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
        or rebuild.target.desired_settings_revision != facts["desired_settings_revision"]
        or rebuild.target.vector_space.digest != target["vector_space"]["digest"]
        or rebuild.target.vector_space.payload["schema_id"] != target["vector_space"]["schema_id"]
        or rebuild.target.vector_space.payload["provider_id"] != target["provider"]["provider_id"]
        or rebuild.target.vector_space.payload["provider_plugin_id"]
        != target["provider"]["provider_plugin_id"]
        or rebuild.target.vector_space.model_id != target["model"]["model_id"]
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout target differs from its Job."
        )
    snapshot = store.snapshot(owner=owner)
    key = SelectedMemoryCorpusStore._key(owner)
    fence = row(
        connection,
        "SELECT job_id,phase FROM memory_corpus_write_fences WHERE scope_key=:key",
        {"key": key},
    )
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
        or rebuild.source.vector_space.payload["provider_id"] != source["embedding_provider_id"]
    ):
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory native layout source differs from its Job."
        )
    return key, owner, rebuild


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


def _literal(value):
    return "'" + value.replace("'", "''") + "'"


def definition(request, key, rebuild):
    return generation_definition(layout_name(request.job_id), key, rebuild.target)


def generation_definition(table, key, generation):
    columns = (
        ("SCOPE_KEY", "VARCHAR2", 64),
        ("GENERATION_PIN", "VARCHAR2", 255),
        ("MEMORY_ID", "VARCHAR2", 255),
        ("REVISION", "NUMBER", 19),
        ("VECTOR_DATA", "VECTOR", generation.vector_space.dimensions),
    )
    checks = {
        suffix: name + " IS NOT NULL" for suffix, (name, _, _) in zip("SGMRV", columns, strict=True)
    }
    checks["O"] = (
        "SCOPE_KEY=" + _literal(key) + " AND GENERATION_PIN=" + _literal(generation.generation_pin)
    )
    return dict(
        table=table,
        columns=columns,
        checks=checks,
        key_columns=tuple(name for name, _, _ in columns[:-1]),
        referenced_table="MEMORY_CORPUS_VECTORS",
    )


def inspect_layout(connection, request, key, rebuild, *, allow_index=False):
    table = layout_name(request.job_id)
    return inspect_definition(
        connection,
        **definition(request, key, rebuild),
        vector_index_name=index_name(table) if allow_index else None,
        inspect_vector_index=lambda: inspect_index(
            connection, table, empty_at_build=rebuild.checkpoint_sequence == 0
        ),
    )


def create_layout_sql(request, key, rebuild):
    return create_generation_sql(definition(request, key, rebuild))


def create_generation_sql(spec):
    table = spec["table"]
    declarations = []
    for suffix, (name, kind, size) in zip("SGMRV", spec["columns"], strict=True):
        datatype = (
            f"VARCHAR2({size} CHAR)"
            if kind == "VARCHAR2"
            else (f"NUMBER({size})" if kind == "NUMBER" else f"VECTOR({size}, FLOAT32, DENSE)")
        )
        declarations.append(f'{name} {datatype} CONSTRAINT "{table}_{suffix}" NOT NULL')
    keys = ",".join(spec["key_columns"])
    declarations += [
        f'CONSTRAINT "{table}_P" PRIMARY KEY({keys})',
        f'CONSTRAINT "{table}_O" CHECK({spec["checks"]["O"]})',
        f'CONSTRAINT "{table}_F" FOREIGN KEY({keys}) REFERENCES memory_corpus_vectors({keys}) ON DELETE CASCADE',
    ]
    return f'CREATE TABLE "{table}" (' + ", ".join(declarations) + ")"
