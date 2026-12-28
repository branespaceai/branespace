from __future__ import annotations

import unittest
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.governance.commands import (
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
    is_live_memory_revectorize_job_authorization_state,
    validate_memory_revectorize_job_authorization_state,
    validate_memory_revectorize_job_authorization_transition,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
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
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_MEMORY_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_MEMORY_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_MEMORY_SCOPE_DIGEST = "sha256:" + ("3" * 64)
_SOURCE_VECTOR_SPACE_DIGEST = "sha256:" + ("4" * 64)
_MODEL_MANIFEST_DIGEST = "sha256:" + ("5" * 64)
_MODEL_ARTIFACT_REVISION = "sha256:" + ("6" * 64)
_TARGET_VECTOR_SPACE_DIGEST = "sha256:" + ("7" * 64)
_IDEMPOTENCY_REQUEST_DIGEST = "sha256:" + ("8" * 64)
_CONNECTION_TYPE_DIGEST = "sha256:" + ("9" * 64)


class _StringSubclass(str):
    pass


def _target_binding_payload(
    *,
    caller_plugin_id: str = "ai.branespace.memory.fixture",
    caller_manifest_digest: str = _MEMORY_MANIFEST_DIGEST,
    provider_class: str = PROVIDER_CLASS_LOCAL_RUNTIME,
    data_egress_class: str = DATA_EGRESS_CLASS_LOCAL_PROCESS,
    connection_type_id: str | None = "ollama.local.runtime",
    risk_class: str = MODEL_EMBED_REQUIRED_RISK_CLASS.value,
) -> dict[str, Any]:
    return {
        "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
        "schema_version": MODEL_EMBED_BINDING_SCHEMA_VERSION,
        "caller": {
            "plugin_id": caller_plugin_id,
            "activated_manifest_digest": caller_manifest_digest,
        },
        "provider": {
            "provider_id": "fixture.ollama.embedding",
            "provider_plugin_id": "ai.branespace.provider.ollama",
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "risk_class": risk_class,
            "activated_manifest_digest": _MODEL_MANIFEST_DIGEST,
            "runtime_artifact_revision": _MODEL_ARTIFACT_REVISION,
            "provider_class": provider_class,
            "data_egress_class": data_egress_class,
            "connection_type_id": connection_type_id,
        },
        "contract": {
            "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MODEL_EMBED_CONTRACT_ID,
            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
        },
        "model": {"model_id": "qwen3-embedding:0.6b"},
        "vector_space": {
            "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            "digest": _TARGET_VECTOR_SPACE_DIGEST,
        },
    }


def _target_scope(
    *,
    provider_id: str = "fixture.ollama.embedding",
    provider_plugin_id: str = "ai.branespace.provider.ollama",
    provider_class: str = PROVIDER_CLASS_LOCAL_RUNTIME,
    model_id: str = "qwen3-embedding:0.6b",
    vector_space_digest: str = _TARGET_VECTOR_SPACE_DIGEST,
    data_egress_class: str = DATA_EGRESS_CLASS_LOCAL_PROCESS,
    connection_type_id: str | None = "ollama.local.runtime",
) -> ModelEmbeddingAuthorityScope:
    return ModelEmbeddingAuthorityScope.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=provider_class,
        model_id=model_id,
        vector_space_digest=vector_space_digest,
        data_egress_class=data_egress_class,
        connection_type_id=connection_type_id,
    )


def _binding(
    *,
    target_binding_payload: Mapping[str, Any] | None = None,
    target_scope: ModelEmbeddingAuthorityScope | None = None,
    target_connection_type_digest: str = _CONNECTION_TYPE_DIGEST,
    desired_settings_revision: str = "settings-revision-7",
) -> MemoryRevectorizeBinding:
    return MemoryRevectorizeBinding.from_parts(
        provider_id="fixture.memory.revectorize",
        provider_plugin_id="ai.branespace.memory.fixture",
        provider_activated_manifest_digest=_MEMORY_MANIFEST_DIGEST,
        provider_runtime_artifact_revision=_MEMORY_ARTIFACT_REVISION,
        memory_scope_id="agent.memory.scope.personal.v1",
        memory_scope_digest=_MEMORY_SCOPE_DIGEST,
        source_embedding_provider_id="fixture.previous.embedding",
        source_embedding_model_id="nomic-embed-text-v2-moe:latest",
        source_vector_space_digest=_SOURCE_VECTOR_SPACE_DIGEST,
        target_embedding_binding_payload=(
            _target_binding_payload() if target_binding_payload is None else target_binding_payload
        ),
        target_embedding_authority_scope=(
            _target_scope() if target_scope is None else target_scope
        ),
        target_connection_type_digest=target_connection_type_digest,
        desired_settings_revision=desired_settings_revision,
    )


def _scope(binding: MemoryRevectorizeBinding | None = None) -> MemoryRevectorizeAuthorityScope:
    return MemoryRevectorizeAuthorityScope.from_binding(_binding() if binding is None else binding)


def _metadata(
    binding: MemoryRevectorizeBinding | None = None,
    scope: MemoryRevectorizeAuthorityScope | None = None,
    *,
    command_origin: str = LOCAL_HTTP_COMMAND_ORIGIN,
    request_digest: str = _IDEMPOTENCY_REQUEST_DIGEST,
) -> MemoryRevectorizeJobMetadata:
    exact_binding = _binding() if binding is None else binding
    exact_scope = _scope(exact_binding) if scope is None else scope
    return MemoryRevectorizeJobMetadata.from_binding(
        command_origin=command_origin,
        idempotency_request_digest=request_digest,
        binding=exact_binding,
        authority_scope=exact_scope,
    )


def _mutable(payload: Mapping[str, Any]) -> dict[str, Any]:
    compatible = to_json_compatible(payload)
    assert isinstance(compatible, dict)
    return compatible


class MemoryRevectorizationDomainTests(unittest.TestCase):
    def test_exact_public_v1_identities(self) -> None:
        self.assertEqual(MEMORY_REVECTORIZE_BINDING_SCHEMA_ID, "memory.revectorize.binding.v1")
        self.assertEqual(
            MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
            "memory.revectorize.authority_scope.v1",
        )
        self.assertEqual(MEMORY_REVECTORIZE_JOB_TYPE, "memory.revectorize.v1")
        self.assertEqual(
            MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID,
            "memory.revectorize.job_metadata.v1",
        )
        self.assertEqual(
            MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
            "memory.revectorize.job_authorization.v1",
        )

    def test_schema_boolean_uppercase_digest_and_persistence_claims_fail_closed(self) -> None:
        binding = _binding()
        binding_payload = _mutable(binding.payload)
        binding_payload["schema_version"] = True
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeBinding.from_payload(binding_payload)

        binding_payload = _mutable(binding.payload)
        binding_payload["source"]["vector_space_digest"] = "sha256:" + ("A" * 64)
        with self.assertRaises(MemoryRevectorizationValidationError):
            MemoryRevectorizeBinding.from_payload(binding_payload)

        metadata = _metadata(binding)
        for field, value in (("payload_persisted", True), ("response_data_persisted", 0)):
            payload = _mutable(metadata.payload)
            payload[field] = value
            with self.subTest(field=field), self.assertRaises(MemoryRevectorizationValidationError):
                MemoryRevectorizeJobMetadata.from_payload(payload)

    def test_settings_revision_is_exact_bounded_and_digest_significant(self) -> None:
        first = _binding(desired_settings_revision="settings-revision-7")
        second = _binding(desired_settings_revision="settings-revision-8")
        self.assertNotEqual(first.digest, second.digest)
        for revision in (
            " settings-revision-7",
            "settings-revision-7 ",
            "",
            "x" * 256,
            _StringSubclass("settings-revision-7"),
        ):
            with (
                self.subTest(revision=revision),
                self.assertRaises(MemoryRevectorizationValidationError),
            ):
                _binding(desired_settings_revision=revision)

    def test_job_authorization_lifecycle_has_cancel_cutover_winner_fence(self) -> None:
        state = MemoryRevectorizeJobAuthorizationState
        valid_transitions = {
            (state.ACTIVE, state.CANCEL_REQUESTED),
            (state.ACTIVE, state.CUTOVER_RESERVED),
            (state.ACTIVE, state.INVALIDATED),
            (state.CANCEL_REQUESTED, state.INVALIDATED),
            (state.CUTOVER_RESERVED, state.INVALIDATED),
        }
        all_states = tuple(state)
        for current in all_states:
            for next_state in all_states:
                if (current, next_state) in valid_transitions:
                    validate_memory_revectorize_job_authorization_transition(current, next_state)
                else:
                    with (
                        self.subTest(current=current, next_state=next_state),
                        self.assertRaises(MemoryRevectorizationValidationError),
                    ):
                        validate_memory_revectorize_job_authorization_transition(
                            current,
                            next_state,
                        )

        self.assertIs(
            validate_memory_revectorize_job_authorization_state("cutover_reserved"),
            state.CUTOVER_RESERVED,
        )
        self.assertTrue(is_live_memory_revectorize_job_authorization_state(state.ACTIVE))
        self.assertTrue(is_live_memory_revectorize_job_authorization_state(state.CANCEL_REQUESTED))
        self.assertTrue(is_live_memory_revectorize_job_authorization_state(state.CUTOVER_RESERVED))
        self.assertFalse(is_live_memory_revectorize_job_authorization_state(state.INVALIDATED))
        with self.assertRaises(MemoryRevectorizationValidationError):
            validate_memory_revectorize_job_authorization_state(_StringSubclass("active"))


if __name__ == "__main__":
    unittest.main()
