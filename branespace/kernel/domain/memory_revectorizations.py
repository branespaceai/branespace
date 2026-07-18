from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_SCHEMA_VERSION,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)

MEMORY_REVECTORIZE_BINDING_SCHEMA_ID = "memory.revectorize.binding.v1"
MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID = "memory.revectorize.authority_scope.v1"
MEMORY_REVECTORIZE_JOB_TYPE = "memory.revectorize.v1"
MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID = "memory.revectorize.job_metadata.v1"
MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID = "memory.revectorize.job_authorization.v1"

MEMORY_REVECTORIZE_BINDING_SCHEMA_VERSION = 1
MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_VERSION = 1
MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_VERSION = 1

_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "provider",
        "contract",
        "memory_scope",
        "source",
        "target_embedding",
        "desired_settings_revision",
        "provider_database_facet_id",
    )
)
_MEMORY_PROVIDER_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
    )
)
_CONTRACT_FIELDS = frozenset(("steward_plugin_id", "contract_id", "contract_digest"))
_MEMORY_SCOPE_FIELDS = frozenset(("memory_scope_id", "digest"))
_SOURCE_FIELDS = frozenset(
    (
        "embedding_provider_id",
        "embedding_model_id",
        "vector_space_schema_id",
        "vector_space_digest",
    )
)
_BOUND_TARGET_FIELDS = frozenset(("binding", "authority_scope", "connection"))

_MODEL_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "caller",
        "provider",
        "contract",
        "model",
        "vector_space",
    )
)
_MODEL_BINDING_CALLER_FIELDS = frozenset(("plugin_id", "activated_manifest_digest"))
_MODEL_BINDING_PROVIDER_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
    )
)
_MODEL_FIELDS = frozenset(("model_id",))
_VECTOR_SPACE_FIELDS = frozenset(("schema_id", "digest"))

_AUTHORITY_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "provider",
        "contract",
        "memory_scope",
        "source",
        "target_embedding",
        "desired_settings_revision",
        "provider_database_facet_id",
        "binding_digest",
    )
)
_TARGET_SUMMARY_FIELDS = frozenset(
    (
        "provider",
        "model",
        "vector_space",
        "data_egress",
        "connection",
        "binding",
        "authority_scope",
    )
)
_TARGET_PROVIDER_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "provider_class",
    )
)
_DATA_EGRESS_FIELDS = frozenset(("class",))
_CONNECTION_FIELDS = frozenset(("connection_type_id", "connection_type_digest"))
_REFERENCE_FIELDS = frozenset(("schema_id", "digest"))

_JOB_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "job_type",
        "command_origin",
        "provider",
        "memory_scope",
        "source",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
        "idempotency_request_digest",
        "payload_persisted",
        "response_data_persisted",
    )
)
_JOB_AUTHORIZATION_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "job_id",
        "job_type",
        "job_metadata_digest",
        "provider",
        "memory_scope",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
    )
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_IDENTIFIER_UTF8_BYTES = 255
_MAX_MODEL_ID_UTF8_BYTES = 255
_MAX_SETTINGS_REVISION_UTF8_BYTES = 255
_COMMAND_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))


class MemoryRevectorizationValidationError(ValueError):
    """Raised when closed Memory revectorization authority data is invalid."""


class MemoryRevectorizeJobAuthorizationState(StrEnum):
    ACTIVE = "active"
    CANCEL_REQUESTED = "cancel_requested"
    CUTOVER_RESERVED = "cutover_reserved"
    INVALIDATED = "invalidated"


MEMORY_REVECTORIZE_JOB_AUTHORIZATION_TRANSITIONS = {
    MemoryRevectorizeJobAuthorizationState.ACTIVE: frozenset(
        (
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
            MemoryRevectorizeJobAuthorizationState.INVALIDATED,
        )
    ),
    MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED: frozenset(
        (MemoryRevectorizeJobAuthorizationState.INVALIDATED,)
    ),
    MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED: frozenset(
        (MemoryRevectorizeJobAuthorizationState.INVALIDATED,)
    ),
    MemoryRevectorizeJobAuthorizationState.INVALIDATED: frozenset(),
}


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


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizeJobMetadata:
    """Closed metadata-only payload persisted on a revectorization Job."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_revectorize_job_metadata_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeJobMetadata:
        return cls(payload)

    @classmethod
    def from_binding(
        cls,
        *,
        command_origin: str,
        idempotency_request_digest: str,
        binding: MemoryRevectorizeBinding,
        authority_scope: MemoryRevectorizeAuthorityScope,
    ) -> MemoryRevectorizeJobMetadata:
        _require_scope_matches_binding(authority_scope, binding)
        return cls(
            {
                "schema_id": MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID,
                "schema_version": MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_VERSION,
                "job_type": MEMORY_REVECTORIZE_JOB_TYPE,
                "command_origin": command_origin,
                "provider": binding.payload["provider"],
                "memory_scope": binding.payload["memory_scope"],
                "source": binding.payload["source"],
                "target_embedding": authority_scope.payload["target_embedding"],
                "desired_settings_revision": binding.payload["desired_settings_revision"],
                "binding": {
                    "schema_id": binding.schema_id,
                    "digest": binding.digest,
                },
                "authority_scope": {
                    "schema_id": authority_scope.schema_id,
                    "digest": authority_scope.digest,
                },
                "idempotency_request_digest": idempotency_request_digest,
                "payload_persisted": False,
                "response_data_persisted": False,
            }
        )

    @property
    def digest(self) -> str:
        return memory_revectorize_job_metadata_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizeJobAuthorization:
    """Immutable non-bearer authorization identity for one exact durable Job."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_revectorize_job_authorization_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeJobAuthorization:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        job_id: str,
        job_metadata: MemoryRevectorizeJobMetadata,
        binding: MemoryRevectorizeBinding,
        authority_scope: MemoryRevectorizeAuthorityScope,
    ) -> MemoryRevectorizeJobAuthorization:
        _require_metadata_matches_binding(job_metadata, binding, authority_scope)
        return cls(
            {
                "schema_id": MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
                "schema_version": MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_VERSION,
                "job_id": job_id,
                "job_type": MEMORY_REVECTORIZE_JOB_TYPE,
                "job_metadata_digest": job_metadata.digest,
                "provider": binding.payload["provider"],
                "memory_scope": binding.payload["memory_scope"],
                "target_embedding": authority_scope.payload["target_embedding"],
                "desired_settings_revision": binding.payload["desired_settings_revision"],
                "binding": job_metadata.payload["binding"],
                "authority_scope": job_metadata.payload["authority_scope"],
            }
        )

    @property
    def job_id(self) -> str:
        return self.payload["job_id"]

    @property
    def digest(self) -> str:
        return memory_revectorize_job_authorization_digest(self)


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


def validate_memory_revectorize_job_metadata_payload(payload: Any) -> Mapping[str, Any]:
    metadata = _json_object(payload, "Memory revectorization Job metadata")
    _require_exact_fields(metadata, _JOB_METADATA_FIELDS, "Memory revectorization Job metadata")
    _require_fixed_text(
        "schema_id", metadata["schema_id"], MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID
    )
    _require_schema_version(
        metadata["schema_version"],
        MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_VERSION,
        "Memory revectorization Job metadata",
    )
    _require_fixed_text("job_type", metadata["job_type"], MEMORY_REVECTORIZE_JOB_TYPE)
    if (
        type(metadata["command_origin"]) is not str
        or metadata["command_origin"] not in _COMMAND_ORIGINS
    ):
        raise MemoryRevectorizationValidationError("command_origin is unsupported.")
    _validate_memory_provider(metadata["provider"])
    _validate_memory_scope(metadata["memory_scope"])
    _validate_source(metadata["source"])
    _validate_target_summary(metadata["target_embedding"])
    _require_bounded_text(
        "desired_settings_revision",
        metadata["desired_settings_revision"],
        maximum_utf8_bytes=_MAX_SETTINGS_REVISION_UTF8_BYTES,
    )
    _validate_reference(
        metadata["binding"],
        field_name="Memory revectorization binding reference",
        schema_id=MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    )
    _validate_reference(
        metadata["authority_scope"],
        field_name="Memory revectorization authority-scope reference",
        schema_id=MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest("idempotency_request_digest", metadata["idempotency_request_digest"])
    _require_false("payload_persisted", metadata["payload_persisted"])
    _require_false("response_data_persisted", metadata["response_data_persisted"])
    return freeze_json_like(metadata)


def validate_memory_revectorize_job_authorization_payload(payload: Any) -> Mapping[str, Any]:
    authorization = _json_object(payload, "Memory revectorization Job authorization")
    _require_exact_fields(
        authorization,
        _JOB_AUTHORIZATION_FIELDS,
        "Memory revectorization Job authorization",
    )
    _require_fixed_text(
        "schema_id",
        authorization["schema_id"],
        MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
    )
    _require_schema_version(
        authorization["schema_version"],
        MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_VERSION,
        "Memory revectorization Job authorization",
    )
    _require_uuid("job_id", authorization["job_id"])
    _require_fixed_text("job_type", authorization["job_type"], MEMORY_REVECTORIZE_JOB_TYPE)
    _require_digest("job_metadata_digest", authorization["job_metadata_digest"])
    _validate_memory_provider(authorization["provider"])
    _validate_memory_scope(authorization["memory_scope"])
    _validate_target_summary(authorization["target_embedding"])
    _require_bounded_text(
        "desired_settings_revision",
        authorization["desired_settings_revision"],
        maximum_utf8_bytes=_MAX_SETTINGS_REVISION_UTF8_BYTES,
    )
    _validate_reference(
        authorization["binding"],
        field_name="Memory revectorization binding reference",
        schema_id=MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    )
    _validate_reference(
        authorization["authority_scope"],
        field_name="Memory revectorization authority-scope reference",
        schema_id=MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    return freeze_json_like(authorization)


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


def memory_revectorize_job_metadata_digest(metadata: MemoryRevectorizeJobMetadata) -> str:
    if type(metadata) is not MemoryRevectorizeJobMetadata:
        raise MemoryRevectorizationValidationError(
            "metadata must be a MemoryRevectorizeJobMetadata."
        )
    return _canonical_digest(metadata.payload)


def memory_revectorize_job_authorization_digest(
    authorization: MemoryRevectorizeJobAuthorization,
) -> str:
    if type(authorization) is not MemoryRevectorizeJobAuthorization:
        raise MemoryRevectorizationValidationError(
            "authorization must be a MemoryRevectorizeJobAuthorization."
        )
    return _canonical_digest(authorization.payload)


def revalidate_memory_revectorize_authority_scope(
    scope: MemoryRevectorizeAuthorityScope,
    *,
    binding: MemoryRevectorizeBinding,
) -> MemoryRevectorizeAuthorityScope:
    _require_scope_matches_binding(scope, binding)
    return scope


def revalidate_memory_revectorize_job_metadata(
    metadata: MemoryRevectorizeJobMetadata,
    *,
    binding: MemoryRevectorizeBinding,
    authority_scope: MemoryRevectorizeAuthorityScope,
) -> MemoryRevectorizeJobMetadata:
    _require_metadata_matches_binding(metadata, binding, authority_scope)
    return metadata


def revalidate_memory_revectorize_job_authorization(
    authorization: MemoryRevectorizeJobAuthorization,
    *,
    job_metadata: MemoryRevectorizeJobMetadata,
    binding: MemoryRevectorizeBinding,
    authority_scope: MemoryRevectorizeAuthorityScope,
) -> MemoryRevectorizeJobAuthorization:
    if type(authorization) is not MemoryRevectorizeJobAuthorization:
        raise MemoryRevectorizationValidationError(
            "authorization must be a MemoryRevectorizeJobAuthorization."
        )
    expected = MemoryRevectorizeJobAuthorization.from_parts(
        job_id=authorization.job_id,
        job_metadata=job_metadata,
        binding=binding,
        authority_scope=authority_scope,
    )
    if authorization.payload != expected.payload:
        raise MemoryRevectorizationValidationError(
            "Job authorization does not match its sealed revectorization inputs."
        )
    return authorization


def validate_memory_revectorize_job_authorization_state(
    value: MemoryRevectorizeJobAuthorizationState | str,
) -> MemoryRevectorizeJobAuthorizationState:
    if type(value) is MemoryRevectorizeJobAuthorizationState:
        return value
    if type(value) is str:
        try:
            return MemoryRevectorizeJobAuthorizationState(value)
        except ValueError as exc:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization state is unsupported."
            ) from exc
    raise MemoryRevectorizationValidationError(
        "Memory revectorization Job authorization state must be a string."
    )


def validate_memory_revectorize_job_authorization_transition(
    current: MemoryRevectorizeJobAuthorizationState | str,
    next_state: MemoryRevectorizeJobAuthorizationState | str,
) -> None:
    current_state = validate_memory_revectorize_job_authorization_state(current)
    normalized_next = validate_memory_revectorize_job_authorization_state(next_state)
    if normalized_next not in MEMORY_REVECTORIZE_JOB_AUTHORIZATION_TRANSITIONS[current_state]:
        raise MemoryRevectorizationValidationError(
            "invalid Memory revectorization Job authorization transition: "
            f"{current_state.value} -> {normalized_next.value}."
        )


def is_live_memory_revectorize_job_authorization_state(
    state: MemoryRevectorizeJobAuthorizationState | str,
) -> bool:
    return (
        validate_memory_revectorize_job_authorization_state(state)
        is not MemoryRevectorizeJobAuthorizationState.INVALIDATED
    )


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


def _require_metadata_matches_binding(
    metadata: MemoryRevectorizeJobMetadata,
    binding: MemoryRevectorizeBinding,
    authority_scope: MemoryRevectorizeAuthorityScope,
) -> None:
    if type(metadata) is not MemoryRevectorizeJobMetadata:
        raise MemoryRevectorizationValidationError(
            "metadata must be a MemoryRevectorizeJobMetadata."
        )
    _require_scope_matches_binding(authority_scope, binding)
    expected = MemoryRevectorizeJobMetadata.from_binding(
        command_origin=metadata.payload["command_origin"],
        idempotency_request_digest=metadata.payload["idempotency_request_digest"],
        binding=binding,
        authority_scope=authority_scope,
    )
    if metadata.payload != expected.payload:
        raise MemoryRevectorizationValidationError(
            "Job metadata does not match its sealed revectorization inputs."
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


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    try:
        return scoped_authority_scope_digest(payload)
    except ScopedPermissionValidationError as exc:
        raise MemoryRevectorizationValidationError(
            "Memory revectorization data is not canonical JSON."
        ) from exc


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryRevectorizationValidationError(f"{field_name} must be a JSON object.")
    try:
        _require_builtin_json_types(value, active_container_ids=set())
        compatible = to_json_compatible(value)
    except MemoryRevectorizationValidationError:
        raise
    except JsonValueValidationError as exc:
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise MemoryRevectorizationValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_builtin_json_types(value: Any, *, active_container_ids: set[int]) -> None:
    if value is None or type(value) in {bool, int, float, str}:
        return
    if isinstance(value, Mapping):
        container_id = id(value)
        if container_id in active_container_ids:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization data must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for key, nested_value in value.items():
                if type(key) is not str:
                    raise MemoryRevectorizationValidationError(
                        "Memory revectorization object keys must be built-in strings."
                    )
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        except MemoryRevectorizationValidationError:
            raise
        except Exception as exc:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization data could not be read."
            ) from exc
        finally:
            active_container_ids.remove(container_id)
        return
    if type(value) is list:
        container_id = id(value)
        if container_id in active_container_ids:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization data must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for nested_value in value:
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        finally:
            active_container_ids.remove(container_id)
        return
    raise MemoryRevectorizationValidationError(
        "Memory revectorization values must use exact built-in JSON types."
    )


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise MemoryRevectorizationValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if type(value) is not int or value != expected:
        raise MemoryRevectorizationValidationError(f"{field_name} schema_version is unsupported.")


def _require_fixed_text(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise MemoryRevectorizationValidationError(f"{field_name} is unsupported.")


def _require_identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
        or len(value.encode("utf-8")) > _MAX_IDENTIFIER_UTF8_BYTES
    ):
        raise MemoryRevectorizationValidationError(f"{field_name} is invalid.")
    return value


def _require_bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str:
        raise MemoryRevectorizationValidationError(f"{field_name} must be a string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise MemoryRevectorizationValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if not value or value != value.strip():
        raise MemoryRevectorizationValidationError(f"{field_name} must not be empty or padded.")
    if len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise MemoryRevectorizationValidationError(f"{field_name} is too long.")
    return value


def _require_digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be a canonical sha256 digest."
        )
    return value


def _require_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise MemoryRevectorizationValidationError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be a canonical UUID."
        ) from exc
    if str(parsed) != value:
        raise MemoryRevectorizationValidationError(f"{field_name} must be a canonical UUID.")
    return value


def _require_false(field_name: str, value: Any) -> None:
    if type(value) is not bool or value is not False:
        raise MemoryRevectorizationValidationError(f"{field_name} must be false.")
