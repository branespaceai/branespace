from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
    _require_scope_matches_binding,
    _validate_memory_provider,
    _validate_memory_scope,
    _validate_reference,
    _validate_source,
    _validate_target_summary,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    _COMMAND_ORIGINS,
    _JOB_AUTHORIZATION_FIELDS,
    _JOB_METADATA_FIELDS,
    _MAX_SETTINGS_REVISION_UTF8_BYTES,
    MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_REVECTORIZE_BINDING_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_VERSION,
    MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID,
    MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_VERSION,
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
    _canonical_digest,
    _json_object,
    _require_bounded_text,
    _require_digest,
    _require_exact_fields,
    _require_false,
    _require_fixed_text,
    _require_schema_version,
    _require_uuid,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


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
