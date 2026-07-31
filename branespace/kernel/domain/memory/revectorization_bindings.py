from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    _AUTHORITY_SCOPE_FIELDS,
    _BINDING_FIELDS,
    _BOUND_TARGET_FIELDS,
    _CONNECTION_FIELDS,
    _CONTRACT_FIELDS,
    _DATA_EGRESS_FIELDS,
    _MAX_MODEL_ID_UTF8_BYTES,
    _MAX_SETTINGS_REVISION_UTF8_BYTES,
    _MEMORY_PROVIDER_FIELDS,
    _MEMORY_SCOPE_FIELDS,
    _MODEL_BINDING_CALLER_FIELDS,
    _MODEL_BINDING_FIELDS,
    _MODEL_BINDING_PROVIDER_FIELDS,
    _MODEL_FIELDS,
    _REFERENCE_FIELDS,
    _SOURCE_FIELDS,
    _TARGET_PROVIDER_FIELDS,
    _TARGET_SUMMARY_FIELDS,
    _VECTOR_SPACE_FIELDS,
    MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_VERSION,
    MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    MEMORY_REVECTORIZE_BINDING_SCHEMA_VERSION,
    MemoryRevectorizationValidationError,
    _canonical_digest,
    _json_object,
    _require_bounded_text,
    _require_builtin_json_types,
    _require_digest,
    _require_exact_fields,
    _require_fixed_text,
    _require_identifier,
    _require_schema_version,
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
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizeBinding:
    """Exact immutable Memory and child-embedding binding for one start attempt."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_memory_revectorize_binding_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        provider_id: str,
        provider_plugin_id: str,
        provider_activated_manifest_digest: str,
        provider_runtime_artifact_revision: str,
        memory_scope_id: str,
        memory_scope_digest: str,
        source_embedding_provider_id: str,
        source_embedding_model_id: str,
        source_vector_space_digest: str,
        target_embedding_binding_payload: Mapping[str, Any],
        target_embedding_authority_scope: ModelEmbeddingAuthorityScope,
        target_connection_type_digest: str,
        desired_settings_revision: str,
    ) -> MemoryRevectorizeBinding:
        if type(target_embedding_authority_scope) is not ModelEmbeddingAuthorityScope:
            raise MemoryRevectorizationValidationError(
                "target_embedding_authority_scope must be a ModelEmbeddingAuthorityScope."
            )
        return cls(
            {
                "schema_id": MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
                "schema_version": MEMORY_REVECTORIZE_BINDING_SCHEMA_VERSION,
                "provider": {
                    "provider_id": provider_id,
                    "provider_plugin_id": provider_plugin_id,
                    "capability_name": MEMORY_REVECTORIZE_CAPABILITY_NAME,
                    "risk_class": MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS.value,
                    "activated_manifest_digest": provider_activated_manifest_digest,
                    "runtime_artifact_revision": provider_runtime_artifact_revision,
                },
                "contract": {
                    "steward_plugin_id": MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                    "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
                    "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
                },
                "memory_scope": {
                    "memory_scope_id": memory_scope_id,
                    "digest": memory_scope_digest,
                },
                "source": {
                    "embedding_provider_id": source_embedding_provider_id,
                    "embedding_model_id": source_embedding_model_id,
                    "vector_space_schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                    "vector_space_digest": source_vector_space_digest,
                },
                "target_embedding": {
                    "binding": target_embedding_binding_payload,
                    "authority_scope": target_embedding_authority_scope.payload,
                    "connection": {
                        "connection_type_id": target_embedding_authority_scope.payload[
                            "connection"
                        ]["connection_type_id"],
                        "connection_type_digest": target_connection_type_digest,
                    },
                },
                "desired_settings_revision": desired_settings_revision,
                "provider_database_facet_id": MEMORY_PROVIDER_DATABASE_FACET_ID,
            }
        )

    @property
    def schema_id(self) -> str:
        return MEMORY_REVECTORIZE_BINDING_SCHEMA_ID

    @property
    def provider_id(self) -> str:
        return self.payload["provider"]["provider_id"]

    @property
    def provider_plugin_id(self) -> str:
        return self.payload["provider"]["provider_plugin_id"]

    @property
    def target_embedding_binding_digest(self) -> str:
        return _canonical_digest(self.payload["target_embedding"]["binding"])

    @property
    def target_embedding_authority_scope_digest(self) -> str:
        scope = ModelEmbeddingAuthorityScope.from_payload(
            self.payload["target_embedding"]["authority_scope"]
        )
        return scope.digest

    @property
    def digest(self) -> str:
        return memory_revectorize_binding_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizeAuthorityScope:
    """Stable direct-start authority derived only from one exact binding."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_revectorize_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeAuthorityScope:
        return cls(payload)

    @classmethod
    def from_binding(cls, binding: MemoryRevectorizeBinding) -> MemoryRevectorizeAuthorityScope:
        if type(binding) is not MemoryRevectorizeBinding:
            raise MemoryRevectorizationValidationError(
                "binding must be a MemoryRevectorizeBinding."
            )
        return cls(_authority_scope_payload_from_binding(binding))

    @property
    def schema_id(self) -> str:
        return MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return memory_revectorize_authority_scope_digest(self)


def validate_memory_revectorize_binding_payload(payload: Any) -> Mapping[str, Any]:
    binding = _json_object(payload, "Memory revectorization binding")
    _require_exact_fields(binding, _BINDING_FIELDS, "Memory revectorization binding")
    _require_fixed_text("schema_id", binding["schema_id"], MEMORY_REVECTORIZE_BINDING_SCHEMA_ID)
    _require_schema_version(
        binding["schema_version"],
        MEMORY_REVECTORIZE_BINDING_SCHEMA_VERSION,
        "Memory revectorization binding",
    )
    memory_provider = _validate_memory_provider(binding["provider"])
    _validate_memory_contract(binding["contract"])
    _validate_memory_scope(binding["memory_scope"])
    _validate_source(binding["source"])
    _validate_bound_target(binding["target_embedding"], memory_provider=memory_provider)
    _require_bounded_text(
        "desired_settings_revision",
        binding["desired_settings_revision"],
        maximum_utf8_bytes=_MAX_SETTINGS_REVISION_UTF8_BYTES,
    )
    _require_fixed_text(
        "provider_database_facet_id",
        binding["provider_database_facet_id"],
        MEMORY_PROVIDER_DATABASE_FACET_ID,
    )
    return freeze_json_like(binding)


def validate_memory_revectorize_authority_scope_payload(payload: Any) -> Mapping[str, Any]:
    scope = _json_object(payload, "Memory revectorization authority scope")
    _require_exact_fields(scope, _AUTHORITY_SCOPE_FIELDS, "Memory revectorization authority scope")
    _require_schema_version(
        scope["schema_version"],
        MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_VERSION,
        "Memory revectorization authority scope",
    )
    _validate_memory_provider(scope["provider"])
    _validate_memory_contract(scope["contract"])
    _validate_memory_scope(scope["memory_scope"])
    _validate_source(scope["source"])
    _validate_target_summary(scope["target_embedding"])
    _require_bounded_text(
        "desired_settings_revision",
        scope["desired_settings_revision"],
        maximum_utf8_bytes=_MAX_SETTINGS_REVISION_UTF8_BYTES,
    )
    _require_fixed_text(
        "provider_database_facet_id",
        scope["provider_database_facet_id"],
        MEMORY_PROVIDER_DATABASE_FACET_ID,
    )
    _require_digest("binding_digest", scope["binding_digest"])
    return freeze_json_like(scope)


def memory_revectorize_binding_digest(binding: MemoryRevectorizeBinding) -> str:
    if type(binding) is not MemoryRevectorizeBinding:
        raise MemoryRevectorizationValidationError("binding must be a MemoryRevectorizeBinding.")
    return _canonical_digest(binding.payload)


def memory_revectorize_authority_scope_digest(scope: MemoryRevectorizeAuthorityScope) -> str:
    if type(scope) is not MemoryRevectorizeAuthorityScope:
        raise MemoryRevectorizationValidationError(
            "scope must be a MemoryRevectorizeAuthorityScope."
        )
    return _canonical_digest(scope.payload)


def revalidate_memory_revectorize_authority_scope(
    scope: MemoryRevectorizeAuthorityScope,
    *,
    binding: MemoryRevectorizeBinding,
) -> MemoryRevectorizeAuthorityScope:
    _require_scope_matches_binding(scope, binding)
    return scope


def _authority_scope_payload_from_binding(
    binding: MemoryRevectorizeBinding,
) -> Mapping[str, Any]:
    return {
        "schema_version": MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_VERSION,
        "provider": binding.payload["provider"],
        "contract": binding.payload["contract"],
        "memory_scope": binding.payload["memory_scope"],
        "source": binding.payload["source"],
        "target_embedding": _target_summary_from_bound_target(binding.payload["target_embedding"]),
        "desired_settings_revision": binding.payload["desired_settings_revision"],
        "provider_database_facet_id": binding.payload["provider_database_facet_id"],
        "binding_digest": binding.digest,
    }


def _target_summary_from_bound_target(bound_target: Mapping[str, Any]) -> Mapping[str, Any]:
    model_binding = bound_target["binding"]
    model_scope = ModelEmbeddingAuthorityScope.from_payload(bound_target["authority_scope"])
    provider = model_binding["provider"]
    return {
        "provider": {
            "provider_id": provider["provider_id"],
            "provider_plugin_id": provider["provider_plugin_id"],
            "activated_manifest_digest": provider["activated_manifest_digest"],
            "runtime_artifact_revision": provider["runtime_artifact_revision"],
            "provider_class": provider["provider_class"],
        },
        "model": model_binding["model"],
        "vector_space": model_binding["vector_space"],
        "data_egress": {"class": provider["data_egress_class"]},
        "connection": bound_target["connection"],
        "binding": {
            "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
            "digest": _canonical_digest(model_binding),
        },
        "authority_scope": {
            "schema_id": MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
            "digest": model_scope.digest,
        },
    }


def _require_scope_matches_binding(
    scope: MemoryRevectorizeAuthorityScope,
    binding: MemoryRevectorizeBinding,
) -> None:
    if type(scope) is not MemoryRevectorizeAuthorityScope:
        raise MemoryRevectorizationValidationError(
            "scope must be a MemoryRevectorizeAuthorityScope."
        )
    if type(binding) is not MemoryRevectorizeBinding:
        raise MemoryRevectorizationValidationError("binding must be a MemoryRevectorizeBinding.")
    expected = MemoryRevectorizeAuthorityScope.from_binding(binding)
    if scope.payload != expected.payload:
        raise MemoryRevectorizationValidationError(
            "authority scope does not match its Memory revectorization binding."
        )


def _validate_memory_provider(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "Memory revectorization provider")
    _require_exact_fields(provider, _MEMORY_PROVIDER_FIELDS, "Memory revectorization provider")
    _require_distinct_provider_ids(provider)
    _require_fixed_text(
        "capability_name", provider["capability_name"], MEMORY_REVECTORIZE_CAPABILITY_NAME
    )
    _require_fixed_text(
        "risk_class", provider["risk_class"], MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS.value
    )
    _require_digest("provider activated_manifest_digest", provider["activated_manifest_digest"])
    _require_digest("provider runtime_artifact_revision", provider["runtime_artifact_revision"])
    return provider


def _validate_memory_contract(value: Any) -> None:
    contract = _json_object(value, "Memory revectorization contract")
    _require_exact_fields(contract, _CONTRACT_FIELDS, "Memory revectorization contract")
    _require_fixed_text(
        "contract steward_plugin_id",
        contract["steward_plugin_id"],
        MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    )
    _require_fixed_text("contract_id", contract["contract_id"], MEMORY_REVECTORIZE_CONTRACT_ID)
    _require_fixed_text(
        "contract_digest", contract["contract_digest"], MEMORY_REVECTORIZE_CONTRACT_DIGEST
    )


def _validate_memory_scope(value: Any) -> None:
    scope = _json_object(value, "Memory revectorization memory scope")
    _require_exact_fields(scope, _MEMORY_SCOPE_FIELDS, "Memory revectorization memory scope")
    _require_identifier("memory_scope_id", scope["memory_scope_id"])
    _require_digest("memory_scope digest", scope["digest"])


def _validate_source(value: Any) -> None:
    source = _json_object(value, "Memory revectorization source fingerprint")
    _require_exact_fields(source, _SOURCE_FIELDS, "Memory revectorization source fingerprint")
    _require_identifier("source embedding_provider_id", source["embedding_provider_id"])
    _require_bounded_text(
        "source embedding_model_id",
        source["embedding_model_id"],
        maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES,
    )
    _require_fixed_text(
        "source vector_space_schema_id",
        source["vector_space_schema_id"],
        MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    )
    _require_digest("source vector_space_digest", source["vector_space_digest"])


def _validate_bound_target(
    value: Any,
    *,
    memory_provider: Mapping[str, Any],
) -> None:
    target = _json_object(value, "Memory revectorization bound embedding target")
    _require_exact_fields(target, _BOUND_TARGET_FIELDS, "Memory revectorization bound target")
    model_binding = _validate_model_embedding_binding(target["binding"])
    model_scope = _validate_model_embedding_scope(target["authority_scope"])
    target_connection = _json_object(
        target["connection"],
        "Memory revectorization target connection seal",
    )
    _require_exact_fields(
        target_connection,
        _CONNECTION_FIELDS,
        "Memory revectorization target connection seal",
    )
    _require_identifier(
        "target connection_type_id",
        target_connection["connection_type_id"],
    )
    _require_digest(
        "target connection_type_digest",
        target_connection["connection_type_digest"],
    )

    caller = model_binding["caller"]
    if (
        caller["plugin_id"] != memory_provider["provider_plugin_id"]
        or caller["activated_manifest_digest"] != memory_provider["activated_manifest_digest"]
    ):
        raise MemoryRevectorizationValidationError(
            "target model embedding binding caller does not match the Memory provider."
        )

    model_provider = model_binding["provider"]
    expected_scope_identity = (
        model_provider["provider_id"],
        model_provider["provider_plugin_id"],
        model_provider["provider_class"],
        model_binding["model"]["model_id"],
        model_binding["vector_space"]["schema_id"],
        model_binding["vector_space"]["digest"],
        model_provider["data_egress_class"],
        model_provider["connection_type_id"],
    )
    actual_scope_identity = (
        model_scope["provider"]["provider_id"],
        model_scope["provider"]["provider_plugin_id"],
        model_scope["provider"]["provider_class"],
        model_scope["model"]["model_id"],
        model_scope["vector_space"]["schema_id"],
        model_scope["vector_space"]["digest"],
        model_scope["data_egress"]["class"],
        model_scope["connection"]["connection_type_id"],
    )
    if actual_scope_identity != expected_scope_identity:
        raise MemoryRevectorizationValidationError(
            "target model embedding binding and authority scope do not match."
        )
    if (
        target_connection["connection_type_id"] != model_provider["connection_type_id"]
        or target_connection["connection_type_id"]
        != model_scope["connection"]["connection_type_id"]
    ):
        raise MemoryRevectorizationValidationError(
            "target connection seal does not match the model embedding binding and scope."
        )


def _validate_model_embedding_binding(value: Any) -> Mapping[str, Any]:
    binding = _json_object(value, "target model embedding binding")
    _require_exact_fields(binding, _MODEL_BINDING_FIELDS, "target model embedding binding")
    _require_fixed_text(
        "model binding schema_id", binding["schema_id"], MODEL_EMBED_BINDING_SCHEMA_ID
    )
    _require_schema_version(
        binding["schema_version"],
        MODEL_EMBED_BINDING_SCHEMA_VERSION,
        "target model embedding binding",
    )

    caller = _json_object(binding["caller"], "target model embedding binding caller")
    _require_exact_fields(
        caller, _MODEL_BINDING_CALLER_FIELDS, "target model embedding binding caller"
    )
    _require_identifier("target model caller plugin_id", caller["plugin_id"])
    _require_digest(
        "target model caller activated_manifest_digest",
        caller["activated_manifest_digest"],
    )

    provider = _json_object(binding["provider"], "target model embedding provider")
    _require_exact_fields(
        provider, _MODEL_BINDING_PROVIDER_FIELDS, "target model embedding provider"
    )
    _require_distinct_provider_ids(provider)
    _require_fixed_text(
        "target capability_name", provider["capability_name"], MODEL_EMBED_CAPABILITY_NAME
    )
    _require_fixed_text(
        "target risk_class", provider["risk_class"], MODEL_EMBED_REQUIRED_RISK_CLASS.value
    )
    _require_digest(
        "target provider activated_manifest_digest", provider["activated_manifest_digest"]
    )
    _require_digest(
        "target provider runtime_artifact_revision", provider["runtime_artifact_revision"]
    )
    _require_fixed_text(
        "target provider_class", provider["provider_class"], PROVIDER_CLASS_LOCAL_RUNTIME
    )
    _require_fixed_text(
        "target data_egress_class",
        provider["data_egress_class"],
        DATA_EGRESS_CLASS_LOCAL_PROCESS,
    )
    _require_identifier("target connection_type_id", provider["connection_type_id"])

    contract = _json_object(binding["contract"], "target model embedding contract")
    _require_exact_fields(contract, _CONTRACT_FIELDS, "target model embedding contract")
    _require_fixed_text(
        "target contract steward_plugin_id",
        contract["steward_plugin_id"],
        MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    )
    _require_fixed_text("target contract_id", contract["contract_id"], MODEL_EMBED_CONTRACT_ID)
    _require_fixed_text(
        "target contract_digest", contract["contract_digest"], MODEL_EMBED_CONTRACT_DIGEST
    )

    model = _json_object(binding["model"], "target model embedding model")
    _require_exact_fields(model, _MODEL_FIELDS, "target model embedding model")
    _require_bounded_text(
        "target model_id", model["model_id"], maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES
    )
    vector_space = _json_object(binding["vector_space"], "target model embedding vector space")
    _require_exact_fields(vector_space, _VECTOR_SPACE_FIELDS, "target model embedding vector space")
    _require_fixed_text(
        "target vector-space schema_id",
        vector_space["schema_id"],
        MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    )
    _require_digest("target vector-space digest", vector_space["digest"])
    return binding


def _validate_model_embedding_scope(value: Any) -> Mapping[str, Any]:
    _require_builtin_json_types(value, active_container_ids=set())
    try:
        scope = ModelEmbeddingAuthorityScope.from_payload(value)
    except ModelEmbeddingAuthorityValidationError as exc:
        raise MemoryRevectorizationValidationError(
            "target model embedding authority scope is invalid."
        ) from exc
    if scope.payload["provider"]["provider_class"] != PROVIDER_CLASS_LOCAL_RUNTIME:
        raise MemoryRevectorizationValidationError(
            "target model embedding authority requires local_runtime."
        )
    if scope.payload["data_egress"]["class"] != DATA_EGRESS_CLASS_LOCAL_PROCESS:
        raise MemoryRevectorizationValidationError(
            "target model embedding authority requires local_process."
        )
    _require_identifier(
        "target authority connection_type_id",
        scope.payload["connection"]["connection_type_id"],
    )
    return scope.payload


def _validate_target_summary(value: Any) -> None:
    target = _json_object(value, "Memory revectorization target summary")
    _require_exact_fields(target, _TARGET_SUMMARY_FIELDS, "Memory revectorization target summary")
    provider = _json_object(target["provider"], "Memory revectorization target provider")
    _require_exact_fields(
        provider, _TARGET_PROVIDER_FIELDS, "Memory revectorization target provider"
    )
    _require_distinct_provider_ids(provider)
    _require_digest(
        "target provider activated_manifest_digest", provider["activated_manifest_digest"]
    )
    _require_digest(
        "target provider runtime_artifact_revision", provider["runtime_artifact_revision"]
    )
    _require_fixed_text(
        "target provider_class", provider["provider_class"], PROVIDER_CLASS_LOCAL_RUNTIME
    )
    model = _json_object(target["model"], "Memory revectorization target model")
    _require_exact_fields(model, _MODEL_FIELDS, "Memory revectorization target model")
    _require_bounded_text(
        "target model_id", model["model_id"], maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES
    )
    vector_space = _json_object(
        target["vector_space"], "Memory revectorization target vector space"
    )
    _require_exact_fields(
        vector_space, _VECTOR_SPACE_FIELDS, "Memory revectorization target vector space"
    )
    _require_fixed_text(
        "target vector-space schema_id",
        vector_space["schema_id"],
        MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    )
    _require_digest("target vector-space digest", vector_space["digest"])
    data_egress = _json_object(target["data_egress"], "Memory revectorization target egress")
    _require_exact_fields(data_egress, _DATA_EGRESS_FIELDS, "Memory revectorization target egress")
    _require_fixed_text("target data egress", data_egress["class"], DATA_EGRESS_CLASS_LOCAL_PROCESS)
    connection = _json_object(target["connection"], "Memory revectorization target connection")
    _require_exact_fields(
        connection, _CONNECTION_FIELDS, "Memory revectorization target connection"
    )
    _require_identifier("target connection_type_id", connection["connection_type_id"])
    _require_digest("target connection_type_digest", connection["connection_type_digest"])
    _validate_reference(
        target["binding"],
        field_name="target model embedding binding reference",
        schema_id=MODEL_EMBED_BINDING_SCHEMA_ID,
    )
    _validate_reference(
        target["authority_scope"],
        field_name="target model embedding authority-scope reference",
        schema_id=MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    )


def _validate_reference(value: Any, *, field_name: str, schema_id: str) -> None:
    reference = _json_object(value, field_name)
    _require_exact_fields(reference, _REFERENCE_FIELDS, field_name)
    _require_fixed_text(f"{field_name} schema_id", reference["schema_id"], schema_id)
    _require_digest(f"{field_name} digest", reference["digest"])


def _require_distinct_provider_ids(provider: Mapping[str, Any]) -> None:
    provider_id = _require_identifier("provider_id", provider["provider_id"])
    provider_plugin_id = _require_identifier("provider_plugin_id", provider["provider_plugin_id"])
    if provider_id == provider_plugin_id:
        raise MemoryRevectorizationValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )
