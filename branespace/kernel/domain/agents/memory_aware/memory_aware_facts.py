from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_fact_validation import (
    _closed_memory_aware_durable_payload,
    _freeze_memory_aware_durable_payload,
    _memory_durable_provider_slots,
    _require_agent_run_initiator,
    _require_boolean,
    _require_count,
    _require_durable_false_flags,
    _require_durable_id,
    _require_memory_aware_binding_and_scope,
    _validate_agent_and_model_durable_identity,
    _validate_agent_run_initiator_payload,
    _validate_durable_ids,
    _validate_memory_aware_authority_identity,
    _validate_memory_aware_durable_profile,
    _validate_memory_durable_provider_slots,
    _validate_memory_selection_matches_binding,
    _validate_memory_selection_slots,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_outcomes import (
    validate_agent_run_memory_aware_failure_reason_code,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    _MAX_SELECTION_COUNT,
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_FIELDS,
    AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_VERSION,
    AGENT_RUN_MEMORY_AWARE_JOB_METADATA_FIELDS,
    AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_VERSION,
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_FIELDS,
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_VERSION,
    AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_FIELDS,
    AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_VERSION,
    AGENT_RUN_MEMORY_SELECTION_PAYLOAD_SCHEMA_VERSION,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_FIELDS,
    AgentRunMemoryAwareContractValidationError,
    _json_object,
    _require_digest,
    _require_exact_fields,
    _require_fixed_integer,
    _require_fixed_text,
    _require_identifier,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)


def agent_run_memory_aware_job_metadata_payload(
    *,
    agent_run_invocation_id: str,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build content-free Job metadata from one exact admitted profile binding."""

    _require_agent_run_initiator(initiator)
    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    return parse_agent_run_memory_aware_job_metadata_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_schema_id": (AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID),
            "agent_authority_scope_digest": authority_scope.digest,
            "memory_recall_providers": _memory_durable_provider_slots(
                binding,
                recall=True,
            ),
            "memory_observe_providers": _memory_durable_provider_slots(
                binding,
                recall=False,
            ),
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_job_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_JOB_METADATA_FIELDS,
        "Memory-aware agent run job metadata",
        schema_id=AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
        schema_version=AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_VERSION,
    )
    _require_durable_id(
        "agent_run_invocation_id",
        contract_payload["agent_run_invocation_id"],
    )
    _validate_agent_run_initiator_payload(contract_payload["initiator"])
    agent_provider_id = _require_identifier(
        "agent_provider_id",
        contract_payload["agent_provider_id"],
    )
    agent_provider_plugin_id = _require_identifier(
        "agent_provider_plugin_id",
        contract_payload["agent_provider_plugin_id"],
    )
    if agent_provider_id == agent_provider_plugin_id:
        raise AgentRunMemoryAwareContractValidationError(
            "agent_provider_id must be distinct from agent_provider_plugin_id."
        )
    _validate_memory_aware_durable_profile(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    provider_ids = {agent_provider_id}
    _validate_memory_durable_provider_slots(
        contract_payload["memory_recall_providers"],
        recall=True,
        provider_ids=provider_ids,
    )
    _validate_memory_durable_provider_slots(
        contract_payload["memory_observe_providers"],
        recall=False,
        provider_ids=provider_ids,
    )
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_job_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_job_metadata_payload(payload)


def agent_run_memory_aware_move_metadata_payload(
    *,
    agent_run_invocation_id: str,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build content-free Move metadata for the one terminal model attempt."""

    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    model_provider = binding.payload["model_provider"]
    return parse_agent_run_memory_aware_move_metadata_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "model_provider_id": model_provider["provider_id"],
            "model_provider_plugin_id": model_provider["provider_plugin_id"],
            "selected_model_id": binding.payload["selected_model_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": binding.payload["model_authority_scope_digest"],
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_move_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_FIELDS,
        "Memory-aware agent run move metadata",
        schema_id=AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
        schema_version=AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_VERSION,
    )
    _validate_durable_ids(contract_payload, ("agent_run_invocation_id",))
    _validate_agent_and_model_durable_identity(contract_payload)
    _validate_memory_aware_durable_profile(contract_payload)
    _require_fixed_text(
        "model_authority_scope_schema_id",
        contract_payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_move_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_move_metadata_payload(payload)


def agent_run_memory_selection_recorded_payload(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall_attempted: bool,
    base_block_count: int,
    selected_base_block_count: int,
    memory_recall_slots: tuple[Mapping[str, Any], ...],
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build the metadata-only fact recorded before the terminal model effect."""

    _require_memory_aware_binding_and_scope(binding, authority_scope)
    if type(memory_recall_slots) is not tuple:
        raise AgentRunMemoryAwareContractValidationError(
            "memory_recall_slots must be an exact tuple."
        )
    agent_provider = binding.payload["agent_provider"]
    parsed = parse_agent_run_memory_selection_recorded_payload(
        {
            "schema_version": AGENT_RUN_MEMORY_SELECTION_PAYLOAD_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_schema_id": (AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID),
            "agent_authority_scope_digest": authority_scope.digest,
            "recall_attempted": recall_attempted,
            "base_block_count": base_block_count,
            "selected_base_block_count": selected_base_block_count,
            "memory_recall_slots": list(memory_recall_slots),
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )
    _validate_memory_selection_matches_binding(parsed, binding, authority_scope)
    return parsed


def parse_agent_run_memory_selection_recorded_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "Memory-aware agent memory selection")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_MEMORY_SELECTION_RECORDED_FIELDS,
        "Memory-aware agent memory selection",
    )
    _require_fixed_integer(
        "schema_version",
        contract_payload["schema_version"],
        AGENT_RUN_MEMORY_SELECTION_PAYLOAD_SCHEMA_VERSION,
    )
    _validate_durable_ids(
        contract_payload,
        ("agent_run_invocation_id", "job_id", "run_id", "move_id"),
    )
    agent_provider_id = _require_identifier(
        "agent_provider_id",
        contract_payload["agent_provider_id"],
    )
    agent_provider_plugin_id = _require_identifier(
        "agent_provider_plugin_id",
        contract_payload["agent_provider_plugin_id"],
    )
    if agent_provider_id == agent_provider_plugin_id:
        raise AgentRunMemoryAwareContractValidationError(
            "agent_provider_id must be distinct from agent_provider_plugin_id."
        )
    _validate_memory_aware_durable_profile(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )

    recall_attempted = _require_boolean(
        "recall_attempted",
        contract_payload["recall_attempted"],
    )
    base_block_count = _require_count(
        "base_block_count",
        contract_payload["base_block_count"],
        minimum=1,
        maximum=_MAX_SELECTION_COUNT,
    )
    recall_slots, _summed_recalled_items, summed_selected_items = _validate_memory_selection_slots(
        contract_payload["memory_recall_slots"],
        agent_provider_id=agent_provider_id,
    )
    selected_base_block_count = _require_count(
        "selected_base_block_count",
        contract_payload["selected_base_block_count"],
        minimum=0,
        maximum=_MAX_SELECTION_COUNT,
    )
    if selected_base_block_count > base_block_count:
        raise AgentRunMemoryAwareContractValidationError(
            "selected_base_block_count exceeds base_block_count."
        )
    if selected_base_block_count + summed_selected_items < 1:
        raise AgentRunMemoryAwareContractValidationError(
            "Memory-aware model selection must select at least one reference."
        )
    if not recall_attempted and recall_slots:
        raise AgentRunMemoryAwareContractValidationError(
            "unattempted Recall must not record slots."
        )
    _require_durable_false_flags(contract_payload)
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_selection_recorded_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_selection_recorded_payload(payload)


def agent_run_memory_aware_model_inference_intent_payload(
    *,
    agent_run_invocation_id: str,
    child_model_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    memory_selection_event_id: str,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build the exact pre-effect model intent linked to Memory selection."""

    _require_agent_run_initiator(initiator)
    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    model_provider = binding.payload["model_provider"]
    return parse_agent_run_memory_aware_model_inference_intent_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            "schema_version": (AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_VERSION),
            "agent_run_invocation_id": agent_run_invocation_id,
            "child_model_invocation_id": child_model_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "memory_selection_event_id": memory_selection_event_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "model_provider_id": model_provider["provider_id"],
            "model_provider_plugin_id": model_provider["provider_plugin_id"],
            "selected_model_id": binding.payload["selected_model_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_schema_id": (AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID),
            "agent_authority_scope_digest": authority_scope.digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": binding.payload["model_authority_scope_digest"],
            "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_model_inference_intent_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_FIELDS,
        "Memory-aware agent run model inference intent",
        schema_id=AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
        schema_version=(AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_VERSION),
    )
    _validate_durable_ids(
        contract_payload,
        (
            "agent_run_invocation_id",
            "child_model_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "memory_selection_event_id",
        ),
    )
    _validate_agent_run_initiator_payload(contract_payload["initiator"])
    _validate_agent_and_model_durable_identity(contract_payload)
    _validate_memory_aware_durable_profile(contract_payload)
    _validate_memory_aware_authority_identity(contract_payload)
    _require_fixed_text(
        "request_schema_id",
        contract_payload["request_schema_id"],
        MODEL_INFER_REQUEST_SCHEMA_ID,
    )
    _require_fixed_text(
        "response_schema_id",
        contract_payload["response_schema_id"],
        MODEL_INFER_RESPONSE_SCHEMA_ID,
    )
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_model_inference_intent_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_model_inference_intent_payload(payload)


def agent_run_memory_aware_failure_closure_payload(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    failure_reason_code: str,
    memory_selection_recorded: bool,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build a closed failure fact without semantic or provider result content."""

    _require_agent_run_initiator(initiator)
    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    model_provider = binding.payload["model_provider"]
    return parse_agent_run_memory_aware_failure_closure_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
            "schema_version": AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "model_provider_id": model_provider["provider_id"],
            "model_provider_plugin_id": model_provider["provider_plugin_id"],
            "selected_model_id": binding.payload["selected_model_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_digest": authority_scope.digest,
            "model_authority_scope_digest": binding.payload["model_authority_scope_digest"],
            "failure_reason_code": failure_reason_code,
            "memory_selection_recorded": memory_selection_recorded,
            "model_intent_recorded": model_intent_recorded,
            "model_relation_recorded": model_relation_recorded,
            "outer_trace_recorded": outer_trace_recorded,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_failure_closure_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_FIELDS,
        "Memory-aware agent run failure closure",
        schema_id=AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
        schema_version=AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_VERSION,
    )
    _validate_durable_ids(
        contract_payload,
        ("agent_run_invocation_id", "job_id", "run_id", "move_id"),
    )
    _validate_agent_run_initiator_payload(contract_payload["initiator"])
    _validate_agent_and_model_durable_identity(contract_payload)
    _validate_memory_aware_durable_profile(contract_payload)
    _require_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    _require_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    validate_agent_run_memory_aware_failure_reason_code(contract_payload["failure_reason_code"])
    memory_selection_recorded = _require_boolean(
        "memory_selection_recorded",
        contract_payload["memory_selection_recorded"],
    )
    model_intent_recorded = _require_boolean(
        "model_intent_recorded",
        contract_payload["model_intent_recorded"],
    )
    model_relation_recorded = _require_boolean(
        "model_relation_recorded",
        contract_payload["model_relation_recorded"],
    )
    outer_trace_recorded = _require_boolean(
        "outer_trace_recorded",
        contract_payload["outer_trace_recorded"],
    )
    if model_intent_recorded and not memory_selection_recorded:
        raise AgentRunMemoryAwareContractValidationError(
            "model_intent_recorded requires a Memory selection record."
        )
    if model_relation_recorded and not (
        memory_selection_recorded and model_intent_recorded and outer_trace_recorded
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "model_relation_recorded requires selection, intent, and outer trace records."
        )
    failure_reason = contract_payload["failure_reason_code"]
    if failure_reason in {
        "memory_recall_failed",
        "memory_recall_authority_denied",
        "memory_recall_unavailable",
        "memory_selection_unavailable",
    } and (memory_selection_recorded or model_intent_recorded or model_relation_recorded):
        raise AgentRunMemoryAwareContractValidationError(
            "pre-selection Memory failure must not record selection or model lineage."
        )
    if failure_reason == "memory_selection_provenance_invalid" and (
        model_intent_recorded or model_relation_recorded
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "invalid Memory selection provenance must precede model lineage."
        )
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_failure_closure_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_failure_closure_payload(payload)
