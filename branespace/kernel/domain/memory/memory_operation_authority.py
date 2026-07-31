from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_OBSERVE_REQUIRED_RISK_CLASS,
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MEMORY_OBSERVE_BINDING_SCHEMA_ID = "memory.observe.binding.v1"
MEMORY_RECALL_BINDING_SCHEMA_ID = "memory.recall.binding.v1"
MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID = "memory.observe.authority_scope.v1"
MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID = "memory.recall.authority_scope.v1"

MEMORY_OPERATION_BINDING_SCHEMA_VERSION = 1
MEMORY_OPERATION_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
MEMORY_OPERATION_MAX_PARTICIPANTS = 64

_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "caller",
        "provider",
        "contract",
        "participant",
        "memory_scope_digest",
        "recipient_digest",
        "downstream_flow_digest",
        "policy_digest",
        "limits_digest",
        "dependency_digest",
        "provider_database_facet_id",
    )
)
_CALLER_FIELDS = frozenset(("plugin_id", "activated_manifest_digest"))
_PROVIDER_FIELDS = frozenset(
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
_PARTICIPANT_FIELDS = frozenset(("ordinal", "required"))
_AUTHORITY_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "provider",
        "contract",
        "memory_scope_digest",
        "recipient_digest",
        "downstream_flow_digest",
        "policy_digest",
        "binding_digest",
    )
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_IDENTIFIER_UTF8_BYTES = 255

_OBSERVE_IDENTITY = (
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_REQUIRED_RISK_CLASS.value,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
)
_RECALL_IDENTITY = (
    MEMORY_RECALL_BINDING_SCHEMA_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_REQUIRED_RISK_CLASS.value,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_DIGEST,
)


class MemoryOperationAuthorityValidationError(ValueError):
    """Raised when a closed Memory binding or authority scope is invalid."""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryObserveBinding:
    """Content-free exact binding identity for one selected observe participant."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_observe_binding_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryObserveBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        caller_plugin_id: str,
        caller_activated_manifest_digest: str,
        provider_id: str,
        provider_plugin_id: str,
        provider_activated_manifest_digest: str,
        provider_runtime_artifact_revision: str,
        participant_ordinal: int,
        participant_required: bool,
        memory_scope_digest: str,
        recipient_digest: str,
        downstream_flow_digest: str,
        policy_digest: str,
        limits_digest: str,
        dependency_digest: str,
    ) -> MemoryObserveBinding:
        return cls(
            _binding_payload_from_parts(
                identity=_OBSERVE_IDENTITY,
                caller_plugin_id=caller_plugin_id,
                caller_activated_manifest_digest=caller_activated_manifest_digest,
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                provider_activated_manifest_digest=provider_activated_manifest_digest,
                provider_runtime_artifact_revision=provider_runtime_artifact_revision,
                participant_ordinal=participant_ordinal,
                participant_required=participant_required,
                memory_scope_digest=memory_scope_digest,
                recipient_digest=recipient_digest,
                downstream_flow_digest=downstream_flow_digest,
                policy_digest=policy_digest,
                limits_digest=limits_digest,
                dependency_digest=dependency_digest,
            )
        )

    @property
    def schema_id(self) -> str:
        return MEMORY_OBSERVE_BINDING_SCHEMA_ID

    @property
    def capability_name(self) -> str:
        return MEMORY_OBSERVE_CAPABILITY_NAME

    @property
    def caller_plugin_id(self) -> str:
        return self.payload["caller"]["plugin_id"]

    @property
    def provider_id(self) -> str:
        return self.payload["provider"]["provider_id"]

    @property
    def provider_plugin_id(self) -> str:
        return self.payload["provider"]["provider_plugin_id"]

    @property
    def digest(self) -> str:
        return memory_observe_binding_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRecallBinding:
    """Content-free exact binding identity for one selected recall participant."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_recall_binding_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRecallBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        caller_plugin_id: str,
        caller_activated_manifest_digest: str,
        provider_id: str,
        provider_plugin_id: str,
        provider_activated_manifest_digest: str,
        provider_runtime_artifact_revision: str,
        participant_ordinal: int,
        participant_required: bool,
        memory_scope_digest: str,
        recipient_digest: str,
        downstream_flow_digest: str,
        policy_digest: str,
        limits_digest: str,
        dependency_digest: str,
    ) -> MemoryRecallBinding:
        return cls(
            _binding_payload_from_parts(
                identity=_RECALL_IDENTITY,
                caller_plugin_id=caller_plugin_id,
                caller_activated_manifest_digest=caller_activated_manifest_digest,
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                provider_activated_manifest_digest=provider_activated_manifest_digest,
                provider_runtime_artifact_revision=provider_runtime_artifact_revision,
                participant_ordinal=participant_ordinal,
                participant_required=participant_required,
                memory_scope_digest=memory_scope_digest,
                recipient_digest=recipient_digest,
                downstream_flow_digest=downstream_flow_digest,
                policy_digest=policy_digest,
                limits_digest=limits_digest,
                dependency_digest=dependency_digest,
            )
        )

    @property
    def schema_id(self) -> str:
        return MEMORY_RECALL_BINDING_SCHEMA_ID

    @property
    def capability_name(self) -> str:
        return MEMORY_RECALL_CAPABILITY_NAME

    @property
    def caller_plugin_id(self) -> str:
        return self.payload["caller"]["plugin_id"]

    @property
    def provider_id(self) -> str:
        return self.payload["provider"]["provider_id"]

    @property
    def provider_plugin_id(self) -> str:
        return self.payload["provider"]["provider_plugin_id"]

    @property
    def digest(self) -> str:
        return memory_recall_binding_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryObserveAuthorityScope:
    """Stable observe grant scope reconstructed from one exact observe binding."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_observe_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryObserveAuthorityScope:
        return cls(payload)

    @classmethod
    def from_binding(cls, binding: MemoryObserveBinding) -> MemoryObserveAuthorityScope:
        if type(binding) is not MemoryObserveBinding:
            raise MemoryOperationAuthorityValidationError("binding must be a MemoryObserveBinding.")
        return cls(_authority_scope_payload_from_binding(binding))

    @property
    def schema_id(self) -> str:
        return MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return memory_observe_authority_scope_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRecallAuthorityScope:
    """Stable recall grant scope reconstructed from one exact recall binding."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_recall_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRecallAuthorityScope:
        return cls(payload)

    @classmethod
    def from_binding(cls, binding: MemoryRecallBinding) -> MemoryRecallAuthorityScope:
        if type(binding) is not MemoryRecallBinding:
            raise MemoryOperationAuthorityValidationError("binding must be a MemoryRecallBinding.")
        return cls(_authority_scope_payload_from_binding(binding))

    @property
    def schema_id(self) -> str:
        return MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return memory_recall_authority_scope_digest(self)


def validate_memory_observe_binding_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_binding_payload(payload, identity=_OBSERVE_IDENTITY)


def validate_memory_recall_binding_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_binding_payload(payload, identity=_RECALL_IDENTITY)


def validate_memory_observe_authority_scope_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_authority_scope_payload(payload, identity=_OBSERVE_IDENTITY)


def validate_memory_recall_authority_scope_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_authority_scope_payload(payload, identity=_RECALL_IDENTITY)


def memory_observe_binding_digest(binding: MemoryObserveBinding) -> str:
    if type(binding) is not MemoryObserveBinding:
        raise MemoryOperationAuthorityValidationError("binding must be a MemoryObserveBinding.")
    return _canonical_digest(binding.payload)


def memory_recall_binding_digest(binding: MemoryRecallBinding) -> str:
    if type(binding) is not MemoryRecallBinding:
        raise MemoryOperationAuthorityValidationError("binding must be a MemoryRecallBinding.")
    return _canonical_digest(binding.payload)


def memory_observe_authority_scope_digest(scope: MemoryObserveAuthorityScope) -> str:
    if type(scope) is not MemoryObserveAuthorityScope:
        raise MemoryOperationAuthorityValidationError(
            "scope must be a MemoryObserveAuthorityScope."
        )
    return _canonical_digest(scope.payload)


def memory_recall_authority_scope_digest(scope: MemoryRecallAuthorityScope) -> str:
    if type(scope) is not MemoryRecallAuthorityScope:
        raise MemoryOperationAuthorityValidationError("scope must be a MemoryRecallAuthorityScope.")
    return _canonical_digest(scope.payload)


def _binding_payload_from_parts(
    *,
    identity: tuple[str, str, str, str, str, str],
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    provider_id: str,
    provider_plugin_id: str,
    provider_activated_manifest_digest: str,
    provider_runtime_artifact_revision: str,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope_digest: str,
    recipient_digest: str,
    downstream_flow_digest: str,
    policy_digest: str,
    limits_digest: str,
    dependency_digest: str,
) -> Mapping[str, Any]:
    (
        binding_schema_id,
        capability_name,
        risk_class,
        contract_steward_plugin_id,
        contract_id,
        contract_digest,
    ) = identity
    return {
        "schema_id": binding_schema_id,
        "schema_version": MEMORY_OPERATION_BINDING_SCHEMA_VERSION,
        "caller": {
            "plugin_id": caller_plugin_id,
            "activated_manifest_digest": caller_activated_manifest_digest,
        },
        "provider": {
            "provider_id": provider_id,
            "provider_plugin_id": provider_plugin_id,
            "capability_name": capability_name,
            "risk_class": risk_class,
            "activated_manifest_digest": provider_activated_manifest_digest,
            "runtime_artifact_revision": provider_runtime_artifact_revision,
        },
        "contract": {
            "steward_plugin_id": contract_steward_plugin_id,
            "contract_id": contract_id,
            "contract_digest": contract_digest,
        },
        "participant": {
            "ordinal": participant_ordinal,
            "required": participant_required,
        },
        "memory_scope_digest": memory_scope_digest,
        "recipient_digest": recipient_digest,
        "downstream_flow_digest": downstream_flow_digest,
        "policy_digest": policy_digest,
        "limits_digest": limits_digest,
        "dependency_digest": dependency_digest,
        "provider_database_facet_id": MEMORY_PROVIDER_DATABASE_FACET_ID,
    }


def _authority_scope_payload_from_binding(
    binding: MemoryObserveBinding | MemoryRecallBinding,
) -> Mapping[str, Any]:
    return {
        "schema_version": MEMORY_OPERATION_AUTHORITY_SCOPE_SCHEMA_VERSION,
        "provider": binding.payload["provider"],
        "contract": binding.payload["contract"],
        "memory_scope_digest": binding.payload["memory_scope_digest"],
        "recipient_digest": binding.payload["recipient_digest"],
        "downstream_flow_digest": binding.payload["downstream_flow_digest"],
        "policy_digest": binding.payload["policy_digest"],
        "binding_digest": binding.digest,
    }


def _validate_binding_payload(
    payload: Any,
    *,
    identity: tuple[str, str, str, str, str, str],
) -> Mapping[str, Any]:
    (
        binding_schema_id,
        capability_name,
        risk_class,
        contract_steward_plugin_id,
        contract_id,
        contract_digest,
    ) = identity
    binding = _json_object(payload, "Memory operation binding")
    _require_exact_fields(binding, _BINDING_FIELDS, "Memory operation binding")
    _require_fixed_text("schema_id", binding["schema_id"], binding_schema_id)
    _require_schema_version(
        binding["schema_version"],
        MEMORY_OPERATION_BINDING_SCHEMA_VERSION,
        "Memory operation binding",
    )
    _validate_caller(binding["caller"])
    _validate_provider(
        binding["provider"],
        capability_name=capability_name,
        risk_class=risk_class,
    )
    _validate_contract(
        binding["contract"],
        steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )
    _validate_participant(binding["participant"])
    for field_name in (
        "memory_scope_digest",
        "recipient_digest",
        "downstream_flow_digest",
        "policy_digest",
        "limits_digest",
        "dependency_digest",
    ):
        _require_digest(field_name, binding[field_name])
    _require_fixed_text(
        "provider_database_facet_id",
        binding["provider_database_facet_id"],
        MEMORY_PROVIDER_DATABASE_FACET_ID,
    )
    return freeze_json_like(binding)


def _validate_authority_scope_payload(
    payload: Any,
    *,
    identity: tuple[str, str, str, str, str, str],
) -> Mapping[str, Any]:
    (
        _,
        capability_name,
        risk_class,
        contract_steward_plugin_id,
        contract_id,
        contract_digest,
    ) = identity
    scope = _json_object(payload, "Memory operation authority scope")
    _require_exact_fields(
        scope,
        _AUTHORITY_SCOPE_FIELDS,
        "Memory operation authority scope",
    )
    _require_schema_version(
        scope["schema_version"],
        MEMORY_OPERATION_AUTHORITY_SCOPE_SCHEMA_VERSION,
        "Memory operation authority scope",
    )
    _validate_provider(
        scope["provider"],
        capability_name=capability_name,
        risk_class=risk_class,
    )
    _validate_contract(
        scope["contract"],
        steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )
    for field_name in (
        "memory_scope_digest",
        "recipient_digest",
        "downstream_flow_digest",
        "policy_digest",
        "binding_digest",
    ):
        _require_digest(field_name, scope[field_name])
    return freeze_json_like(scope)


def _validate_caller(value: Any) -> None:
    caller = _json_object(value, "Memory operation binding caller")
    _require_exact_fields(caller, _CALLER_FIELDS, "Memory operation binding caller")
    _require_identifier("caller plugin_id", caller["plugin_id"])
    _require_digest(
        "caller activated_manifest_digest",
        caller["activated_manifest_digest"],
    )


def _validate_provider(
    value: Any,
    *,
    capability_name: str,
    risk_class: str,
) -> None:
    provider = _json_object(value, "Memory operation provider")
    _require_exact_fields(provider, _PROVIDER_FIELDS, "Memory operation provider")
    _require_identifier("provider_id", provider["provider_id"])
    _require_identifier("provider_plugin_id", provider["provider_plugin_id"])
    if provider["provider_id"] == provider["provider_plugin_id"]:
        raise MemoryOperationAuthorityValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )
    _require_fixed_text("capability_name", provider["capability_name"], capability_name)
    _require_fixed_text("risk_class", provider["risk_class"], risk_class)
    _require_digest(
        "provider activated_manifest_digest",
        provider["activated_manifest_digest"],
    )
    _require_digest(
        "provider runtime_artifact_revision",
        provider["runtime_artifact_revision"],
    )


def _validate_contract(
    value: Any,
    *,
    steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
) -> None:
    contract = _json_object(value, "Memory operation contract")
    _require_exact_fields(contract, _CONTRACT_FIELDS, "Memory operation contract")
    _require_fixed_text(
        "contract steward_plugin_id",
        contract["steward_plugin_id"],
        steward_plugin_id,
    )
    _require_fixed_text("contract_id", contract["contract_id"], contract_id)
    _require_fixed_text("contract_digest", contract["contract_digest"], contract_digest)


def _validate_participant(value: Any) -> None:
    participant = _json_object(value, "Memory operation participant")
    _require_exact_fields(participant, _PARTICIPANT_FIELDS, "Memory operation participant")
    ordinal = participant["ordinal"]
    if type(ordinal) is not int or ordinal < 0 or ordinal >= MEMORY_OPERATION_MAX_PARTICIPANTS:
        raise MemoryOperationAuthorityValidationError(
            "participant ordinal is outside the supported range."
        )
    if type(participant["required"]) is not bool:
        raise MemoryOperationAuthorityValidationError("participant required must be a boolean.")


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    try:
        return scoped_authority_scope_digest(payload)
    except ScopedPermissionValidationError as exc:
        raise MemoryOperationAuthorityValidationError(
            "Memory operation authority data is not canonical JSON."
        ) from exc


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryOperationAuthorityValidationError(f"{field_name} must be a JSON object.")
    try:
        _require_builtin_json_types(value, active_container_ids=set())
        compatible = to_json_compatible(value)
    except MemoryOperationAuthorityValidationError:
        raise
    except JsonValueValidationError as exc:
        raise MemoryOperationAuthorityValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise MemoryOperationAuthorityValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_builtin_json_types(
    value: Any,
    *,
    active_container_ids: set[int],
) -> None:
    if value is None or type(value) in {bool, int, float, str}:
        return
    if isinstance(value, Mapping):
        container_id = id(value)
        if container_id in active_container_ids:
            raise MemoryOperationAuthorityValidationError(
                "Memory operation authority data must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for key, nested_value in value.items():
                if type(key) is not str:
                    raise MemoryOperationAuthorityValidationError(
                        "Memory operation authority object keys must be built-in strings."
                    )
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        except MemoryOperationAuthorityValidationError:
            raise
        except Exception as exc:
            raise MemoryOperationAuthorityValidationError(
                "Memory operation authority data could not be read."
            ) from exc
        finally:
            active_container_ids.remove(container_id)
        return
    if type(value) is list:
        container_id = id(value)
        if container_id in active_container_ids:
            raise MemoryOperationAuthorityValidationError(
                "Memory operation authority data must not be cyclic."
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
    raise MemoryOperationAuthorityValidationError(
        "Memory operation authority values must use exact built-in JSON types."
    )


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise MemoryOperationAuthorityValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if type(value) is not int or value != expected:
        raise MemoryOperationAuthorityValidationError(
            f"{field_name} schema_version is unsupported."
        )


def _require_fixed_text(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise MemoryOperationAuthorityValidationError(f"{field_name} is unsupported.")


def _require_identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
        or len(value.encode("utf-8")) > _MAX_IDENTIFIER_UTF8_BYTES
    ):
        raise MemoryOperationAuthorityValidationError(f"{field_name} is invalid.")
    return value


def _require_digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise MemoryOperationAuthorityValidationError(
            f"{field_name} must be a canonical sha256 digest."
        )
    return value
