from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobMetadata,
)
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

NOW = "2026-07-18T08:00:00Z"


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


@dataclass(frozen=True)
class _AuthorizationParts:
    binding: MemoryRevectorizeBinding
    scope: MemoryRevectorizeAuthorityScope
    metadata: MemoryRevectorizeJobMetadata

    def authorization(self, *, job_id: str) -> MemoryRevectorizeJobAuthorization:
        return MemoryRevectorizeJobAuthorization.from_parts(
            job_id=job_id,
            job_metadata=self.metadata,
            binding=self.binding,
            authority_scope=self.scope,
        )


def _parts(
    *,
    provider_id: str = "fixture.memory.revectorize",
    provider_plugin_id: str = "ai.branespace.memory.fixture",
    memory_scope_id: str = "agent.memory.scope.personal.v1",
    memory_scope_digest: str = _digest("3"),
    source_space=None,
    target_space=None,
    default_source_vector_space_digest: str = _digest("4"),
) -> _AuthorizationParts:
    target_provider_id = "fixture.ollama.embedding"
    target_provider_plugin_id = "ai.branespace.provider.ollama"
    target_model_id = "qwen3-embedding:0.6b"
    target_vector_space_digest = _digest("7")
    if target_space is not None:
        target_provider_id = target_space.payload["provider_id"]
        target_provider_plugin_id = target_space.payload["provider_plugin_id"]
        target_model_id = target_space.model_id
        target_vector_space_digest = target_space.digest
    target_connection_type_id = "ollama.local.runtime"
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
            "plugin_id": provider_plugin_id,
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
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_activated_manifest_digest=_digest("1"),
        provider_runtime_artifact_revision=_digest("2"),
        memory_scope_id=memory_scope_id,
        memory_scope_digest=memory_scope_digest,
        source_embedding_provider_id="fixture.previous.embedding"
        if source_space is None
        else source_space.payload["provider_id"],
        source_embedding_model_id="nomic-embed-text-v2-moe:latest"
        if source_space is None
        else source_space.model_id,
        source_vector_space_digest=(
            default_source_vector_space_digest if source_space is None else source_space.digest
        ),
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
    return _AuthorizationParts(binding=binding, scope=scope, metadata=metadata)
