from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_OPERATION_MAX_PARTICIPANTS,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryOperationAuthorityValidationError,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
    memory_observe_authority_scope_digest,
    memory_observe_binding_digest,
    memory_recall_authority_scope_digest,
    memory_recall_binding_digest,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_MAX_ITEM_COUNT,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MEMORY_OPERATION_EVENT_SOURCE = "kernel.memory.operation"
MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE = "kernel.memory.operation.intent_recorded"
MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE = "kernel.memory.operation.outcome_recorded"
MEMORY_OPERATION_FACT_SCHEMA_VERSION = 1

# This is a physical fan-out bound, not a semantic score, priority, or ranking.
MEMORY_OPERATION_MAX_PROVIDER_COUNT = MEMORY_OPERATION_MAX_PARTICIPANTS

MEMORY_OBSERVE_SUCCEEDED_REASON = "memory_observe_succeeded"
MEMORY_RECALL_SUCCEEDED_REASON = "memory_recall_succeeded"
MEMORY_OPERATION_AUTHORITY_DENIED_REASON = "memory_operation_authority_denied"
MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON = (
    "memory_operation_authority_revalidation_unavailable"
)
MEMORY_OPERATION_PROVIDER_FAILED_REASON = "memory_operation_provider_failed"
MEMORY_OPERATION_RESPONSE_INVALID_REASON = "memory_operation_response_invalid"
MEMORY_RECALL_REVEAL_DENIED_REASON = "memory_recall_reveal_denied"
MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON = "memory_observe_persistence_denied"
MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON = "memory_operation_provider_outcome_unknown"

MEMORY_OPERATION_OUTCOME_STATES = frozenset(("success", "failed", "omitted", "outcome_unknown"))
MEMORY_OBSERVE_DISPOSITIONS = frozenset(("retained", "declined"))

MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "operation_id",
        "parent_operation_id",
        "capability_name",
        "provider_ordinal",
        "provider_required",
        "selected_provider_id",
        "selected_provider_plugin_id",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "binding_schema_id",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)
MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS = frozenset(
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS
    | {
        "outcome_state",
        "outcome_reason",
        "recall_item_count",
        "observe_disposition",
    }
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_IDENTIFIER_UTF8_BYTES = 255

_OBSERVE_CONTRACT_IDENTITY = (
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
)
_RECALL_CONTRACT_IDENTITY = (
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
)
_CONTRACT_IDENTITY_BY_CAPABILITY = {
    MEMORY_OBSERVE_CAPABILITY_NAME: _OBSERVE_CONTRACT_IDENTITY,
    MEMORY_RECALL_CAPABILITY_NAME: _RECALL_CONTRACT_IDENTITY,
}

_SHARED_FAILED_OUTCOMES = frozenset(
    {
        ("failed", MEMORY_OPERATION_AUTHORITY_DENIED_REASON),
        ("failed", MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON),
        ("failed", MEMORY_OPERATION_PROVIDER_FAILED_REASON),
        ("failed", MEMORY_OPERATION_RESPONSE_INVALID_REASON),
    }
)
_OBSERVE_OUTCOMES = frozenset(
    _SHARED_FAILED_OUTCOMES
    | {
        ("success", MEMORY_OBSERVE_SUCCEEDED_REASON),
        ("omitted", MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON),
        ("outcome_unknown", MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON),
    }
)
_RECALL_OUTCOMES = frozenset(
    _SHARED_FAILED_OUTCOMES
    | {
        ("success", MEMORY_RECALL_SUCCEEDED_REASON),
        ("failed", MEMORY_RECALL_REVEAL_DENIED_REASON),
        ("outcome_unknown", MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON),
    }
)
_OUTCOMES_BY_CAPABILITY = {
    MEMORY_OBSERVE_CAPABILITY_NAME: _OBSERVE_OUTCOMES,
    MEMORY_RECALL_CAPABILITY_NAME: _RECALL_OUTCOMES,
}


class MemoryOperationInvocationValidationError(ValueError):
    """Raised when a Memory operation fact violates its closed metadata schema."""


def memory_operation_intent_payload(
    *,
    operation_id: str,
    parent_operation_id: str,
    binding: MemoryObserveBinding | MemoryRecallBinding,
    authority_scope: MemoryObserveAuthorityScope | MemoryRecallAuthorityScope,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build the content-free pre-disclosure fact for one provider attempt.

    ``operation_id`` is unique to the provider attempt. ``parent_operation_id``
    is shared by all provider lanes in the one owning operation plan.
    """

    identity = _identity_from_typed_authority(binding, authority_scope)
    return _memory_operation_intent_payload_from_identity(
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        **identity,
        payload_persisted=payload_persisted,
        response_data_persisted=response_data_persisted,
    )


def memory_operation_outcome_payload(
    *,
    operation_id: str,
    parent_operation_id: str,
    binding: MemoryObserveBinding | MemoryRecallBinding,
    authority_scope: MemoryObserveAuthorityScope | MemoryRecallAuthorityScope,
    outcome_state: str,
    outcome_reason: str,
    recall_item_count: int | None,
    observe_disposition: str | None,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build one honest terminal, omitted, or unknown provider-lane fact.

    A persistence-denied observation is an effect-free omission and therefore
    has a host-authored lane operation ID but no provider attempt and need not
    have a preceding intent fact. Other ordering is enforced by the later
    application service before any content disclosure.
    """

    identity = _identity_from_typed_authority(binding, authority_scope)
    return _memory_operation_outcome_payload_from_identity(
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        **identity,
        outcome_state=outcome_state,
        outcome_reason=outcome_reason,
        recall_item_count=recall_item_count,
        observe_disposition=observe_disposition,
        payload_persisted=payload_persisted,
        response_data_persisted=response_data_persisted,
    )


def parse_memory_operation_intent_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "Memory operation intent payload")
    _require_exact_fields(
        contract_payload,
        MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
        "Memory operation intent payload",
    )
    _require_schema_version(contract_payload["schema_version"])
    return _memory_operation_intent_payload_from_identity(
        operation_id=contract_payload["operation_id"],
        parent_operation_id=contract_payload["parent_operation_id"],
        capability_name=contract_payload["capability_name"],
        provider_ordinal=contract_payload["provider_ordinal"],
        provider_required=contract_payload["provider_required"],
        selected_provider_id=contract_payload["selected_provider_id"],
        selected_provider_plugin_id=contract_payload["selected_provider_plugin_id"],
        contract_steward_plugin_id=contract_payload["contract_steward_plugin_id"],
        contract_id=contract_payload["contract_id"],
        contract_digest=contract_payload["contract_digest"],
        activated_manifest_digest=contract_payload["activated_manifest_digest"],
        runtime_artifact_revision=contract_payload["runtime_artifact_revision"],
        binding_schema_id=contract_payload["binding_schema_id"],
        binding_digest=contract_payload["binding_digest"],
        authority_scope_schema_id=contract_payload["authority_scope_schema_id"],
        authority_scope_digest=contract_payload["authority_scope_digest"],
        payload_persisted=contract_payload["payload_persisted"],
        response_data_persisted=contract_payload["response_data_persisted"],
    )


def parse_memory_operation_outcome_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "Memory operation outcome payload")
    _require_exact_fields(
        contract_payload,
        MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
        "Memory operation outcome payload",
    )
    _require_schema_version(contract_payload["schema_version"])
    return _memory_operation_outcome_payload_from_identity(
        operation_id=contract_payload["operation_id"],
        parent_operation_id=contract_payload["parent_operation_id"],
        capability_name=contract_payload["capability_name"],
        provider_ordinal=contract_payload["provider_ordinal"],
        provider_required=contract_payload["provider_required"],
        selected_provider_id=contract_payload["selected_provider_id"],
        selected_provider_plugin_id=contract_payload["selected_provider_plugin_id"],
        contract_steward_plugin_id=contract_payload["contract_steward_plugin_id"],
        contract_id=contract_payload["contract_id"],
        contract_digest=contract_payload["contract_digest"],
        activated_manifest_digest=contract_payload["activated_manifest_digest"],
        runtime_artifact_revision=contract_payload["runtime_artifact_revision"],
        binding_schema_id=contract_payload["binding_schema_id"],
        binding_digest=contract_payload["binding_digest"],
        authority_scope_schema_id=contract_payload["authority_scope_schema_id"],
        authority_scope_digest=contract_payload["authority_scope_digest"],
        outcome_state=contract_payload["outcome_state"],
        outcome_reason=contract_payload["outcome_reason"],
        recall_item_count=contract_payload["recall_item_count"],
        observe_disposition=contract_payload["observe_disposition"],
        payload_persisted=contract_payload["payload_persisted"],
        response_data_persisted=contract_payload["response_data_persisted"],
    )


def _identity_from_typed_authority(
    binding: MemoryObserveBinding | MemoryRecallBinding,
    authority_scope: MemoryObserveAuthorityScope | MemoryRecallAuthorityScope,
) -> dict[str, Any]:
    try:
        if (
            type(binding) is MemoryObserveBinding
            and type(authority_scope) is MemoryObserveAuthorityScope
        ):
            validated_binding = MemoryObserveBinding.from_payload(binding.payload)
            validated_authority_scope = MemoryObserveAuthorityScope.from_payload(
                authority_scope.payload
            )
            binding_digest = memory_observe_binding_digest(validated_binding)
            authority_scope_digest = memory_observe_authority_scope_digest(
                validated_authority_scope
            )
            expected_authority_scope = MemoryObserveAuthorityScope.from_binding(validated_binding)
            expected_authority_scope_digest = memory_observe_authority_scope_digest(
                expected_authority_scope
            )
        elif (
            type(binding) is MemoryRecallBinding
            and type(authority_scope) is MemoryRecallAuthorityScope
        ):
            validated_binding = MemoryRecallBinding.from_payload(binding.payload)
            validated_authority_scope = MemoryRecallAuthorityScope.from_payload(
                authority_scope.payload
            )
            binding_digest = memory_recall_binding_digest(validated_binding)
            authority_scope_digest = memory_recall_authority_scope_digest(validated_authority_scope)
            expected_authority_scope = MemoryRecallAuthorityScope.from_binding(validated_binding)
            expected_authority_scope_digest = memory_recall_authority_scope_digest(
                expected_authority_scope
            )
        else:
            raise MemoryOperationInvocationValidationError(
                "Memory operation binding and authority scope types do not match."
            )

        binding_payload = validated_binding.payload
        authority_scope_payload = validated_authority_scope.payload
        if (
            authority_scope_payload != expected_authority_scope.payload
            or authority_scope_digest != expected_authority_scope_digest
            or authority_scope_payload["binding_digest"] != binding_digest
        ):
            raise MemoryOperationInvocationValidationError(
                "Memory operation authority scope does not match its binding."
            )
        provider = binding_payload["provider"]
        contract = binding_payload["contract"]
        participant = binding_payload["participant"]
        return {
            "capability_name": validated_binding.capability_name,
            "provider_ordinal": participant["ordinal"],
            "provider_required": participant["required"],
            "selected_provider_id": provider["provider_id"],
            "selected_provider_plugin_id": provider["provider_plugin_id"],
            "contract_steward_plugin_id": contract["steward_plugin_id"],
            "contract_id": contract["contract_id"],
            "contract_digest": contract["contract_digest"],
            "activated_manifest_digest": provider["activated_manifest_digest"],
            "runtime_artifact_revision": provider["runtime_artifact_revision"],
            "binding_schema_id": validated_binding.schema_id,
            "binding_digest": binding_digest,
            "authority_scope_schema_id": validated_authority_scope.schema_id,
            "authority_scope_digest": authority_scope_digest,
        }
    except MemoryOperationInvocationValidationError:
        raise
    except MemoryOperationAuthorityValidationError as exc:
        raise MemoryOperationInvocationValidationError(
            "Memory operation binding or authority scope is invalid."
        ) from exc
    except Exception as exc:
        raise MemoryOperationInvocationValidationError(
            "Memory operation binding or authority scope is invalid."
        ) from exc


def _memory_operation_intent_payload_from_identity(
    *,
    operation_id: Any,
    parent_operation_id: Any,
    capability_name: Any,
    provider_ordinal: Any,
    provider_required: Any,
    selected_provider_id: Any,
    selected_provider_plugin_id: Any,
    contract_steward_plugin_id: Any,
    contract_id: Any,
    contract_digest: Any,
    activated_manifest_digest: Any,
    runtime_artifact_revision: Any,
    binding_schema_id: Any,
    binding_digest: Any,
    authority_scope_schema_id: Any,
    authority_scope_digest: Any,
    payload_persisted: Any,
    response_data_persisted: Any,
) -> Mapping[str, Any]:
    identity = _validated_identity_payload(
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        capability_name=capability_name,
        provider_ordinal=provider_ordinal,
        provider_required=provider_required,
        selected_provider_id=selected_provider_id,
        selected_provider_plugin_id=selected_provider_plugin_id,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        binding_schema_id=binding_schema_id,
        binding_digest=binding_digest,
        authority_scope_schema_id=authority_scope_schema_id,
        authority_scope_digest=authority_scope_digest,
        payload_persisted=payload_persisted,
        response_data_persisted=response_data_persisted,
    )
    payload = {"schema_version": MEMORY_OPERATION_FACT_SCHEMA_VERSION, **identity}
    _validate_fact_payload(payload)
    return freeze_json_like(payload)


def _memory_operation_outcome_payload_from_identity(
    *,
    operation_id: Any,
    parent_operation_id: Any,
    capability_name: Any,
    provider_ordinal: Any,
    provider_required: Any,
    selected_provider_id: Any,
    selected_provider_plugin_id: Any,
    contract_steward_plugin_id: Any,
    contract_id: Any,
    contract_digest: Any,
    activated_manifest_digest: Any,
    runtime_artifact_revision: Any,
    binding_schema_id: Any,
    binding_digest: Any,
    authority_scope_schema_id: Any,
    authority_scope_digest: Any,
    outcome_state: Any,
    outcome_reason: Any,
    recall_item_count: Any,
    observe_disposition: Any,
    payload_persisted: Any,
    response_data_persisted: Any,
) -> Mapping[str, Any]:
    identity = _validated_identity_payload(
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        capability_name=capability_name,
        provider_ordinal=provider_ordinal,
        provider_required=provider_required,
        selected_provider_id=selected_provider_id,
        selected_provider_plugin_id=selected_provider_plugin_id,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        binding_schema_id=binding_schema_id,
        binding_digest=binding_digest,
        authority_scope_schema_id=authority_scope_schema_id,
        authority_scope_digest=authority_scope_digest,
        payload_persisted=payload_persisted,
        response_data_persisted=response_data_persisted,
    )
    validated_state = _required_outcome_code("outcome_state", outcome_state)
    validated_reason = _required_outcome_code("outcome_reason", outcome_reason)
    if validated_state not in MEMORY_OPERATION_OUTCOME_STATES:
        raise MemoryOperationInvocationValidationError("outcome_state is unsupported.")
    if (
        validated_state,
        validated_reason,
    ) not in _OUTCOMES_BY_CAPABILITY[identity["capability_name"]]:
        raise MemoryOperationInvocationValidationError(
            "outcome state and reason do not form an accepted Memory operation outcome."
        )

    if (
        validated_state == "success"
        and identity["capability_name"] == MEMORY_RECALL_CAPABILITY_NAME
    ):
        validated_recall_item_count = _recall_item_count(recall_item_count)
        if observe_disposition is not None:
            raise MemoryOperationInvocationValidationError(
                "observe_disposition must be None for Memory recall."
            )
        validated_observe_disposition = None
    elif (
        validated_state == "success"
        and identity["capability_name"] == MEMORY_OBSERVE_CAPABILITY_NAME
    ):
        if recall_item_count is not None:
            raise MemoryOperationInvocationValidationError(
                "recall_item_count must be None for Memory observe."
            )
        validated_recall_item_count = None
        validated_observe_disposition = _observe_disposition(observe_disposition)
    else:
        if recall_item_count is not None or observe_disposition is not None:
            raise MemoryOperationInvocationValidationError(
                "non-success outcomes cannot contain response-derived metadata."
            )
        validated_recall_item_count = None
        validated_observe_disposition = None

    payload = {
        "schema_version": MEMORY_OPERATION_FACT_SCHEMA_VERSION,
        **identity,
        "outcome_state": validated_state,
        "outcome_reason": validated_reason,
        "recall_item_count": validated_recall_item_count,
        "observe_disposition": validated_observe_disposition,
    }
    _validate_fact_payload(payload)
    return freeze_json_like(payload)


def _validated_identity_payload(
    *,
    operation_id: Any,
    parent_operation_id: Any,
    capability_name: Any,
    provider_ordinal: Any,
    provider_required: Any,
    selected_provider_id: Any,
    selected_provider_plugin_id: Any,
    contract_steward_plugin_id: Any,
    contract_id: Any,
    contract_digest: Any,
    activated_manifest_digest: Any,
    runtime_artifact_revision: Any,
    binding_schema_id: Any,
    binding_digest: Any,
    authority_scope_schema_id: Any,
    authority_scope_digest: Any,
    payload_persisted: Any,
    response_data_persisted: Any,
) -> dict[str, Any]:
    validated_operation_id = _canonical_uuid("operation_id", operation_id)
    validated_parent_operation_id = _canonical_uuid(
        "parent_operation_id",
        parent_operation_id,
    )
    if validated_operation_id == validated_parent_operation_id:
        raise MemoryOperationInvocationValidationError(
            "operation_id must be distinct from parent_operation_id."
        )

    validated_capability_name = _identifier("capability_name", capability_name)
    if validated_capability_name not in _CONTRACT_IDENTITY_BY_CAPABILITY:
        raise MemoryOperationInvocationValidationError("capability_name is unsupported.")
    validated_provider_id = _identifier("selected_provider_id", selected_provider_id)
    validated_provider_plugin_id = _identifier(
        "selected_provider_plugin_id",
        selected_provider_plugin_id,
    )
    if validated_provider_id == validated_provider_plugin_id:
        raise MemoryOperationInvocationValidationError(
            "selected_provider_id must be distinct from selected_provider_plugin_id."
        )

    contract_identity = (
        _identifier("contract_steward_plugin_id", contract_steward_plugin_id),
        _identifier("contract_id", contract_id),
        _sha256_digest("contract_digest", contract_digest),
        _identifier("binding_schema_id", binding_schema_id),
        _identifier("authority_scope_schema_id", authority_scope_schema_id),
    )
    if contract_identity != _CONTRACT_IDENTITY_BY_CAPABILITY[validated_capability_name]:
        raise MemoryOperationInvocationValidationError(
            "Memory operation contract, binding, or authority-scope identity is unsupported."
        )

    if (
        type(provider_ordinal) is not int
        or not 0 <= provider_ordinal < MEMORY_OPERATION_MAX_PROVIDER_COUNT
    ):
        raise MemoryOperationInvocationValidationError(
            "provider_ordinal is outside the supported physical provider range."
        )
    if type(provider_required) is not bool:
        raise MemoryOperationInvocationValidationError("provider_required must be a boolean.")
    _require_not_persisted("payload_persisted", payload_persisted)
    _require_not_persisted("response_data_persisted", response_data_persisted)

    return {
        "operation_id": validated_operation_id,
        "parent_operation_id": validated_parent_operation_id,
        "capability_name": validated_capability_name,
        "provider_ordinal": provider_ordinal,
        "provider_required": provider_required,
        "selected_provider_id": validated_provider_id,
        "selected_provider_plugin_id": validated_provider_plugin_id,
        "contract_steward_plugin_id": contract_identity[0],
        "contract_id": contract_identity[1],
        "contract_digest": contract_identity[2],
        "activated_manifest_digest": _sha256_digest(
            "activated_manifest_digest",
            activated_manifest_digest,
        ),
        "runtime_artifact_revision": _sha256_digest(
            "runtime_artifact_revision",
            runtime_artifact_revision,
        ),
        "binding_schema_id": contract_identity[3],
        "binding_digest": _sha256_digest("binding_digest", binding_digest),
        "authority_scope_schema_id": contract_identity[4],
        "authority_scope_digest": _sha256_digest(
            "authority_scope_digest",
            authority_scope_digest,
        ),
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryOperationInvocationValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise MemoryOperationInvocationValidationError(
            f"{field_name} must be a canonical JSON object."
        ) from exc
    if not isinstance(compatible, dict):
        raise MemoryOperationInvocationValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if frozenset(value) != expected:
        raise MemoryOperationInvocationValidationError(
            f"{field_name} fields do not match the closed schema."
        )


def _require_schema_version(value: Any) -> None:
    if type(value) is not int or value != MEMORY_OPERATION_FACT_SCHEMA_VERSION:
        raise MemoryOperationInvocationValidationError(
            "Memory operation fact schema_version is unsupported."
        )


def _canonical_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise MemoryOperationInvocationValidationError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise MemoryOperationInvocationValidationError(
            f"{field_name} must be a canonical UUID."
        ) from exc
    if str(parsed) != value:
        raise MemoryOperationInvocationValidationError(f"{field_name} must be a canonical UUID.")
    return value


def _identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or len(value.encode("utf-8")) > _MAX_IDENTIFIER_UTF8_BYTES
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
    ):
        raise MemoryOperationInvocationValidationError(
            f"{field_name} must be a canonical lowercase dotted identifier."
        )
    return value


def _sha256_digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise MemoryOperationInvocationValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _required_outcome_code(field_name: str, value: Any) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise MemoryOperationInvocationValidationError(
            f"{field_name} must be a fixed sanitized code."
        )
    return value


def _recall_item_count(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MEMORY_RECALL_MAX_ITEM_COUNT:
        raise MemoryOperationInvocationValidationError(
            "recall_item_count is outside the supported range."
        )
    return value


def _observe_disposition(value: Any) -> str:
    if type(value) is not str or value not in MEMORY_OBSERVE_DISPOSITIONS:
        raise MemoryOperationInvocationValidationError("observe_disposition is unsupported.")
    return value


def _require_not_persisted(field_name: str, value: Any) -> None:
    if value is not False:
        raise MemoryOperationInvocationValidationError(f"{field_name} must be false.")


def _validate_fact_payload(payload: Mapping[str, Any]) -> None:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise MemoryOperationInvocationValidationError(
            "Memory operation fact payload is invalid."
        ) from exc
