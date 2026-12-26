from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import MEMORY_REVECTORIZE_JOB_TYPE
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_SCHEMA_VERSION,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)

if TYPE_CHECKING:
    from branespace.kernel.domain.extensions.runtime import Job, JobState


NOW = "2026-07-18T09:00:00Z"


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


@dataclass(frozen=True)
class _Parts:
    binding: MemoryRevectorizeBinding
    scope: MemoryRevectorizeAuthorityScope
    metadata: MemoryRevectorizeJobMetadata


def _parts(*, source_vector_space_digest: str = _digest("4")) -> _Parts:
    memory_plugin_id = "ai.branespace.memory.fixture"
    target_provider_id = "fixture.ollama.embedding"
    target_provider_plugin_id = "ai.branespace.provider.ollama"
    target_model_id = "qwen3-embedding:0.6b"
    target_connection_type_id = "ollama.local.runtime"
    target_vector_space_digest = _digest("7")
    target_scope = ModelEmbeddingAuthorityScope.from_parts(
        provider_id=target_provider_id,
        provider_plugin_id=target_provider_plugin_id,
        provider_class=PROVIDER_CLASS_LOCAL_RUNTIME,
        model_id=target_model_id,
        vector_space_digest=target_vector_space_digest,
        data_egress_class=DATA_EGRESS_CLASS_LOCAL_PROCESS,
        connection_type_id=target_connection_type_id,
    )
    target_binding = {
        "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
        "schema_version": MODEL_EMBED_BINDING_SCHEMA_VERSION,
        "caller": {
            "plugin_id": memory_plugin_id,
            "activated_manifest_digest": _digest("1"),
        },
        "provider": {
            "provider_id": target_provider_id,
            "provider_plugin_id": target_provider_plugin_id,
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "risk_class": MODEL_EMBED_REQUIRED_RISK_CLASS.value,
            "activated_manifest_digest": _digest("5"),
            "runtime_artifact_revision": _digest("6"),
            "provider_class": PROVIDER_CLASS_LOCAL_RUNTIME,
            "data_egress_class": DATA_EGRESS_CLASS_LOCAL_PROCESS,
            "connection_type_id": target_connection_type_id,
        },
        "contract": {
            "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MODEL_EMBED_CONTRACT_ID,
            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
        },
        "model": {"model_id": target_model_id},
        "vector_space": {
            "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            "digest": target_vector_space_digest,
        },
    }
    binding = MemoryRevectorizeBinding.from_parts(
        provider_id="fixture.memory.revectorize",
        provider_plugin_id=memory_plugin_id,
        provider_activated_manifest_digest=_digest("1"),
        provider_runtime_artifact_revision=_digest("2"),
        memory_scope_id="agent.memory.scope.personal.v1",
        memory_scope_digest=_digest("3"),
        source_embedding_provider_id="fixture.previous.embedding",
        source_embedding_model_id="nomic-embed-text-v2-moe:latest",
        source_vector_space_digest=source_vector_space_digest,
        target_embedding_binding_payload=target_binding,
        target_embedding_authority_scope=target_scope,
        target_connection_type_digest=_digest("9"),
        desired_settings_revision="settings-revision-7",
    )
    scope = MemoryRevectorizeAuthorityScope.from_binding(binding)
    metadata = MemoryRevectorizeJobMetadata.from_binding(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        idempotency_request_digest=_digest("8"),
        binding=binding,
        authority_scope=scope,
    )
    return _Parts(binding=binding, scope=scope, metadata=metadata)


@contextmanager
def _job_transaction(home: Path):
    from branespace.data_layer.sqlite.database.manager import (
        connect_existing_database,
        database_path,
    )
    from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
    from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
    from branespace.kernel.services.extensions.runtime.service import RuntimeService

    with closing(connect_existing_database(database_path(home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        runtime = RuntimeService(
            runtime=SQLiteRuntimeStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            yield connection, runtime, scope


def _create_job_authorization(
    home: Path, *, parts: _Parts | None = None, persist_authorization: bool = True
) -> tuple[_Parts, Job, MemoryRevectorizeJobAuthorization]:
    from branespace.data_layer.sqlite.memory.revectorizations import (
        SQLiteMemoryRevectorizeJobAuthorizationStore,
    )

    parts = _parts() if parts is None else parts
    with _job_transaction(home) as (connection, runtime, scope):
        job = runtime.create_job_in_current_transaction(
            scope=scope,
            job_type=MEMORY_REVECTORIZE_JOB_TYPE,
            payload=parts.metadata.payload,
            actor_id=None,
        )
        authorization = MemoryRevectorizeJobAuthorization.from_parts(
            job_id=job.id,
            job_metadata=parts.metadata,
            binding=parts.binding,
            authority_scope=parts.scope,
        )
        if persist_authorization:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).create(
                authorization=authorization, now=NOW
            )
    return parts, job, authorization


def _make_terminal_state(
    home: Path,
    *,
    job: Job,
    authorization: MemoryRevectorizeJobAuthorization,
    terminal_state: JobState,
) -> None:
    from branespace.data_layer.sqlite.memory.revectorizations import (
        SQLiteMemoryRevectorizeJobAuthorizationStore,
    )
    from branespace.kernel.domain.extensions.runtime import JobState

    with _job_transaction(home) as (connection, runtime, scope):
        SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
            job_id=job.id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            expected_acquisition_generation=0,
            state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
            now=NOW,
        )
        if terminal_state is not JobState.CANCELLED:
            runtime.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id=None
            )
        runtime.transition_job_in_current_transaction(
            scope=scope, job_id=job.id, state=terminal_state, actor_id=None
        )


def _install_sealed_settings(connection) -> None:
    from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
        SQLitePluginSettingsStore,
    )

    SQLitePluginSettingsStore(connection).upsert(
        plugin_id="ai.branespace.memory.fixture",
        plugin_version="1.0.0",
        manifest_digest=_digest("1"),
        revision="settings-revision-7",
        settings={},
    )
