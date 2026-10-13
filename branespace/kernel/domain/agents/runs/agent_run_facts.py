from __future__ import annotations

from collections.abc import (
    Mapping,
    Sequence,
)
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    _NARROWED_MODEL_REQUEST_FIELDS,
    _RELATION_PARTICIPANT_CONTRACT,
    AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_FAILURE_CLOSURE_FIELDS,
    AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID,
    AGENT_RUN_FAILURE_CLOSURE_SCHEMA_VERSION,
    AGENT_RUN_FAILURE_CLOSURE_V2_FIELDS,
    AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID,
    AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_VERSION,
    AGENT_RUN_FAILURE_REASON_CODES,
    AGENT_RUN_JOB_METADATA_FIELDS,
    AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    AGENT_RUN_JOB_METADATA_SCHEMA_VERSION,
    AGENT_RUN_JOB_METADATA_V2_FIELDS,
    AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
    AGENT_RUN_JOB_METADATA_V2_SCHEMA_VERSION,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
    AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS,
    AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_VERSION,
    AGENT_RUN_MODEL_INFERENCE_INTENT_V2_FIELDS,
    AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID,
    AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_VERSION,
    AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    AGENT_RUN_MOVE_METADATA_FIELDS,
    AGENT_RUN_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_MOVE_METADATA_SCHEMA_VERSION,
    AGENT_RUN_PLUGIN_INITIATOR_KIND,
    AgentRunContractValidationError,
    _closed_durable_payload,
    _freeze_durable_payload,
    _json_object,
    _require_allowed_fields,
    _require_fixed_text,
    _required_bool,
    _required_digest,
    _validate_common_profile_and_digest_fields,
    _validate_required_text_fields,
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.runs.managed_execution import (
    MANAGED_AGENT_RUN_INITIATOR_KIND,
    MANAGED_FAILURE_CLOSURE_SCHEMA_ID,
    MANAGED_JOB_METADATA_SCHEMA_ID,
    MANAGED_MODEL_INTENT_SCHEMA_ID,
    ManagedAgentRunOrigin,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    ContextualModelInferenceContractValidationError,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    validate_relation_participants,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def _require_managed_fact_identity(initiator, payload) -> None:
    if initiator.kind != MANAGED_AGENT_RUN_INITIATOR_KIND:
        raise AgentRunContractValidationError("managed fact requires a managed initiator.")
    ManagedAgentRunOrigin.from_payload(initiator.payload["managed"]).require_operation(
        operation_id=payload["agent_run_invocation_id"],
        execution_profile=payload["execution_profile"],
    )


def agent_run_job_metadata_payload(
    *,
    agent_run_invocation_id: str,
    caller_plugin_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_job_metadata_payload(
        {
            "schema_id": AGENT_RUN_JOB_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_JOB_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "caller_plugin_id": caller_plugin_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "execution_profile": execution_profile,
            "binding_digest": binding_digest,
            "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def agent_run_job_metadata_payload_for_initiator(
    *,
    agent_run_invocation_id: str,
    initiator: AgentRunInitiator,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    if not isinstance(initiator, AgentRunInitiator):
        raise AgentRunContractValidationError("initiator must be an AgentRunInitiator.")
    if initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert initiator.caller_plugin_id is not None
        return agent_run_job_metadata_payload(
            agent_run_invocation_id=agent_run_invocation_id,
            caller_plugin_id=initiator.caller_plugin_id,
            agent_provider_id=agent_provider_id,
            agent_provider_plugin_id=agent_provider_plugin_id,
            binding_digest=binding_digest,
            agent_authority_scope_digest=agent_authority_scope_digest,
            execution_profile=execution_profile,
            payload_persisted=payload_persisted,
            response_data_persisted=response_data_persisted,
        )
    return parse_agent_run_job_metadata_payload(
        {
            "schema_id": MANAGED_JOB_METADATA_SCHEMA_ID
            if initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
            else AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
            "schema_version": 1
            if initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
            else AGENT_RUN_JOB_METADATA_V2_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "execution_profile": execution_profile,
            "binding_digest": binding_digest,
            "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_job_metadata_payload(payload: Any) -> Mapping[str, Any]:
    candidate = _json_object(payload, "agent run job metadata")
    managed = candidate.get("schema_id") == MANAGED_JOB_METADATA_SCHEMA_ID
    if managed or candidate.get("schema_id") == AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_JOB_METADATA_V2_FIELDS,
            "agent run job metadata",
            schema_id=MANAGED_JOB_METADATA_SCHEMA_ID
            if managed
            else AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
            schema_version=1 if managed else AGENT_RUN_JOB_METADATA_V2_SCHEMA_VERSION,
        )
        _validate_required_text_fields(
            contract_payload,
            (
                "agent_run_invocation_id",
                "agent_provider_id",
                "agent_provider_plugin_id",
            ),
        )
        initiator = AgentRunInitiator.from_payload(contract_payload["initiator"])
        if managed:
            _require_managed_fact_identity(initiator, contract_payload)
        elif initiator.kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
            raise AgentRunContractValidationError(
                "agent run job metadata v2 requires a local operator initiator."
            )
    else:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_JOB_METADATA_FIELDS,
            "agent run job metadata",
            schema_id=AGENT_RUN_JOB_METADATA_SCHEMA_ID,
            schema_version=AGENT_RUN_JOB_METADATA_SCHEMA_VERSION,
        )
        _validate_required_text_fields(
            contract_payload,
            (
                "agent_run_invocation_id",
                "caller_plugin_id",
                "agent_provider_id",
                "agent_provider_plugin_id",
            ),
        )
    _validate_common_profile_and_digest_fields(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_job_metadata_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_job_metadata_payload(payload)


def agent_run_move_metadata_payload(
    *,
    agent_run_invocation_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    model_authority_scope_digest: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_move_metadata_payload(
        {
            "schema_id": AGENT_RUN_MOVE_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_MOVE_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "model_provider_id": model_provider_id,
            "model_provider_plugin_id": model_provider_plugin_id,
            "selected_model_id": selected_model_id,
            "execution_profile": execution_profile,
            "binding_digest": binding_digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": model_authority_scope_digest,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_move_metadata_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _closed_durable_payload(
        payload,
        AGENT_RUN_MOVE_METADATA_FIELDS,
        "agent run move metadata",
        schema_id=AGENT_RUN_MOVE_METADATA_SCHEMA_ID,
        schema_version=AGENT_RUN_MOVE_METADATA_SCHEMA_VERSION,
    )
    _validate_required_text_fields(
        contract_payload,
        (
            "agent_run_invocation_id",
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "selected_model_id",
        ),
    )
    _validate_common_profile_and_digest_fields(contract_payload)
    _require_fixed_text(
        "model_authority_scope_schema_id",
        contract_payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_move_metadata_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_move_metadata_payload(payload)


def agent_run_model_inference_intent_payload(
    *,
    agent_run_invocation_id: str,
    child_model_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    caller_plugin_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    request_schema_id: str = MODEL_INFER_REQUEST_SCHEMA_ID,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_model_inference_intent_payload(
        {
            "schema_id": AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            "schema_version": AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "child_model_invocation_id": child_model_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "caller_plugin_id": caller_plugin_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "model_provider_id": model_provider_id,
            "model_provider_plugin_id": model_provider_plugin_id,
            "selected_model_id": selected_model_id,
            "execution_profile": execution_profile,
            "binding_digest": binding_digest,
            "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": model_authority_scope_digest,
            "request_schema_id": request_schema_id,
            "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def agent_run_model_inference_intent_payload_for_initiator(
    *,
    agent_run_invocation_id: str,
    child_model_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    initiator: AgentRunInitiator,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    request_schema_id: str = MODEL_INFER_REQUEST_SCHEMA_ID,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    if not isinstance(initiator, AgentRunInitiator):
        raise AgentRunContractValidationError("initiator must be an AgentRunInitiator.")
    common = {
        "agent_run_invocation_id": agent_run_invocation_id,
        "child_model_invocation_id": child_model_invocation_id,
        "job_id": job_id,
        "run_id": run_id,
        "move_id": move_id,
        "agent_provider_id": agent_provider_id,
        "agent_provider_plugin_id": agent_provider_plugin_id,
        "model_provider_id": model_provider_id,
        "model_provider_plugin_id": model_provider_plugin_id,
        "selected_model_id": selected_model_id,
        "execution_profile": execution_profile,
        "binding_digest": binding_digest,
        "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
        "agent_authority_scope_digest": agent_authority_scope_digest,
        "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
        "model_authority_scope_digest": model_authority_scope_digest,
        "request_schema_id": request_schema_id,
        "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
        "payload_persisted": payload_persisted,
        "response_data_persisted": response_data_persisted,
    }
    if initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert initiator.caller_plugin_id is not None
        host_owned_fields = {
            "execution_profile",
            "agent_authority_scope_schema_id",
            "model_authority_scope_schema_id",
            "request_schema_id",
            "response_schema_id",
        }
        return agent_run_model_inference_intent_payload(
            caller_plugin_id=initiator.caller_plugin_id,
            execution_profile=execution_profile,
            request_schema_id=request_schema_id,
            **{key: value for key, value in common.items() if key not in host_owned_fields},
        )
    return parse_agent_run_model_inference_intent_payload(
        {
            "schema_id": MANAGED_MODEL_INTENT_SCHEMA_ID
            if initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
            else AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID,
            "schema_version": 1
            if initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
            else AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_VERSION,
            "initiator": initiator.payload,
            **common,
        }
    )


def parse_agent_run_model_inference_intent_payload(payload: Any) -> Mapping[str, Any]:
    candidate = _json_object(payload, "agent run model inference intent")
    managed = candidate.get("schema_id") == MANAGED_MODEL_INTENT_SCHEMA_ID
    if managed or candidate.get("schema_id") == AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_MODEL_INFERENCE_INTENT_V2_FIELDS,
            "agent run model inference intent",
            schema_id=MANAGED_MODEL_INTENT_SCHEMA_ID
            if managed
            else AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID,
            schema_version=1 if managed else AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_VERSION,
        )
        initiator = AgentRunInitiator.from_payload(contract_payload["initiator"])
        if managed:
            _require_managed_fact_identity(initiator, contract_payload)
        elif initiator.kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
            raise AgentRunContractValidationError(
                "agent run model inference intent v2 requires a local operator initiator."
            )
        caller_fields: tuple[str, ...] = ()
    else:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS,
            "agent run model inference intent",
            schema_id=AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            schema_version=AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_VERSION,
        )
        caller_fields = ("caller_plugin_id",)
    _validate_required_text_fields(
        contract_payload,
        (
            "agent_run_invocation_id",
            "child_model_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            *caller_fields,
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "selected_model_id",
        ),
    )
    _validate_common_profile_and_digest_fields(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    _require_fixed_text(
        "model_authority_scope_schema_id",
        contract_payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    expected_request_schema_id = (
        MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
        if agent_run_execution_profile_is_contextual(contract_payload["execution_profile"])
        else MODEL_INFER_REQUEST_SCHEMA_ID
    )
    _require_fixed_text(
        "request_schema_id",
        contract_payload["request_schema_id"],
        expected_request_schema_id,
    )
    _require_fixed_text(
        "response_schema_id",
        contract_payload["response_schema_id"],
        MODEL_INFER_RESPONSE_SCHEMA_ID,
    )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_model_inference_intent_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_model_inference_intent_payload(payload)


def agent_run_failure_closure_payload(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    caller_plugin_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    failure_reason_code: str,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_failure_closure_payload(
        {
            "schema_id": AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID,
            "schema_version": AGENT_RUN_FAILURE_CLOSURE_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "caller_plugin_id": caller_plugin_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "model_provider_id": model_provider_id,
            "model_provider_plugin_id": model_provider_plugin_id,
            "selected_model_id": selected_model_id,
            "execution_profile": execution_profile,
            "binding_digest": binding_digest,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "model_authority_scope_digest": model_authority_scope_digest,
            "failure_reason_code": failure_reason_code,
            "model_intent_recorded": model_intent_recorded,
            "model_relation_recorded": model_relation_recorded,
            "outer_trace_recorded": outer_trace_recorded,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def agent_run_failure_closure_payload_for_initiator(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    initiator: AgentRunInitiator,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    failure_reason_code: str,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    if not isinstance(initiator, AgentRunInitiator):
        raise AgentRunContractValidationError("initiator must be an AgentRunInitiator.")
    common = {
        "agent_run_invocation_id": agent_run_invocation_id,
        "job_id": job_id,
        "run_id": run_id,
        "move_id": move_id,
        "agent_provider_id": agent_provider_id,
        "agent_provider_plugin_id": agent_provider_plugin_id,
        "model_provider_id": model_provider_id,
        "model_provider_plugin_id": model_provider_plugin_id,
        "selected_model_id": selected_model_id,
        "execution_profile": execution_profile,
        "binding_digest": binding_digest,
        "agent_authority_scope_digest": agent_authority_scope_digest,
        "model_authority_scope_digest": model_authority_scope_digest,
        "failure_reason_code": failure_reason_code,
        "model_intent_recorded": model_intent_recorded,
        "model_relation_recorded": model_relation_recorded,
        "outer_trace_recorded": outer_trace_recorded,
        "payload_persisted": payload_persisted,
        "response_data_persisted": response_data_persisted,
    }
    if initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert initiator.caller_plugin_id is not None
        return agent_run_failure_closure_payload(
            caller_plugin_id=initiator.caller_plugin_id,
            execution_profile=execution_profile,
            **{key: value for key, value in common.items() if key != "execution_profile"},
        )
    return parse_agent_run_failure_closure_payload(
        {
            "schema_id": MANAGED_FAILURE_CLOSURE_SCHEMA_ID
            if initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
            else AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID,
            "schema_version": 1
            if initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND
            else AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_VERSION,
            "initiator": initiator.payload,
            **common,
        }
    )


def parse_agent_run_failure_closure_payload(payload: Any) -> Mapping[str, Any]:
    candidate = _json_object(payload, "agent run failure closure")
    managed = candidate.get("schema_id") == MANAGED_FAILURE_CLOSURE_SCHEMA_ID
    if managed or candidate.get("schema_id") == AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_FAILURE_CLOSURE_V2_FIELDS,
            "agent run failure closure",
            schema_id=MANAGED_FAILURE_CLOSURE_SCHEMA_ID
            if managed
            else AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID,
            schema_version=1 if managed else AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_VERSION,
        )
        initiator = AgentRunInitiator.from_payload(contract_payload["initiator"])
        if managed:
            _require_managed_fact_identity(initiator, contract_payload)
        elif initiator.kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
            raise AgentRunContractValidationError(
                "agent run failure closure v2 requires a local operator initiator."
            )
        caller_fields: tuple[str, ...] = ()
    else:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_FAILURE_CLOSURE_FIELDS,
            "agent run failure closure",
            schema_id=AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID,
            schema_version=AGENT_RUN_FAILURE_CLOSURE_SCHEMA_VERSION,
        )
        caller_fields = ("caller_plugin_id",)
    _validate_required_text_fields(
        contract_payload,
        (
            "agent_run_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            *caller_fields,
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "selected_model_id",
        ),
    )
    _validate_common_profile_and_digest_fields(contract_payload)
    _required_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    validate_agent_run_failure_reason_code(contract_payload["failure_reason_code"])
    for field_name in (
        "model_intent_recorded",
        "model_relation_recorded",
        "outer_trace_recorded",
    ):
        _required_bool(field_name, contract_payload[field_name])
    if contract_payload["model_relation_recorded"] and not (
        contract_payload["model_intent_recorded"] and contract_payload["outer_trace_recorded"]
    ):
        raise AgentRunContractValidationError(
            "model_relation_recorded requires model intent and outer trace records."
        )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_failure_closure_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_failure_closure_payload(payload)


def validate_agent_run_narrowed_model_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run narrowed model request")
    _require_allowed_fields(
        contract_payload,
        _NARROWED_MODEL_REQUEST_FIELDS,
        "agent run narrowed model request",
    )
    try:
        return ModelInferenceRequest.from_payload(contract_payload).payload
    except ModelInferenceContractValidationError as exc:
        raise AgentRunContractValidationError(
            "agent run narrowed model request is invalid."
        ) from exc


def build_agent_run_bound_model_inference_request(
    payload: Any,
    *,
    selected_model_id: str,
) -> ModelInferenceRequest:
    narrowed_payload = validate_agent_run_narrowed_model_request_payload(payload)
    compatible_payload = to_json_compatible(narrowed_payload)
    if not isinstance(compatible_payload, dict):
        raise AgentRunContractValidationError(
            "agent run narrowed model request must be a JSON object."
        )
    compatible_payload["model"] = {"requested_model_id": selected_model_id}
    try:
        return ModelInferenceRequest.from_payload(compatible_payload)
    except ModelInferenceContractValidationError as exc:
        raise AgentRunContractValidationError("bound model request is invalid.") from exc


def build_agent_run_bound_contextual_model_inference_request(
    payload: Any,
    *,
    selected_model_id: str,
) -> ContextualModelInferenceRequest:
    compatible_payload = to_json_compatible(payload)
    if not isinstance(compatible_payload, dict):
        raise AgentRunContractValidationError(
            "agent run contextual model request must be a JSON object."
        )
    compatible_payload["model"] = {"requested_model_id": selected_model_id}
    try:
        return ContextualModelInferenceRequest.from_payload(compatible_payload)
    except ContextualModelInferenceContractValidationError as exc:
        raise AgentRunContractValidationError("bound contextual model request is invalid.") from exc


def agent_run_model_inference_relation_participants(
    *,
    move_id: str,
    model_inference_intent_event_id: str,
    model_invocation_started_event_id: str,
    model_invocation_terminal_event_id: str,
    model_inference_trace_event_id: str,
) -> tuple[RelationParticipant, ...]:
    target_ids = (
        move_id,
        model_inference_intent_event_id,
        model_invocation_started_event_id,
        model_invocation_terminal_event_id,
        model_inference_trace_event_id,
    )
    participants = tuple(
        RelationParticipant(
            role=role,
            target_type=target_type,
            target_id=target_id,
            position=position,
        )
        for position, ((role, target_type), target_id) in enumerate(
            zip(_RELATION_PARTICIPANT_CONTRACT, target_ids, strict=True),
            start=1,
        )
    )
    return validate_agent_run_model_inference_relation_participants(participants)


def validate_agent_run_model_inference_relation_participants(
    participants: Sequence[RelationParticipant],
) -> tuple[RelationParticipant, ...]:
    if isinstance(participants, str | bytes | bytearray) or not isinstance(participants, Sequence):
        raise AgentRunContractValidationError("relation participants must be a sequence.")
    normalized = tuple(participants)
    if len(normalized) != len(_RELATION_PARTICIPANT_CONTRACT):
        raise AgentRunContractValidationError(
            "agent run model relation requires five participants."
        )
    try:
        validate_relation_participants(normalized)
    except BraneValidationError as exc:
        raise AgentRunContractValidationError("agent run model relation is invalid.") from exc
    for position, (participant, (expected_role, expected_target_type)) in enumerate(
        zip(normalized, _RELATION_PARTICIPANT_CONTRACT, strict=True),
        start=1,
    ):
        if (
            participant.position != position
            or participant.role != expected_role
            or participant.target_type is not expected_target_type
        ):
            raise AgentRunContractValidationError(
                "agent run model relation participant contract is invalid."
            )
    return normalized


def agent_run_model_inference_relation(
    *,
    relation_id: str,
    source_event_id: str,
    created_at: str,
    move_id: str,
    model_inference_intent_event_id: str,
    model_invocation_started_event_id: str,
    model_invocation_terminal_event_id: str,
    model_inference_trace_event_id: str,
) -> Relation:
    try:
        relation = Relation(
            id=relation_id,
            relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
            participants=agent_run_model_inference_relation_participants(
                move_id=move_id,
                model_inference_intent_event_id=model_inference_intent_event_id,
                model_invocation_started_event_id=model_invocation_started_event_id,
                model_invocation_terminal_event_id=model_invocation_terminal_event_id,
                model_inference_trace_event_id=model_inference_trace_event_id,
            ),
            source_event_id=source_event_id,
            created_at=created_at,
            schema_version=AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
        )
    except BraneValidationError as exc:
        raise AgentRunContractValidationError("agent run model relation is invalid.") from exc
    return validate_agent_run_model_inference_relation(relation)


def validate_agent_run_model_inference_relation(relation: Relation) -> Relation:
    if not isinstance(relation, Relation):
        raise AgentRunContractValidationError("relation must be a Relation.")
    if relation.relation_type != AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE:
        raise AgentRunContractValidationError("agent run model relation type is invalid.")
    if relation.schema_version != AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION:
        raise AgentRunContractValidationError("agent run model relation schema is invalid.")
    validate_agent_run_model_inference_relation_participants(relation.participants)
    return relation


def validate_agent_run_failure_reason_code(value: Any) -> str:
    if not isinstance(value, str) or value not in AGENT_RUN_FAILURE_REASON_CODES:
        raise AgentRunContractValidationError("failure_reason_code is unsupported.")
    return value
