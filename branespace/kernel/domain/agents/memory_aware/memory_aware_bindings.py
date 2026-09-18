from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    _AGENT_PROVIDER_BINDING_FIELDS,
    _MAX_IDENTIFIER_UTF8_BYTES,
    _MAX_MODEL_ID_UTF8_BYTES,
    _MEMORY_PROVIDER_BINDING_FIELDS,
    _MODEL_PROVIDER_BINDING_FIELDS,
    AGENT_RUN_MEMORY_AWARE_BINDING_FIELDS,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_VERSION,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
    AgentRunMemoryAwareContractValidationError,
    _canonical_digest,
    _json_object,
    _require_bounded_text,
    _require_digest,
    _require_exact_fields,
    _require_fixed_integer,
    _require_fixed_text,
    _require_identifier,
    _require_json_array,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AGENT_PROVIDER_ROLE,
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_MODEL_PROVIDER_ROLE,
    AGENT_RUN_RISK_CLASS,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryOperationAuthorityValidationError,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunMemoryAwareBinding:
    """Content-free exact role binding for one Memory-aware agent operation."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_memory_aware_binding_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunMemoryAwareBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        agent_activated_manifest_digest: str,
        agent_runtime_artifact_revision: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_activated_manifest_digest: str,
        model_runtime_artifact_revision: str,
        model_provider_class: str,
        model_data_egress_class: str,
        model_connection_type_id: str | None,
        selected_model_id: str,
        model_authority_scope_digest: str,
        memory_recall_bindings: tuple[MemoryRecallBinding, ...],
        memory_observe_bindings: tuple[MemoryObserveBinding, ...],
        runtime_requirement_digest: str,
    ) -> AgentRunMemoryAwareBinding:
        _require_typed_memory_binding_tuple(
            "memory_recall_bindings",
            memory_recall_bindings,
            MemoryRecallBinding,
        )
        _require_typed_memory_binding_tuple(
            "memory_observe_bindings",
            memory_observe_bindings,
            MemoryObserveBinding,
        )
        return cls(
            {
                "schema_id": AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
                "schema_version": AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_VERSION,
                "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                "agent_provider": {
                    "role": AGENT_RUN_AGENT_PROVIDER_ROLE,
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "capability_name": AGENT_RUN_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": agent_activated_manifest_digest,
                    "runtime_artifact_revision": agent_runtime_artifact_revision,
                },
                "model_provider": {
                    "role": AGENT_RUN_MODEL_PROVIDER_ROLE,
                    "provider_id": model_provider_id,
                    "provider_plugin_id": model_provider_plugin_id,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": model_activated_manifest_digest,
                    "runtime_artifact_revision": model_runtime_artifact_revision,
                    "provider_class": model_provider_class,
                    "data_egress_class": model_data_egress_class,
                    "connection_type_id": model_connection_type_id,
                },
                "selected_model_id": selected_model_id,
                "model_authority_scope_digest": model_authority_scope_digest,
                "memory_recall_providers": [
                    _memory_binding_entry(binding) for binding in memory_recall_bindings
                ],
                "memory_observe_providers": [
                    _memory_binding_entry(binding) for binding in memory_observe_bindings
                ],
                "runtime_requirement_digest": runtime_requirement_digest,
            }
        )

    @property
    def digest(self) -> str:
        return agent_run_memory_aware_binding_digest(self)


def validate_agent_run_memory_aware_binding_payload(payload: Any) -> Mapping[str, Any]:
    binding = _json_object(payload, "Memory-aware agent run binding")
    _require_exact_fields(
        binding,
        AGENT_RUN_MEMORY_AWARE_BINDING_FIELDS,
        "Memory-aware agent run binding",
    )
    _require_fixed_text(
        "schema_id",
        binding["schema_id"],
        AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    )
    _require_fixed_integer(
        "schema_version",
        binding["schema_version"],
        AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_VERSION,
    )
    _require_fixed_text(
        "execution_profile",
        binding["execution_profile"],
        AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    )
    agent_provider = _validate_agent_provider_binding(binding["agent_provider"])
    model_provider = _validate_model_provider_binding(binding["model_provider"])
    selected_model_id = _require_bounded_text(
        "selected_model_id",
        binding["selected_model_id"],
        maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES,
    )
    model_authority_scope_digest = _require_digest(
        "model_authority_scope_digest",
        binding["model_authority_scope_digest"],
    )
    _require_digest(
        "runtime_requirement_digest",
        binding["runtime_requirement_digest"],
    )

    if agent_provider["provider_plugin_id"] == model_provider["provider_plugin_id"]:
        raise AgentRunMemoryAwareContractValidationError(
            "agent and model providers must be owned by different plugins."
        )
    if (
        model_provider["provider_class"] == PROVIDER_CLASS_COMPOSITE_MODEL
        or model_provider["data_egress_class"] == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise AgentRunMemoryAwareContractValidationError("bound model provider must be terminal.")

    try:
        derived_model_authority_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_provider["provider_id"],
            provider_plugin_id=model_provider["provider_plugin_id"],
            provider_class=model_provider["provider_class"],
            model_id=selected_model_id,
            data_egress_class=model_provider["data_egress_class"],
            connection_type_id=model_provider["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "binding model authority metadata is invalid."
        ) from exc
    if derived_model_authority_scope.digest != model_authority_scope_digest:
        raise AgentRunMemoryAwareContractValidationError(
            "model_authority_scope_digest does not match binding model metadata."
        )

    memory_recall_providers = _validate_memory_binding_entries(
        binding["memory_recall_providers"],
        recall=True,
        agent_provider=agent_provider,
    )
    memory_observe_providers = _validate_memory_binding_entries(
        binding["memory_observe_providers"],
        recall=False,
        agent_provider=agent_provider,
    )
    _validate_global_provider_and_activation_consistency(
        agent_provider,
        model_provider,
        *memory_recall_providers,
        *memory_observe_providers,
    )
    return freeze_json_like(binding)


def agent_run_memory_aware_binding_digest(
    binding: AgentRunMemoryAwareBinding,
) -> str:
    if type(binding) is not AgentRunMemoryAwareBinding:
        raise AgentRunMemoryAwareContractValidationError(
            "binding must be an AgentRunMemoryAwareBinding."
        )
    return _canonical_digest(binding.payload, "Memory-aware agent run binding")


def _require_typed_memory_binding_tuple(
    field_name: str,
    value: Any,
    expected_type: type[MemoryRecallBinding] | type[MemoryObserveBinding],
) -> None:
    if type(value) is not tuple:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be an exact tuple.")
    maximum_participants = (
        AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
        if expected_type is MemoryRecallBinding
        else AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    )
    if len(value) > maximum_participants:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} exceeds the supported participant count."
        )
    for binding in value:
        if type(binding) is not expected_type:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} contains an invalid binding type."
            )


def _memory_binding_entry(
    binding: MemoryRecallBinding | MemoryObserveBinding,
) -> Mapping[str, Any]:
    if type(binding) is MemoryRecallBinding:
        role = AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE
        authority_scope = MemoryRecallAuthorityScope.from_binding(binding)
    elif type(binding) is MemoryObserveBinding:
        role = AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
        authority_scope = MemoryObserveAuthorityScope.from_binding(binding)
    else:  # pragma: no cover - the typed tuple gate owns public reachability
        raise AgentRunMemoryAwareContractValidationError("Memory provider binding type is invalid.")
    return {
        "role": role,
        "binding": binding.payload,
        "binding_digest": binding.digest,
        "authority_scope_schema_id": authority_scope.schema_id,
        "authority_scope_digest": authority_scope.digest,
    }


def _validate_agent_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "Memory-aware agent run agent_provider")
    _require_exact_fields(
        provider,
        _AGENT_PROVIDER_BINDING_FIELDS,
        "Memory-aware agent run agent_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_AGENT_PROVIDER_ROLE)
    _require_identifier("agent provider_id", provider["provider_id"])
    _require_identifier("agent provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "agent capability_name",
        provider["capability_name"],
        AGENT_RUN_CAPABILITY_NAME,
    )
    _require_fixed_text("agent risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _require_digest(
        "agent activated_manifest_digest",
        provider["activated_manifest_digest"],
    )
    _require_digest(
        "agent runtime_artifact_revision",
        provider["runtime_artifact_revision"],
    )
    return provider


def _validate_model_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "Memory-aware agent run model_provider")
    _require_exact_fields(
        provider,
        _MODEL_PROVIDER_BINDING_FIELDS,
        "Memory-aware agent run model_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_MODEL_PROVIDER_ROLE)
    _require_identifier("model provider_id", provider["provider_id"])
    _require_identifier("model provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "model capability_name",
        provider["capability_name"],
        MODEL_INFER_CAPABILITY_NAME,
    )
    _require_fixed_text("model risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _require_digest(
        "model activated_manifest_digest",
        provider["activated_manifest_digest"],
    )
    _require_digest(
        "model runtime_artifact_revision",
        provider["runtime_artifact_revision"],
    )
    _require_bounded_text(
        "model provider_class",
        provider["provider_class"],
        maximum_utf8_bytes=_MAX_IDENTIFIER_UTF8_BYTES,
    )
    _require_bounded_text(
        "model data_egress_class",
        provider["data_egress_class"],
        maximum_utf8_bytes=_MAX_IDENTIFIER_UTF8_BYTES,
    )
    connection_type_id = provider["connection_type_id"]
    if connection_type_id is not None:
        _require_identifier(
            "model connection_type_id",
            connection_type_id,
        )
    return provider


def _validate_memory_binding_entries(
    value: Any,
    *,
    recall: bool,
    agent_provider: Mapping[str, Any],
) -> tuple[Mapping[str, Any], ...]:
    field_name = "memory_recall_providers" if recall else "memory_observe_providers"
    entries = _require_json_array(field_name, value)
    maximum_participants = (
        AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
        if recall
        else AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    )
    if len(entries) > maximum_participants:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} exceeds the supported participant count."
        )
    expected_role = (
        AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE if recall else AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
    )
    expected_authority_schema_id = (
        MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID
        if recall
        else MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID
    )
    provider_ids: set[str] = set()
    participant_ordinals: set[int] = set()
    providers: list[Mapping[str, Any]] = []

    for position, raw_entry in enumerate(entries):
        entry = _json_object(raw_entry, f"{field_name} entry")
        _require_exact_fields(
            entry,
            _MEMORY_PROVIDER_BINDING_FIELDS,
            f"{field_name} entry",
        )
        _require_fixed_text("Memory provider role", entry["role"], expected_role)
        memory_binding = _parse_memory_binding(entry["binding"], recall=recall)
        participant = memory_binding.payload["participant"]
        ordinal = participant["ordinal"]
        if ordinal != position or ordinal in participant_ordinals:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} participant ordinals must be dense and ordered."
            )
        participant_ordinals.add(ordinal)

        caller = memory_binding.payload["caller"]
        if (
            caller["plugin_id"] != agent_provider["provider_plugin_id"]
            or caller["activated_manifest_digest"] != agent_provider["activated_manifest_digest"]
        ):
            raise AgentRunMemoryAwareContractValidationError(
                "Memory binding caller does not match the outer agent provider."
            )

        provider = memory_binding.payload["provider"]
        provider_id = provider["provider_id"]
        if provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} contains a duplicate provider_id."
            )
        provider_ids.add(provider_id)

        binding_digest = _require_digest(
            "Memory binding_digest",
            entry["binding_digest"],
        )
        if binding_digest != memory_binding.digest:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory binding_digest does not match the nested binding."
            )
        _require_fixed_text(
            "Memory authority_scope_schema_id",
            entry["authority_scope_schema_id"],
            expected_authority_schema_id,
        )
        derived_authority_scope = _memory_authority_scope_from_binding(
            memory_binding,
            recall=recall,
        )
        authority_scope_digest = _require_digest(
            "Memory authority_scope_digest",
            entry["authority_scope_digest"],
        )
        if authority_scope_digest != derived_authority_scope.digest:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory authority_scope_digest does not match the nested binding."
            )
        providers.append(provider)
    return tuple(providers)


def _validate_global_provider_and_activation_consistency(
    *providers: Mapping[str, Any],
) -> None:
    _validate_global_provider_identity_consistency(*providers)
    activation_by_plugin: dict[str, tuple[str, str]] = {}
    for provider in providers:
        provider_plugin_id = provider["provider_plugin_id"]
        activation = (
            provider["activated_manifest_digest"],
            provider["runtime_artifact_revision"],
        )
        existing = activation_by_plugin.setdefault(provider_plugin_id, activation)
        if existing != activation:
            raise AgentRunMemoryAwareContractValidationError(
                "one plugin must not be bound to multiple active runtime artifacts."
            )


def _validate_global_provider_identity_consistency(
    *providers: Mapping[str, Any],
) -> None:
    provider_ids: set[str] = set()
    for provider in providers:
        provider_id = provider["provider_id"]
        provider_plugin_id = provider["provider_plugin_id"]
        if provider_id == provider_plugin_id:
            raise AgentRunMemoryAwareContractValidationError(
                "provider_id must be distinct from provider_plugin_id."
            )
        if provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware contract contains a duplicate provider_id."
            )
        provider_ids.add(provider_id)


def _parse_memory_binding(
    payload: Any,
    *,
    recall: bool,
) -> MemoryRecallBinding | MemoryObserveBinding:
    try:
        if recall:
            return MemoryRecallBinding.from_payload(payload)
        return MemoryObserveBinding.from_payload(payload)
    except MemoryOperationAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "nested Memory binding is invalid."
        ) from exc


def _memory_authority_scope_from_binding(
    binding: MemoryRecallBinding | MemoryObserveBinding,
    *,
    recall: bool,
) -> MemoryRecallAuthorityScope | MemoryObserveAuthorityScope:
    try:
        if recall:
            if type(binding) is not MemoryRecallBinding:
                raise MemoryOperationAuthorityValidationError(
                    "binding must be a MemoryRecallBinding."
                )
            return MemoryRecallAuthorityScope.from_binding(binding)
        if type(binding) is not MemoryObserveBinding:
            raise MemoryOperationAuthorityValidationError("binding must be a MemoryObserveBinding.")
        return MemoryObserveAuthorityScope.from_binding(binding)
    except MemoryOperationAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "nested Memory authority scope is invalid."
        ) from exc
