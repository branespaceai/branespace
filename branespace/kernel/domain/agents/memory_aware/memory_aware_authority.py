from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
    _memory_authority_scope_from_binding,
    _parse_memory_binding,
    _validate_global_provider_identity_consistency,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    _AGENT_PROVIDER_AUTHORITY_FIELDS,
    _MAX_MODEL_ID_UTF8_BYTES,
    _MEMORY_PROVIDER_AUTHORITY_FIELDS,
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_FIELDS,
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_VERSION,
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
    AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    AGENT_RUN_AGENT_PROVIDER_CLASS,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MemoryObserveAuthorityScope,
    MemoryOperationAuthorityValidationError,
    MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunMemoryAwareAuthorityScope:
    """Exact outer authority scope derived from a Memory-aware binding."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_memory_aware_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunMemoryAwareAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_authority_scope: ModelInferenceAuthorityScope,
        binding: AgentRunMemoryAwareBinding,
    ) -> AgentRunMemoryAwareAuthorityScope:
        if type(model_authority_scope) is not ModelInferenceAuthorityScope:
            raise AgentRunMemoryAwareContractValidationError(
                "model_authority_scope must be a ModelInferenceAuthorityScope."
            )
        if type(binding) is not AgentRunMemoryAwareBinding:
            raise AgentRunMemoryAwareContractValidationError(
                "binding must be an AgentRunMemoryAwareBinding."
            )
        scope = cls(
            {
                "schema_version": AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_VERSION,
                "agent_provider": {
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "provider_class": AGENT_RUN_AGENT_PROVIDER_CLASS,
                    "direct_egress_class": AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
                },
                "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                "model_authority_scope": model_authority_scope.payload,
                "memory_recall_authority_scopes": [
                    _memory_authority_entry(entry, recall=True)
                    for entry in binding.payload["memory_recall_providers"]
                ],
                "memory_observe_authority_scopes": [
                    _memory_authority_entry(entry, recall=False)
                    for entry in binding.payload["memory_observe_providers"]
                ],
                "binding_digest": binding.digest,
            }
        )
        validate_agent_run_memory_aware_authority_scope_matches_binding(scope, binding)
        return scope

    @property
    def schema_id(self) -> str:
        return AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return agent_run_memory_aware_authority_scope_digest(self)


def validate_agent_run_memory_aware_authority_scope_payload(
    payload: Any,
) -> Mapping[str, Any]:
    scope = _json_object(payload, "Memory-aware agent run authority scope")
    _require_exact_fields(
        scope,
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_FIELDS,
        "Memory-aware agent run authority scope",
    )
    _require_fixed_integer(
        "schema_version",
        scope["schema_version"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_VERSION,
    )
    agent_provider = _validate_agent_provider_authority(scope["agent_provider"])
    _require_fixed_text(
        "execution_profile",
        scope["execution_profile"],
        AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    )
    try:
        model_authority_scope = ModelInferenceAuthorityScope.from_payload(
            scope["model_authority_scope"]
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "model_authority_scope must be a valid model inference authority scope."
        ) from exc
    model_provider = model_authority_scope.payload["provider"]
    _require_identifier(
        "authority model provider_id",
        model_provider["provider_id"],
    )
    _require_identifier(
        "authority model provider_plugin_id",
        model_provider["provider_plugin_id"],
    )
    _require_bounded_text(
        "authority selected model_id",
        model_authority_scope.payload["model"]["model_id"],
        maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES,
    )
    connection_type_id = model_authority_scope.payload["connection"]["connection_type_id"]
    if connection_type_id is not None:
        _require_identifier(
            "authority model connection_type_id",
            connection_type_id,
        )
    data_egress_class = model_authority_scope.payload["data_egress"]["class"]
    if (
        model_provider["provider_class"] == PROVIDER_CLASS_COMPOSITE_MODEL
        or data_egress_class == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "model_authority_scope must select a terminal provider."
        )

    memory_recall_providers = _validate_memory_authority_entries(
        scope["memory_recall_authority_scopes"],
        recall=True,
    )
    memory_observe_providers = _validate_memory_authority_entries(
        scope["memory_observe_authority_scopes"],
        recall=False,
    )
    _validate_global_provider_identity_consistency(
        agent_provider,
        model_provider,
        *memory_recall_providers,
        *memory_observe_providers,
    )
    _require_digest("binding_digest", scope["binding_digest"])
    return freeze_json_like(scope)


def agent_run_memory_aware_authority_scope_digest(
    scope: AgentRunMemoryAwareAuthorityScope,
) -> str:
    if type(scope) is not AgentRunMemoryAwareAuthorityScope:
        raise AgentRunMemoryAwareContractValidationError(
            "scope must be an AgentRunMemoryAwareAuthorityScope."
        )
    return _canonical_digest(
        scope.payload,
        "Memory-aware agent run authority scope",
    )


def validate_agent_run_memory_aware_authority_scope_matches_binding(
    scope: AgentRunMemoryAwareAuthorityScope,
    binding: AgentRunMemoryAwareBinding,
) -> None:
    """Reject any valid-looking scope that is not the exact binding-derived scope."""

    if type(scope) is not AgentRunMemoryAwareAuthorityScope:
        raise AgentRunMemoryAwareContractValidationError(
            "scope must be an AgentRunMemoryAwareAuthorityScope."
        )
    if type(binding) is not AgentRunMemoryAwareBinding:
        raise AgentRunMemoryAwareContractValidationError(
            "binding must be an AgentRunMemoryAwareBinding."
        )

    agent_scope = scope.payload["agent_provider"]
    agent_binding = binding.payload["agent_provider"]
    if (
        agent_scope["provider_id"] != agent_binding["provider_id"]
        or agent_scope["provider_plugin_id"] != agent_binding["provider_plugin_id"]
        or scope.payload["binding_digest"] != binding.digest
    ):
        raise AgentRunMemoryAwareContractValidationError("agent authority does not match binding.")

    model_binding = binding.payload["model_provider"]
    try:
        expected_model_authority_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_binding["provider_id"],
            provider_plugin_id=model_binding["provider_plugin_id"],
            provider_class=model_binding["provider_class"],
            model_id=binding.payload["selected_model_id"],
            data_egress_class=model_binding["data_egress_class"],
            connection_type_id=model_binding["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError as exc:  # pragma: no cover - binding guards it
        raise AgentRunMemoryAwareContractValidationError(
            "binding model authority metadata is invalid."
        ) from exc
    if (
        scope.payload["model_authority_scope"] != expected_model_authority_scope.payload
        or expected_model_authority_scope.digest != binding.payload["model_authority_scope_digest"]
    ):
        raise AgentRunMemoryAwareContractValidationError("model authority does not match binding.")

    for binding_field, authority_field, recall in (
        (
            "memory_recall_providers",
            "memory_recall_authority_scopes",
            True,
        ),
        (
            "memory_observe_providers",
            "memory_observe_authority_scopes",
            False,
        ),
    ):
        expected = tuple(
            _memory_authority_entry(entry, recall=recall)
            for entry in binding.payload[binding_field]
        )
        actual = tuple(scope.payload[authority_field])
        if actual != expected:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory authority does not match binding."
            )


def _validate_agent_provider_authority(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "Memory-aware agent authority agent_provider")
    _require_exact_fields(
        provider,
        _AGENT_PROVIDER_AUTHORITY_FIELDS,
        "Memory-aware agent authority agent_provider",
    )
    _require_identifier("authority agent provider_id", provider["provider_id"])
    _require_identifier(
        "authority agent provider_plugin_id",
        provider["provider_plugin_id"],
    )
    _require_fixed_text(
        "authority agent provider_class",
        provider["provider_class"],
        AGENT_RUN_AGENT_PROVIDER_CLASS,
    )
    _require_fixed_text(
        "authority agent direct_egress_class",
        provider["direct_egress_class"],
        AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    )
    return provider


def _validate_memory_authority_entries(
    value: Any,
    *,
    recall: bool,
) -> tuple[Mapping[str, Any], ...]:
    field_name = "memory_recall_authority_scopes" if recall else "memory_observe_authority_scopes"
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
            _MEMORY_PROVIDER_AUTHORITY_FIELDS,
            f"{field_name} entry",
        )
        _require_fixed_text("Memory authority role", entry["role"], expected_role)
        ordinal = entry["participant_ordinal"]
        if type(ordinal) is not int or ordinal != position or ordinal in participant_ordinals:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} participant ordinals must be dense and ordered."
            )
        participant_ordinals.add(ordinal)
        if type(entry["participant_required"]) is not bool:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory authority participant_required must be a boolean."
            )
        _require_fixed_text(
            "Memory authority_scope_schema_id",
            entry["authority_scope_schema_id"],
            expected_authority_schema_id,
        )
        memory_scope = _parse_memory_authority_scope(
            entry["authority_scope"],
            recall=recall,
        )
        provider_id = memory_scope.payload["provider"]["provider_id"]
        if provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} contains a duplicate provider_id."
            )
        provider_ids.add(provider_id)
        providers.append(memory_scope.payload["provider"])
    return tuple(providers)


def _memory_authority_entry(
    binding_entry: Mapping[str, Any],
    *,
    recall: bool,
) -> Mapping[str, Any]:
    memory_binding = _parse_memory_binding(binding_entry["binding"], recall=recall)
    authority_scope = _memory_authority_scope_from_binding(
        memory_binding,
        recall=recall,
    )
    participant = memory_binding.payload["participant"]
    return {
        "role": (
            AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE
            if recall
            else AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
        ),
        "participant_ordinal": participant["ordinal"],
        "participant_required": participant["required"],
        "authority_scope_schema_id": authority_scope.schema_id,
        "authority_scope": authority_scope.payload,
    }


def _parse_memory_authority_scope(
    payload: Any,
    *,
    recall: bool,
) -> MemoryRecallAuthorityScope | MemoryObserveAuthorityScope:
    try:
        if recall:
            return MemoryRecallAuthorityScope.from_payload(payload)
        return MemoryObserveAuthorityScope.from_payload(payload)
    except MemoryOperationAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "nested Memory authority scope is invalid."
        ) from exc
