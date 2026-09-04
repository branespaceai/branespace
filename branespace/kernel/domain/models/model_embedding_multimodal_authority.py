from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    ModelMultimodalEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    bounded_text as _bounded_text,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    canonical_uuid as _uuid,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    digest as _digest,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    exact_fields as _exact_fields,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    identifier as _identifier,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    json_array as _json_array,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    json_object as _json_object,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    literal as _literal,
)
from branespace.kernel.domain.models._model_embedding_multimodal_authority_primitives import (
    schema_version as _schema_version,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES,
    MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID,
    MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_ID,
    MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
    MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
    MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
    ModelMultimodalEmbeddingRequest,
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    DATA_EGRESS_CLASS_LOCAL_NETWORK,
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    DATA_EGRESS_CLASS_NONE,
    DATA_EGRESS_CLASS_USER_OWNED_REMOTE,
    MODEL_INFER_DATA_EGRESS_CLASSES,
    MODEL_INFER_PROVIDER_CLASSES,
    PROVIDER_CLASS_CLOUD_API,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    PROVIDER_CLASS_LOCAL_RUNTIME,
    PROVIDER_CLASS_USER_OWNED_REMOTE_RUNTIME,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)

MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_VERSION = 1
MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
MODEL_EMBED_MULTIMODAL_MAX_PREREQUISITE_AUTHORITIES = 16
MODEL_EMBED_MULTIMODAL_MAX_DEADLINE_UNIX_MS = 9_007_199_254_740_991

_BINDING_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "caller",
        "recipient",
        "provider",
        "contract",
        "model",
        "vector_space",
        "permitted_input",
        "data_egress",
        "connection",
        "operation",
        "prerequisite_authorities",
    }
)
_AUTHORITY_SCOPE_FIELDS = (_BINDING_FIELDS - {"schema_id"}) | {"binding_digest"}
_CALLER_FIELDS = frozenset({"plugin_id", "activated_manifest_digest"})
_RECIPIENT_FIELDS = frozenset({"recipient_id", "recipient_digest"})
_PROVIDER_FIELDS = frozenset(
    {
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "provider_artifact_digest",
        "provider_class",
    }
)
_CONTRACT_FIELDS = frozenset({"steward_plugin_id", "contract_id", "contract_digest"})
_MODEL_FIELDS = frozenset({"model_id"})
_VECTOR_SPACE_FIELDS = frozenset({"schema_id", "digest"})
_PERMITTED_INPUT_FIELDS = frozenset({"modalities", "purpose"})
_DATA_EGRESS_FIELDS = frozenset({"class", "destination_id"})
_CONNECTION_FIELDS = frozenset(
    {"connection_type_id", "connection_type_digest", "connection_binding_digest"}
)
_OPERATION_FIELDS = frozenset(
    {
        "operation_id",
        "operation_nonce",
        "operation_context_schema_id",
        "operation_context_digest",
        "deadline_unix_ms",
    }
)
_PREREQUISITE_AUTHORITY_FIELDS = frozenset(
    {
        "caller_plugin_id",
        "capability_name",
        "risk_class",
        "authority_scope_schema_id",
        "authority_scope_digest",
    }
)

_PURPOSES = frozenset({MODEL_EMBED_QUERY_PURPOSE, MODEL_EMBED_DOCUMENT_PURPOSE})
_PROVIDER_EGRESS_CLASSES = {
    PROVIDER_CLASS_DETERMINISTIC_TEST: frozenset(
        {DATA_EGRESS_CLASS_NONE, DATA_EGRESS_CLASS_LOCAL_PROCESS}
    ),
    PROVIDER_CLASS_CLOUD_API: frozenset({DATA_EGRESS_CLASS_EXTERNAL_PROVIDER}),
    PROVIDER_CLASS_COMPOSITE_MODEL: frozenset({DATA_EGRESS_CLASS_DELEGATED}),
    PROVIDER_CLASS_LOCAL_RUNTIME: frozenset(
        {DATA_EGRESS_CLASS_LOCAL_PROCESS, DATA_EGRESS_CLASS_LOCAL_NETWORK}
    ),
    PROVIDER_CLASS_USER_OWNED_REMOTE_RUNTIME: frozenset({DATA_EGRESS_CLASS_USER_OWNED_REMOTE}),
}
_CONNECTION_REQUIRED_EGRESS_CLASSES = frozenset(
    {
        DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
        DATA_EGRESS_CLASS_LOCAL_NETWORK,
        DATA_EGRESS_CLASS_USER_OWNED_REMOTE,
    }
)
_CONNECTION_FORBIDDEN_EGRESS_CLASSES = frozenset(
    {
        DATA_EGRESS_CLASS_DELEGATED,
        DATA_EGRESS_CLASS_LOCAL_PROCESS,
        DATA_EGRESS_CLASS_NONE,
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class ModelMultimodalEmbeddingBinding:
    """Exact, callable-free binding for one bounded multimodal embedding operation."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_embedding_multimodal_binding_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelMultimodalEmbeddingBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        caller_plugin_id: str,
        caller_activated_manifest_digest: str,
        recipient_id: str,
        recipient_digest: str,
        provider_id: str,
        provider_plugin_id: str,
        provider_activated_manifest_digest: str,
        provider_runtime_artifact_revision: str,
        provider_artifact_digest: str,
        provider_class: str,
        model_id: str,
        vector_space: ModelMultimodalEmbeddingVectorSpace,
        permitted_modalities: Sequence[str],
        purpose: str,
        data_egress_class: str,
        egress_destination_id: str,
        connection_type_id: str | None,
        connection_type_digest: str | None,
        connection_binding_digest: str | None,
        operation_id: str,
        operation_nonce: str,
        operation_context_schema_id: str,
        operation_context_digest: str,
        deadline_unix_ms: int,
        prerequisite_grants: Sequence[ScopedPermissionGrant] = (),
    ) -> ModelMultimodalEmbeddingBinding:
        vector_space = _require_vector_space(vector_space)
        vector_payload = vector_space.payload
        if (
            vector_payload["provider_id"] != provider_id
            or vector_payload["provider_plugin_id"] != provider_plugin_id
            or vector_payload["provider_artifact_digest"] != provider_artifact_digest
            or vector_payload["model_id"] != model_id
        ):
            raise ModelMultimodalEmbeddingAuthorityValidationError(
                "multimodal embedding vector space does not match its provider binding."
            )
        prerequisite_authorities = _grant_payloads(prerequisite_grants)
        binding = cls(
            {
                "schema_id": MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_ID,
                "schema_version": MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_VERSION,
                "caller": {
                    "plugin_id": caller_plugin_id,
                    "activated_manifest_digest": caller_activated_manifest_digest,
                },
                "recipient": {
                    "recipient_id": recipient_id,
                    "recipient_digest": recipient_digest,
                },
                "provider": {
                    "provider_id": provider_id,
                    "provider_plugin_id": provider_plugin_id,
                    "capability_name": MODEL_EMBED_CAPABILITY_NAME,
                    "risk_class": MODEL_EMBED_REQUIRED_RISK_CLASS.value,
                    "activated_manifest_digest": provider_activated_manifest_digest,
                    "runtime_artifact_revision": provider_runtime_artifact_revision,
                    "provider_artifact_digest": provider_artifact_digest,
                    "provider_class": provider_class,
                },
                "contract": {
                    "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
                    "contract_id": MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
                    "contract_digest": MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
                },
                "model": {"model_id": model_id},
                "vector_space": {
                    "schema_id": MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
                    "digest": vector_space.digest,
                },
                "permitted_input": {
                    "modalities": list(permitted_modalities),
                    "purpose": purpose,
                },
                "data_egress": {
                    "class": data_egress_class,
                    "destination_id": egress_destination_id,
                },
                "connection": {
                    "connection_type_id": connection_type_id,
                    "connection_type_digest": connection_type_digest,
                    "connection_binding_digest": connection_binding_digest,
                },
                "operation": {
                    "operation_id": operation_id,
                    "operation_nonce": operation_nonce,
                    "operation_context_schema_id": operation_context_schema_id,
                    "operation_context_digest": operation_context_digest,
                    "deadline_unix_ms": deadline_unix_ms,
                },
                "prerequisite_authorities": prerequisite_authorities,
            }
        )
        return revalidate_model_embedding_multimodal_binding(
            binding,
            expected_vector_space=vector_space,
        )

    @property
    def schema_id(self) -> str:
        return MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_ID

    @property
    def caller_plugin_id(self) -> str:
        return self.payload["caller"]["plugin_id"]

    @property
    def operation_id(self) -> str:
        return self.payload["operation"]["operation_id"]

    @property
    def digest(self) -> str:
        return model_embedding_multimodal_binding_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class ModelMultimodalEmbeddingAuthorityScope:
    """One operation-specific, non-bearer multimodal model authority scope."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_embedding_multimodal_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelMultimodalEmbeddingAuthorityScope:
        return cls(payload)

    @classmethod
    def from_binding(
        cls,
        binding: ModelMultimodalEmbeddingBinding,
        *,
        expected_vector_space: ModelMultimodalEmbeddingVectorSpace,
    ) -> ModelMultimodalEmbeddingAuthorityScope:
        binding = revalidate_model_embedding_multimodal_binding(
            binding,
            expected_vector_space=expected_vector_space,
        )
        return cls(
            {key: value for key, value in binding.payload.items() if key != "schema_id"}
            | {"binding_digest": binding.digest}
        )

    @property
    def schema_id(self) -> str:
        return MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def caller_plugin_id(self) -> str:
        return self.payload["caller"]["plugin_id"]

    @property
    def operation_id(self) -> str:
        return self.payload["operation"]["operation_id"]

    @property
    def digest(self) -> str:
        return model_embedding_multimodal_authority_scope_digest(self)


def validate_model_embedding_multimodal_binding_payload(
    payload: Any,
) -> Mapping[str, Any]:
    binding = _json_object(payload, "multimodal embedding binding")
    _exact_fields(binding, _BINDING_FIELDS, "multimodal embedding binding")
    _literal(
        "multimodal embedding binding schema_id",
        binding["schema_id"],
        MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_ID,
    )
    _schema_version(
        binding["schema_version"],
        MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_VERSION,
        "multimodal embedding binding",
    )
    _validate_authority_fields(binding)
    return freeze_json_like(binding)


def validate_model_embedding_multimodal_authority_scope_payload(
    payload: Any,
) -> Mapping[str, Any]:
    scope = _json_object(payload, "multimodal embedding authority scope")
    _exact_fields(scope, _AUTHORITY_SCOPE_FIELDS, "multimodal embedding authority scope")
    _schema_version(
        scope["schema_version"],
        MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_VERSION,
        "multimodal embedding authority scope",
    )
    _validate_authority_fields(scope)
    _digest("binding_digest", scope["binding_digest"])
    return freeze_json_like(scope)


def model_embedding_multimodal_binding_digest(
    binding: ModelMultimodalEmbeddingBinding,
) -> str:
    if type(binding) is not ModelMultimodalEmbeddingBinding:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "binding must be a ModelMultimodalEmbeddingBinding."
        )
    return scoped_authority_scope_digest(binding.payload)


def model_embedding_multimodal_authority_scope_digest(
    scope: ModelMultimodalEmbeddingAuthorityScope,
) -> str:
    if type(scope) is not ModelMultimodalEmbeddingAuthorityScope:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "scope must be a ModelMultimodalEmbeddingAuthorityScope."
        )
    return scoped_authority_scope_digest(scope.payload)


def revalidate_model_embedding_multimodal_binding(
    binding: Any,
    *,
    expected_vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> ModelMultimodalEmbeddingBinding:
    binding = _revalidate_model_embedding_multimodal_binding_value(binding)
    vector_space = _require_vector_space(expected_vector_space)
    provider = binding.payload["provider"]
    expected_identity = (
        provider["provider_id"],
        provider["provider_plugin_id"],
        provider["provider_artifact_digest"],
        binding.payload["model"]["model_id"],
        binding.payload["vector_space"]["digest"],
    )
    actual_identity = (
        vector_space.payload["provider_id"],
        vector_space.payload["provider_plugin_id"],
        vector_space.payload["provider_artifact_digest"],
        vector_space.payload["model_id"],
        vector_space.digest,
    )
    if actual_identity != expected_identity:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding binding does not match the expected vector space."
        )
    _validate_permitted_input_for_vector_space(
        binding.payload["permitted_input"],
        vector_space=vector_space,
    )
    return binding


def _revalidate_model_embedding_multimodal_binding_value(
    binding: Any,
) -> ModelMultimodalEmbeddingBinding:
    if type(binding) is not ModelMultimodalEmbeddingBinding:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "binding must be a ModelMultimodalEmbeddingBinding."
        )
    snapshot = ModelMultimodalEmbeddingBinding.from_payload(binding.payload)
    if snapshot != binding:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding binding is invalid."
        )
    return binding


def revalidate_model_embedding_multimodal_authority_scope(
    scope: Any,
    *,
    binding: ModelMultimodalEmbeddingBinding,
    expected_vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> ModelMultimodalEmbeddingAuthorityScope:
    if type(scope) is not ModelMultimodalEmbeddingAuthorityScope:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "scope must be a ModelMultimodalEmbeddingAuthorityScope."
        )
    expected = ModelMultimodalEmbeddingAuthorityScope.from_binding(
        binding,
        expected_vector_space=expected_vector_space,
    )
    if scope.payload != expected.payload:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding authority scope does not match its binding."
        )
    return scope


def validate_model_embedding_multimodal_scoped_grant(
    scope: ModelMultimodalEmbeddingAuthorityScope,
    grant: ScopedPermissionGrant,
) -> ScopedPermissionGrant:
    if type(scope) is not ModelMultimodalEmbeddingAuthorityScope:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "scope must be a ModelMultimodalEmbeddingAuthorityScope."
        )
    if type(grant) is not ScopedPermissionGrant:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "grant must be a ScopedPermissionGrant."
        )
    expected = (
        scope.caller_plugin_id,
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
        scope.schema_id,
        scope.digest,
    )
    actual = (
        grant.caller_plugin_id,
        grant.capability_name,
        grant.risk_class,
        grant.authority_scope_schema_id,
        grant.authority_scope_digest,
    )
    if actual != expected:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "scoped grant does not authorize the exact multimodal embedding scope."
        )
    return grant


def validate_model_embedding_multimodal_prerequisite_grants(
    scope: ModelMultimodalEmbeddingAuthorityScope,
    grants: Sequence[ScopedPermissionGrant],
) -> tuple[ScopedPermissionGrant, ...]:
    if type(scope) is not ModelMultimodalEmbeddingAuthorityScope:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "scope must be a ModelMultimodalEmbeddingAuthorityScope."
        )
    exact_grants = _require_grant_sequence(grants)
    actual = _grant_payloads(exact_grants)
    if actual != to_json_compatible(scope.payload["prerequisite_authorities"]):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "prerequisite grants do not match the multimodal embedding scope."
        )
    return exact_grants


def validate_model_embedding_multimodal_request_for_binding(
    request: ModelMultimodalEmbeddingRequest,
    *,
    binding: ModelMultimodalEmbeddingBinding,
    expected_vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> ModelMultimodalEmbeddingRequest:
    if type(request) is not ModelMultimodalEmbeddingRequest:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "request must be a ModelMultimodalEmbeddingRequest."
        )
    binding = revalidate_model_embedding_multimodal_binding(
        binding,
        expected_vector_space=expected_vector_space,
    )
    permitted = binding.payload["permitted_input"]
    if request.requested_model_id != binding.payload["model"]["model_id"]:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding request model does not match its binding."
        )
    if request.purpose != permitted["purpose"]:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding request purpose does not match its binding."
        )
    allowed_modalities = frozenset(permitted["modalities"])
    if any(modality not in allowed_modalities for modality in request.input_modalities):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding request modality is not authorized by its binding."
        )
    return request


def validate_model_embedding_multimodal_authorization(
    scope: ModelMultimodalEmbeddingAuthorityScope,
    *,
    binding: ModelMultimodalEmbeddingBinding,
    expected_vector_space: ModelMultimodalEmbeddingVectorSpace,
    grant: ScopedPermissionGrant,
    prerequisite_grants: Sequence[ScopedPermissionGrant],
) -> ModelMultimodalEmbeddingAuthorityScope:
    """Validate all immutable authority evidence before an application invokes a provider."""

    revalidate_model_embedding_multimodal_binding(
        binding,
        expected_vector_space=expected_vector_space,
    )
    revalidate_model_embedding_multimodal_authority_scope(
        scope,
        binding=binding,
        expected_vector_space=expected_vector_space,
    )
    validate_model_embedding_multimodal_scoped_grant(scope, grant)
    validate_model_embedding_multimodal_prerequisite_grants(scope, prerequisite_grants)
    return scope


def _validate_authority_fields(value: Mapping[str, Any]) -> None:
    caller = _validate_caller(value["caller"])
    _validate_recipient(value["recipient"])
    provider = _validate_provider(value["provider"])
    _validate_contract(value["contract"])
    _validate_model(value["model"])
    _validate_vector_space(value["vector_space"])
    _validate_permitted_input(value["permitted_input"])
    egress = _validate_data_egress(value["data_egress"], provider=provider)
    _validate_connection(value["connection"], data_egress_class=egress["class"])
    _validate_operation(value["operation"])
    _validate_prerequisite_authorities(
        value["prerequisite_authorities"],
        caller_plugin_id=caller["plugin_id"],
    )


def _validate_caller(value: Any) -> Mapping[str, Any]:
    caller = _json_object(value, "multimodal embedding caller")
    _exact_fields(caller, _CALLER_FIELDS, "multimodal embedding caller")
    _identifier("caller.plugin_id", caller["plugin_id"])
    _digest("caller.activated_manifest_digest", caller["activated_manifest_digest"])
    return caller


def _validate_recipient(value: Any) -> None:
    recipient = _json_object(value, "multimodal embedding recipient")
    _exact_fields(recipient, _RECIPIENT_FIELDS, "multimodal embedding recipient")
    _identifier("recipient.recipient_id", recipient["recipient_id"])
    _digest("recipient.recipient_digest", recipient["recipient_digest"])


def _validate_provider(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "multimodal embedding provider")
    _exact_fields(provider, _PROVIDER_FIELDS, "multimodal embedding provider")
    _identifier("provider.provider_id", provider["provider_id"])
    _identifier("provider.provider_plugin_id", provider["provider_plugin_id"])
    _literal(
        "provider.capability_name",
        provider["capability_name"],
        MODEL_EMBED_CAPABILITY_NAME,
    )
    _literal(
        "provider.risk_class",
        provider["risk_class"],
        MODEL_EMBED_REQUIRED_RISK_CLASS.value,
    )
    _digest("provider.activated_manifest_digest", provider["activated_manifest_digest"])
    _digest("provider.runtime_artifact_revision", provider["runtime_artifact_revision"])
    _digest("provider.provider_artifact_digest", provider["provider_artifact_digest"])
    provider_class = provider["provider_class"]
    if type(provider_class) is not str or provider_class not in MODEL_INFER_PROVIDER_CLASSES:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding provider class is unsupported."
        )
    return provider


def _validate_contract(value: Any) -> None:
    contract = _json_object(value, "multimodal embedding contract")
    _exact_fields(contract, _CONTRACT_FIELDS, "multimodal embedding contract")
    _literal(
        "contract.steward_plugin_id",
        contract["steward_plugin_id"],
        MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    )
    _literal(
        "contract.contract_id",
        contract["contract_id"],
        MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
    )
    _literal(
        "contract.contract_digest",
        contract["contract_digest"],
        MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
    )


def _validate_model(value: Any) -> None:
    model = _json_object(value, "multimodal embedding model")
    _exact_fields(model, _MODEL_FIELDS, "multimodal embedding model")
    _bounded_text("model.model_id", model["model_id"])


def _validate_vector_space(value: Any) -> None:
    vector_space = _json_object(value, "multimodal embedding vector-space reference")
    _exact_fields(
        vector_space,
        _VECTOR_SPACE_FIELDS,
        "multimodal embedding vector-space reference",
    )
    _literal(
        "vector_space.schema_id",
        vector_space["schema_id"],
        MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
    )
    _digest("vector_space.digest", vector_space["digest"])


def _validate_permitted_input(value: Any) -> None:
    permitted = _json_object(value, "multimodal embedding permitted input")
    _exact_fields(permitted, _PERMITTED_INPUT_FIELDS, "multimodal embedding permitted input")
    modalities = _json_array(permitted["modalities"], "permitted input modalities")
    if not modalities or len(modalities) > len(MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "permitted input modalities are outside the closed bound."
        )
    if any(type(modality) is not str for modality in modalities):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "permitted input modalities are invalid."
        )
    canonical = tuple(
        modality for modality in MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES if modality in modalities
    )
    if tuple(modalities) != canonical:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "permitted input modalities are invalid or not canonically ordered."
        )
    purpose = permitted["purpose"]
    if type(purpose) is not str or purpose not in _PURPOSES:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "permitted input purpose is unsupported."
        )


def _validate_permitted_input_for_vector_space(
    value: Mapping[str, Any],
    *,
    vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> None:
    pairings = tuple(vector_space.payload["retrieval_pairings"])
    if value["purpose"] == MODEL_EMBED_QUERY_PURPOSE:
        supported_modalities = {pairing.split(":", 1)[0] for pairing in pairings}
    else:
        supported_modalities = {pairing.split(":", 1)[1] for pairing in pairings}
    if any(modality not in supported_modalities for modality in value["modalities"]):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "permitted input modality is unsupported for the vector-space purpose."
        )


def _validate_data_egress(
    value: Any,
    *,
    provider: Mapping[str, Any],
) -> Mapping[str, Any]:
    egress = _json_object(value, "multimodal embedding data egress")
    _exact_fields(egress, _DATA_EGRESS_FIELDS, "multimodal embedding data egress")
    egress_class = egress["class"]
    if type(egress_class) is not str or egress_class not in MODEL_INFER_DATA_EGRESS_CLASSES:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding data egress class is unsupported."
        )
    if egress_class not in _PROVIDER_EGRESS_CLASSES[provider["provider_class"]]:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding provider and data egress classes do not match."
        )
    _identifier("data_egress.destination_id", egress["destination_id"])
    if egress["destination_id"] != provider["provider_id"]:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding egress destination does not match its provider."
        )
    return egress


def _validate_connection(value: Any, *, data_egress_class: str) -> None:
    connection = _json_object(value, "multimodal embedding connection")
    _exact_fields(connection, _CONNECTION_FIELDS, "multimodal embedding connection")
    fields = (
        connection["connection_type_id"],
        connection["connection_type_digest"],
        connection["connection_binding_digest"],
    )
    if all(field is None for field in fields):
        if data_egress_class in _CONNECTION_REQUIRED_EGRESS_CLASSES:
            raise ModelMultimodalEmbeddingAuthorityValidationError(
                "multimodal embedding egress requires an exact connection binding."
            )
        return
    if any(field is None for field in fields):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding connection coordinates must be all null or all exact."
        )
    _identifier("connection.connection_type_id", fields[0])
    _digest("connection.connection_type_digest", fields[1])
    _digest("connection.connection_binding_digest", fields[2])
    if data_egress_class in _CONNECTION_FORBIDDEN_EGRESS_CLASSES:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "connectionless multimodal embedding authority cannot carry a connection binding."
        )


def _validate_operation(value: Any) -> None:
    operation = _json_object(value, "multimodal embedding operation")
    _exact_fields(operation, _OPERATION_FIELDS, "multimodal embedding operation")
    _uuid("operation.operation_id", operation["operation_id"])
    _uuid("operation.operation_nonce", operation["operation_nonce"])
    if operation["operation_nonce"] == operation["operation_id"]:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding operation nonce must be distinct from operation_id."
        )
    _identifier(
        "operation.operation_context_schema_id",
        operation["operation_context_schema_id"],
    )
    _digest(
        "operation.operation_context_digest",
        operation["operation_context_digest"],
    )
    deadline = operation["deadline_unix_ms"]
    if (
        type(deadline) is not int
        or not 1 <= deadline <= MODEL_EMBED_MULTIMODAL_MAX_DEADLINE_UNIX_MS
    ):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding operation deadline is outside the closed bound."
        )


def _validate_prerequisite_authorities(
    value: Any,
    *,
    caller_plugin_id: str,
) -> None:
    authorities = _json_array(value, "multimodal embedding prerequisite authorities")
    if len(authorities) > MODEL_EMBED_MULTIMODAL_MAX_PREREQUISITE_AUTHORITIES:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding prerequisite authorities exceed the closed bound."
        )
    validated = tuple(
        _validate_prerequisite_authority(authority, caller_plugin_id=caller_plugin_id)
        for authority in authorities
    )
    keys = tuple(_grant_payload_key(authority) for authority in validated)
    if keys != tuple(sorted(keys)) or len(set(keys)) != len(keys):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "multimodal embedding prerequisite authorities must be unique and ordered."
        )


def _validate_prerequisite_authority(
    value: Any,
    *,
    caller_plugin_id: str,
) -> Mapping[str, Any]:
    authority = _json_object(value, "multimodal embedding prerequisite authority")
    _exact_fields(
        authority,
        _PREREQUISITE_AUTHORITY_FIELDS,
        "multimodal embedding prerequisite authority",
    )
    _identifier("prerequisite caller_plugin_id", authority["caller_plugin_id"])
    _identifier("prerequisite capability_name", authority["capability_name"])
    risk_class = authority["risk_class"]
    if type(risk_class) is not str:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "prerequisite risk_class is unsupported."
        )
    try:
        RiskClass(risk_class)
    except ValueError as exc:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "prerequisite risk_class is unsupported."
        ) from exc
    _identifier(
        "prerequisite authority_scope_schema_id",
        authority["authority_scope_schema_id"],
    )
    _digest(
        "prerequisite authority_scope_digest",
        authority["authority_scope_digest"],
    )
    if authority["caller_plugin_id"] != caller_plugin_id:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "prerequisite authority belongs to another caller."
        )
    if authority["authority_scope_schema_id"] in {
        MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
        MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID,
    }:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "model embedding scopes cannot substitute as prerequisite authority."
        )
    return authority


def _grant_payloads(grants: Sequence[ScopedPermissionGrant]) -> list[dict[str, Any]]:
    exact_grants = _require_grant_sequence(grants)
    payloads = [
        {
            "caller_plugin_id": grant.caller_plugin_id,
            "capability_name": grant.capability_name,
            "risk_class": grant.risk_class.value,
            "authority_scope_schema_id": grant.authority_scope_schema_id,
            "authority_scope_digest": grant.authority_scope_digest,
        }
        for grant in exact_grants
    ]
    return sorted(payloads, key=_grant_payload_key)


def _require_grant_sequence(
    grants: Sequence[ScopedPermissionGrant],
) -> tuple[ScopedPermissionGrant, ...]:
    if isinstance(grants, str | bytes | bytearray) or not isinstance(grants, Sequence):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "prerequisite grants must be a bounded sequence."
        )
    exact = tuple(grants)
    if len(exact) > MODEL_EMBED_MULTIMODAL_MAX_PREREQUISITE_AUTHORITIES:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "prerequisite grants exceed the closed bound."
        )
    if any(type(grant) is not ScopedPermissionGrant for grant in exact):
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "prerequisite grants must contain exact ScopedPermissionGrant values."
        )
    return exact


def _grant_payload_key(value: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        value["caller_plugin_id"],
        value["capability_name"],
        value["risk_class"],
        value["authority_scope_schema_id"],
        value["authority_scope_digest"],
    )


def _require_vector_space(value: Any) -> ModelMultimodalEmbeddingVectorSpace:
    if type(value) is not ModelMultimodalEmbeddingVectorSpace:
        raise ModelMultimodalEmbeddingAuthorityValidationError(
            "vector_space must be a ModelMultimodalEmbeddingVectorSpace."
        )
    return ModelMultimodalEmbeddingVectorSpace.from_payload(value.payload)


__all__ = (
    "MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_VERSION",
    "MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_VERSION",
    "MODEL_EMBED_MULTIMODAL_MAX_DEADLINE_UNIX_MS",
    "MODEL_EMBED_MULTIMODAL_MAX_PREREQUISITE_AUTHORITIES",
    "ModelMultimodalEmbeddingAuthorityScope",
    "ModelMultimodalEmbeddingAuthorityValidationError",
    "ModelMultimodalEmbeddingBinding",
    "model_embedding_multimodal_authority_scope_digest",
    "model_embedding_multimodal_binding_digest",
    "revalidate_model_embedding_multimodal_authority_scope",
    "revalidate_model_embedding_multimodal_binding",
    "validate_model_embedding_multimodal_authority_scope_payload",
    "validate_model_embedding_multimodal_authorization",
    "validate_model_embedding_multimodal_binding_payload",
    "validate_model_embedding_multimodal_prerequisite_grants",
    "validate_model_embedding_multimodal_request_for_binding",
    "validate_model_embedding_multimodal_scoped_grant",
)
