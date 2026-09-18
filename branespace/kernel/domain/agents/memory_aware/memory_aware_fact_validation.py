from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    _MAX_DURABLE_ID_UTF8_BYTES,
    _MAX_MODEL_ID_UTF8_BYTES,
    _MEMORY_DURABLE_PROVIDER_SLOT_FIELDS,
    _MEMORY_SELECTION_SLOT_FIELDS,
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_SELECTION_SLOT_STATES,
    AgentRunMemoryAwareContractValidationError,
    _json_object,
    _require_bounded_text,
    _require_digest,
    _require_exact_fields,
    _require_fixed_integer,
    _require_fixed_text,
    _require_identifier,
    _require_json_array,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_MAX_ITEM_COUNT,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


def _require_agent_run_initiator(value: Any) -> AgentRunInitiator:
    if not isinstance(value, AgentRunInitiator):
        raise AgentRunMemoryAwareContractValidationError("initiator must be an AgentRunInitiator.")
    return value


def _validate_agent_run_initiator_payload(value: Any) -> AgentRunInitiator:
    try:
        return AgentRunInitiator.from_payload(value)
    except AgentRunContractValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError("initiator is invalid.") from exc


def _require_memory_aware_binding_and_scope(
    binding: Any,
    authority_scope: Any,
) -> None:
    if type(binding) is not AgentRunMemoryAwareBinding:
        raise AgentRunMemoryAwareContractValidationError(
            "binding must be an AgentRunMemoryAwareBinding."
        )
    if type(authority_scope) is not AgentRunMemoryAwareAuthorityScope:
        raise AgentRunMemoryAwareContractValidationError(
            "authority_scope must be an AgentRunMemoryAwareAuthorityScope."
        )
    validate_agent_run_memory_aware_authority_scope_matches_binding(
        authority_scope,
        binding,
    )


def _closed_memory_aware_durable_payload(
    payload: Any,
    expected_fields: frozenset[str],
    field_name: str,
    *,
    schema_id: str,
    schema_version: int,
) -> dict[str, Any]:
    contract_payload = _json_object(payload, field_name)
    _require_exact_fields(contract_payload, expected_fields, field_name)
    _require_fixed_text("schema_id", contract_payload["schema_id"], schema_id)
    _require_fixed_integer(
        "schema_version",
        contract_payload["schema_version"],
        schema_version,
    )
    _require_durable_false_flags(contract_payload)
    return contract_payload


def _validate_memory_aware_durable_profile(payload: Mapping[str, Any]) -> None:
    _require_fixed_text(
        "execution_profile",
        payload["execution_profile"],
        AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    )
    _require_digest("binding_digest", payload["binding_digest"])


def _validate_memory_aware_authority_identity(payload: Mapping[str, Any]) -> None:
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        payload["agent_authority_scope_schema_id"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "agent_authority_scope_digest",
        payload["agent_authority_scope_digest"],
    )
    _require_fixed_text(
        "model_authority_scope_schema_id",
        payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "model_authority_scope_digest",
        payload["model_authority_scope_digest"],
    )


def _validate_agent_and_model_durable_identity(payload: Mapping[str, Any]) -> None:
    agent_provider_id = _require_identifier(
        "agent_provider_id",
        payload["agent_provider_id"],
    )
    agent_provider_plugin_id = _require_identifier(
        "agent_provider_plugin_id",
        payload["agent_provider_plugin_id"],
    )
    model_provider_id = _require_identifier(
        "model_provider_id",
        payload["model_provider_id"],
    )
    model_provider_plugin_id = _require_identifier(
        "model_provider_plugin_id",
        payload["model_provider_plugin_id"],
    )
    if (
        agent_provider_id in (agent_provider_plugin_id, model_provider_id)
        or model_provider_id == model_provider_plugin_id
        or agent_provider_plugin_id == model_provider_plugin_id
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "durable provider identities must be distinct."
        )
    _require_bounded_text(
        "selected_model_id",
        payload["selected_model_id"],
        maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES,
    )


def _validate_durable_ids(
    payload: Mapping[str, Any],
    field_names: tuple[str, ...],
) -> None:
    for field_name in field_names:
        _require_durable_id(field_name, payload[field_name])


def _require_durable_id(field_name: str, value: Any) -> str:
    return _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=_MAX_DURABLE_ID_UTF8_BYTES,
    )


def _freeze_memory_aware_durable_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "Memory-aware durable payload is invalid."
        ) from exc
    return freeze_json_like(payload)


def _require_durable_false_flags(payload: Mapping[str, Any]) -> None:
    for field_name in ("payload_persisted", "response_data_persisted"):
        if payload[field_name] is not False:
            raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be exactly false.")


def _require_boolean(field_name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a boolean.")
    return value


def _require_count(
    field_name: str,
    value: Any,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be an integer between {minimum} and {maximum}."
        )
    return value


def _memory_durable_provider_slots(
    binding: AgentRunMemoryAwareBinding,
    *,
    recall: bool,
) -> list[Mapping[str, Any]]:
    field_name = "memory_recall_providers" if recall else "memory_observe_providers"
    slots: list[Mapping[str, Any]] = []
    for entry in binding.payload[field_name]:
        nested_binding = entry["binding"]
        provider = nested_binding["provider"]
        participant = nested_binding["participant"]
        slots.append(
            {
                "provider_id": provider["provider_id"],
                "provider_plugin_id": provider["provider_plugin_id"],
                "participant_ordinal": participant["ordinal"],
                "participant_required": participant["required"],
                "binding_digest": entry["binding_digest"],
                "authority_scope_schema_id": entry["authority_scope_schema_id"],
                "authority_scope_digest": entry["authority_scope_digest"],
            }
        )
    return slots


def _validate_memory_durable_provider_slots(
    value: Any,
    *,
    recall: bool,
    provider_ids: set[str],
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
    authority_schema_id = (
        MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID
        if recall
        else MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID
    )
    validated: list[Mapping[str, Any]] = []
    for position, raw_entry in enumerate(entries):
        entry = _json_object(raw_entry, f"{field_name} entry")
        _require_exact_fields(
            entry,
            _MEMORY_DURABLE_PROVIDER_SLOT_FIELDS,
            f"{field_name} entry",
        )
        provider_id = _require_identifier(
            "Memory provider_id",
            entry["provider_id"],
        )
        provider_plugin_id = _require_identifier(
            "Memory provider_plugin_id",
            entry["provider_plugin_id"],
        )
        if provider_id == provider_plugin_id or provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory provider identities must be distinct."
            )
        provider_ids.add(provider_id)
        ordinal = _require_count(
            "Memory participant_ordinal",
            entry["participant_ordinal"],
            minimum=0,
            maximum=maximum_participants - 1,
        )
        if ordinal != position:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} participant ordinals must be dense and ordered."
            )
        _require_boolean(
            "Memory participant_required",
            entry["participant_required"],
        )
        _require_digest("Memory binding_digest", entry["binding_digest"])
        _require_fixed_text(
            "Memory authority_scope_schema_id",
            entry["authority_scope_schema_id"],
            authority_schema_id,
        )
        _require_digest(
            "Memory authority_scope_digest",
            entry["authority_scope_digest"],
        )
        validated.append(entry)
    return tuple(validated)


def _validate_memory_selection_slots(
    value: Any,
    *,
    agent_provider_id: str,
) -> tuple[tuple[Mapping[str, Any], ...], int, int]:
    entries = _require_json_array("memory_recall_slots", value)
    if len(entries) > AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS:
        raise AgentRunMemoryAwareContractValidationError(
            "memory_recall_slots exceeds the supported participant count."
        )
    provider_ids = {agent_provider_id}
    validated: list[Mapping[str, Any]] = []
    recalled_total = 0
    selected_total = 0
    for position, raw_entry in enumerate(entries):
        entry = _json_object(raw_entry, "memory_recall_slots entry")
        _require_exact_fields(
            entry,
            _MEMORY_SELECTION_SLOT_FIELDS,
            "memory_recall_slots entry",
        )
        provider_id = _require_identifier(
            "Memory selection provider_id",
            entry["provider_id"],
        )
        provider_plugin_id = _require_identifier(
            "Memory selection provider_plugin_id",
            entry["provider_plugin_id"],
        )
        if provider_id == provider_plugin_id or provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection provider identities must be distinct."
            )
        provider_ids.add(provider_id)
        ordinal = _require_count(
            "Memory selection participant_ordinal",
            entry["participant_ordinal"],
            minimum=0,
            maximum=AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS - 1,
        )
        if ordinal != position:
            raise AgentRunMemoryAwareContractValidationError(
                "memory_recall_slots participant ordinals must be dense and ordered."
            )
        participant_required = _require_boolean(
            "Memory selection participant_required",
            entry["participant_required"],
        )
        slot_state = entry["slot_state"]
        if (
            type(slot_state) is not str
            or slot_state not in AGENT_RUN_MEMORY_RECALL_SELECTION_SLOT_STATES
        ):
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection slot_state is unsupported."
            )
        recalled_item_count = _require_count(
            "Memory selection recalled_item_count",
            entry["recalled_item_count"],
            minimum=0,
            maximum=MEMORY_RECALL_MAX_ITEM_COUNT,
        )
        selected_item_count = _require_count(
            "Memory selection selected_item_count",
            entry["selected_item_count"],
            minimum=0,
            maximum=MEMORY_RECALL_MAX_ITEM_COUNT,
        )
        if selected_item_count > recalled_item_count:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection selected_item_count exceeds recalled_item_count."
            )
        if slot_state == "contributed":
            if recalled_item_count < 1:
                raise AgentRunMemoryAwareContractValidationError(
                    "a contributed Memory slot must contain recalled items."
                )
        elif recalled_item_count or selected_item_count:
            raise AgentRunMemoryAwareContractValidationError(
                "a non-contributing Memory slot must have zero item counts."
            )
        if slot_state == "optional_failed" and participant_required:
            raise AgentRunMemoryAwareContractValidationError(
                "a required Memory slot must not be optional_failed."
            )
        recalled_total += recalled_item_count
        selected_total += selected_item_count
        validated.append(entry)
    return tuple(validated), recalled_total, selected_total


def _validate_memory_selection_matches_binding(
    payload: Mapping[str, Any],
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
) -> None:
    agent_provider = binding.payload["agent_provider"]
    if (
        payload["agent_provider_id"] != agent_provider["provider_id"]
        or payload["agent_provider_plugin_id"] != agent_provider["provider_plugin_id"]
        or payload["binding_digest"] != binding.digest
        or payload["agent_authority_scope_digest"] != authority_scope.digest
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "Memory selection identity does not match binding and authority."
        )
    if not payload["recall_attempted"]:
        return
    expected_entries = binding.payload["memory_recall_providers"]
    actual_slots = payload["memory_recall_slots"]
    if len(actual_slots) != len(expected_entries):
        raise AgentRunMemoryAwareContractValidationError(
            "Memory selection slots do not match the bound Recall plan."
        )
    for actual, expected_entry in zip(actual_slots, expected_entries, strict=True):
        nested_binding = expected_entry["binding"]
        provider = nested_binding["provider"]
        participant = nested_binding["participant"]
        expected_identity = (
            provider["provider_id"],
            provider["provider_plugin_id"],
            participant["ordinal"],
            participant["required"],
        )
        actual_identity = (
            actual["provider_id"],
            actual["provider_plugin_id"],
            actual["participant_ordinal"],
            actual["participant_required"],
        )
        if actual_identity != expected_identity:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection slots do not match the bound Recall plan."
            )
