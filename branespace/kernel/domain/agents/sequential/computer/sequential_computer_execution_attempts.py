"""Intent and terminal evidence for ADR-123 Run-delegated computer execution."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SequentialRunComputerExecutionValidationError,
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
    _require_hmac_sha256,
    sequential_run_computer_limits_digest,
    sequential_run_computer_policy_digest,
    validate_sequential_run_computer_limits_payload,
    validate_sequential_run_computer_policy_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    exact_object,
    freeze,
    integer,
    literal,
    required_false,
    schema,
    sha256,
    strict_json_snapshot,
    text,
    timestamp,
    uuid,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentSessionMetadataValidationError,
    sequential_computer_binding_digest,
    validate_sequential_computer_binding,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE,
    COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE,
    COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    COMPUTER_EXECUTE_MAX_TERMINATION_CODE,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    COMPUTER_EXECUTION_OUTCOME_CANCELLED,
    COMPUTER_EXECUTION_OUTCOME_COMPLETED,
    COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
    COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED,
    COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED,
    COMPUTER_EXECUTION_PROVIDER_OUTCOMES,
    ComputerExecutionContractValidationError,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER

__all__ = (
    "SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE",
    "SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE",
    "SEQUENTIAL_RUN_COMPUTER_INTENT_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE",
    "SEQUENTIAL_RUN_COMPUTER_TERMINAL_SCHEMA_ID",
    "SequentialRunComputerExecutionIntent",
    "SequentialRunComputerExecutionTerminal",
    "build_sequential_run_computer_execution_intent",
    "build_sequential_run_computer_execution_terminal",
    "validate_sequential_run_computer_execution_intent_delegation",
    "validate_sequential_run_computer_execution_intent_payload",
    "validate_sequential_run_computer_execution_terminal_intent",
    "validate_sequential_run_computer_execution_terminal_payload",
)

SEQUENTIAL_RUN_COMPUTER_INTENT_SCHEMA_ID = "computer.execute.intent.run_delegated.v1"
REMOTE_RUN_COMPUTER_INTENT_SCHEMA_ID = "computer.execute.intent.remote_channel.v1"
SEQUENTIAL_RUN_COMPUTER_TERMINAL_SCHEMA_ID = "computer.execute.terminal.run_delegated.v1"

SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE = "kernel.computer.execution"
SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE = (
    "kernel.computer.execution.run_delegated.intent_recorded"
)
SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE = (
    "kernel.computer.execution.run_delegated.terminal_recorded"
)

_INTENT_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "move_sequence",
        "delegation_id",
        "delegation_scope_digest",
        "allowance_ordinal",
        "actor_id",
        "command_origin",
        "authority_scope",
        "agent_binding_digest",
        "binding",
        "policy",
        "limits",
        "physical_resource_lock_id",
        "request_schema_id",
        "plan_commitment",
        "operation_request_commitment",
        "computer_output_flow_id",
        "request_content_persisted",
        "response_content_persisted",
        "recorded_at",
    }
)
_TERMINAL_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "intent_event_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "move_sequence",
        "delegation_id",
        "delegation_scope_digest",
        "allowance_ordinal",
        "physical_resource_lock_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
        "plan_commitment",
        "operation_request_commitment",
        "provider_outcome",
        "streams_present",
        "termination_kind",
        "termination_code",
        "stdout_retained_byte_count",
        "stdout_complete",
        "stderr_retained_byte_count",
        "stderr_complete",
        "request_content_persisted",
        "response_content_persisted",
        "recorded_at",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunComputerExecutionIntent:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_computer_execution_intent_payload(self.payload),
        )

    @property
    def operation_id(self) -> str:
        return self.payload["operation_id"]

    @property
    def recorded_at(self) -> str:
        return self.payload["recorded_at"]


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunComputerExecutionTerminal:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_computer_execution_terminal_payload(self.payload),
        )

    @property
    def operation_id(self) -> str:
        return self.payload["operation_id"]

    @property
    def provider_outcome(self) -> str:
        return self.payload["provider_outcome"]


def build_sequential_run_computer_execution_intent(
    *,
    delegation: SequentialRunDelegation,
    operation_id: str,
    invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    move_sequence: int,
    agent_binding_digest: str,
    binding: Mapping[str, Any],
    policy: SequentialRunComputerPolicy | Mapping[str, Any],
    limits: SequentialRunComputerLimits | Mapping[str, Any],
    operation_request_commitment: str,
    recorded_at: str,
) -> SequentialRunComputerExecutionIntent:
    exact_delegation = _revalidate_delegation(delegation)
    if exact_delegation.state not in {
        SequentialRunDelegationState.ACTIVE,
        SequentialRunDelegationState.EXHAUSTED,
    }:
        raise SequentialRunComputerExecutionValidationError(
            "computer intent requires a newly reserved delegation."
        )
    if exact_delegation.active_operation_id != operation_id:
        raise SequentialRunComputerExecutionValidationError(
            "computer intent operation does not own the delegation reservation."
        )
    allowance_ordinal = exact_delegation.allowance_reserved
    exact_binding = _validate_binding(binding)
    exact_policy = validate_sequential_run_computer_policy_payload(
        policy.payload if type(policy) is SequentialRunComputerPolicy else policy
    )
    exact_limits = validate_sequential_run_computer_limits_payload(
        limits.payload if type(limits) is SequentialRunComputerLimits else limits,
        platform_family=exact_binding["platform_family"],
    )
    _validate_components_against_delegation(
        delegation=exact_delegation,
        agent_binding_digest=agent_binding_digest,
        binding=exact_binding,
        policy=exact_policy,
        limits=exact_limits,
    )
    if _time(recorded_at) < _time(exact_delegation.state_changed_at):
        raise SequentialRunComputerExecutionValidationError(
            "intent recorded_at cannot precede its reservation."
        )
    intent = SequentialRunComputerExecutionIntent(
        {
            "schema_id": REMOTE_RUN_COMPUTER_INTENT_SCHEMA_ID
            if exact_delegation.scope.payload["command_origin"] == "remote.channel"
            else SEQUENTIAL_RUN_COMPUTER_INTENT_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": operation_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "move_sequence": move_sequence,
            "delegation_id": exact_delegation.delegation_id,
            "delegation_scope_digest": exact_delegation.delegation_scope_digest,
            "allowance_ordinal": allowance_ordinal,
            "actor_id": exact_delegation.scope.payload["actor_id"],
            "command_origin": exact_delegation.scope.payload["command_origin"],
            "authority_scope": exact_delegation.scope.payload["authority_scope"],
            "agent_binding_digest": agent_binding_digest,
            "binding": exact_binding,
            "policy": exact_policy,
            "limits": exact_limits,
            "physical_resource_lock_id": exact_delegation.scope.payload[
                "physical_resource_lock_id"
            ],
            "request_schema_id": COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
            "plan_commitment": exact_delegation.scope.payload["plan_commitment"],
            "operation_request_commitment": operation_request_commitment,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "request_content_persisted": False,
            "response_content_persisted": False,
            "recorded_at": recorded_at,
        }
    )
    validate_sequential_run_computer_execution_intent_delegation(
        intent,
        delegation=exact_delegation,
    )
    return intent


def validate_sequential_run_computer_execution_intent_payload(value: Any) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "run-delegated computer intent"),
        _INTENT_FIELDS,
        "run-delegated computer intent",
    )
    remote = payload["schema_id"] == REMOTE_RUN_COMPUTER_INTENT_SCHEMA_ID
    schema(
        payload,
        REMOTE_RUN_COMPUTER_INTENT_SCHEMA_ID
        if remote
        else SEQUENTIAL_RUN_COMPUTER_INTENT_SCHEMA_ID,
    )
    for field_name in (
        "operation_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "delegation_id",
    ):
        uuid(field_name, payload[field_name])
    integer("move_sequence", payload["move_sequence"], minimum=1)
    integer("allowance_ordinal", payload["allowance_ordinal"], minimum=1, maximum=MAX_EXACT_INTEGER)
    policy = validate_sequential_run_computer_policy_payload(payload["policy"])
    literal(
        "actor_id", payload["actor_id"], policy["actor_id"] if remote else SEQUENTIAL_RUN_ACTOR_ID
    )
    if (
        payload["command_origin"]
        not in ({"remote.channel"} if remote else {"local.cli", "local.http"})
        or type(payload["command_origin"]) is not str
        or remote != (policy["allowed_origins"] == ("remote.channel",))
    ):
        raise SequentialRunComputerExecutionValidationError("command_origin is unsupported.")
    text("authority_scope", payload["authority_scope"], maximum=8_192)
    sha256("delegation_scope_digest", payload["delegation_scope_digest"])
    sha256("agent_binding_digest", payload["agent_binding_digest"])
    exact_binding = _validate_binding(payload["binding"])
    exact_policy = validate_sequential_run_computer_policy_payload(payload["policy"])
    exact_limits = validate_sequential_run_computer_limits_payload(
        payload["limits"],
        platform_family=exact_binding["platform_family"],
    )
    if (
        exact_binding["policy_digest"] != sequential_run_computer_policy_digest(exact_policy)
        or exact_binding["limits_digest"] != sequential_run_computer_limits_digest(exact_limits)
        or exact_policy["limits_digest"] != sequential_run_computer_limits_digest(exact_limits)
    ):
        raise SequentialRunComputerExecutionValidationError(
            "intent binding, policy, and limits digests do not agree."
        )
    sha256("physical_resource_lock_id", payload["physical_resource_lock_id"])
    if payload["physical_resource_lock_id"] != exact_binding["physical_resource_lock_id"]:
        raise SequentialRunComputerExecutionValidationError(
            "intent physical resource lock does not match its binding."
        )
    literal("request_schema_id", payload["request_schema_id"], COMPUTER_EXECUTE_REQUEST_SCHEMA_ID)
    _require_hmac_sha256("plan_commitment", payload["plan_commitment"])
    _require_hmac_sha256("operation_request_commitment", payload["operation_request_commitment"])
    literal(
        "computer_output_flow_id",
        payload["computer_output_flow_id"],
        SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    )
    required_false("request_content_persisted", payload["request_content_persisted"])
    required_false("response_content_persisted", payload["response_content_persisted"])
    timestamp("recorded_at", payload["recorded_at"])
    payload["binding"] = exact_binding
    payload["policy"] = exact_policy
    payload["limits"] = exact_limits
    return freeze(payload)


def validate_sequential_run_computer_execution_intent_delegation(
    intent: SequentialRunComputerExecutionIntent,
    *,
    delegation: SequentialRunDelegation,
) -> None:
    exact_intent = _revalidate_intent(intent)
    exact_delegation = _revalidate_delegation(delegation)
    if exact_delegation.state not in {
        SequentialRunDelegationState.ACTIVE,
        SequentialRunDelegationState.EXHAUSTED,
    }:
        raise SequentialRunComputerExecutionValidationError(
            "computer intent requires a newly reserved delegation."
        )
    scope = exact_delegation.scope.payload
    comparisons = (
        (exact_intent.payload["operation_id"], exact_delegation.active_operation_id),
        (exact_intent.payload["invocation_id"], scope["invocation_id"]),
        (exact_intent.payload["job_id"], scope["job_id"]),
        (exact_intent.payload["run_id"], scope["run_id"]),
        (exact_intent.payload["delegation_id"], exact_delegation.delegation_id),
        (
            exact_intent.payload["delegation_scope_digest"],
            exact_delegation.delegation_scope_digest,
        ),
        (exact_intent.payload["allowance_ordinal"], exact_delegation.allowance_reserved),
        (exact_intent.payload["actor_id"], scope["actor_id"]),
        (exact_intent.payload["command_origin"], scope["command_origin"]),
        (exact_intent.payload["authority_scope"], scope["authority_scope"]),
        (exact_intent.payload["agent_binding_digest"], scope["agent_binding_digest"]),
        (
            sequential_computer_binding_digest(exact_intent.payload["binding"]),
            scope["computer_binding_digest"],
        ),
        (exact_intent.payload["physical_resource_lock_id"], scope["physical_resource_lock_id"]),
        (exact_intent.payload["plan_commitment"], scope["plan_commitment"]),
        (exact_intent.payload["computer_output_flow_id"], scope["computer_output_flow_id"]),
    )
    if any(left != right for left, right in comparisons):
        raise SequentialRunComputerExecutionValidationError(
            "computer intent does not match its delegation."
        )
    if _time(exact_intent.recorded_at) < _time(exact_delegation.state_changed_at):
        raise SequentialRunComputerExecutionValidationError(
            "computer intent precedes its delegation reservation."
        )
    _validate_components_against_delegation(
        delegation=exact_delegation,
        agent_binding_digest=exact_intent.payload["agent_binding_digest"],
        binding=exact_intent.payload["binding"],
        policy=exact_intent.payload["policy"],
        limits=exact_intent.payload["limits"],
    )


def build_sequential_run_computer_execution_terminal(
    *,
    intent: SequentialRunComputerExecutionIntent,
    intent_event_id: str,
    response: ComputerExecutionResponse,
    recorded_at: str,
) -> SequentialRunComputerExecutionTerminal:
    exact_intent = _revalidate_intent(intent)
    uuid("intent_event_id", intent_event_id)
    exact_response = _revalidate_response(response)
    binding = exact_intent.payload["binding"]
    if exact_response.contract_id != binding["contract_id"]:
        raise SequentialRunComputerExecutionValidationError(
            "provider response contract does not match the computer intent."
        )
    if _time(recorded_at) < _time(exact_intent.recorded_at):
        raise SequentialRunComputerExecutionValidationError(
            "terminal recorded_at cannot precede the intent."
        )
    response_payload = exact_response.payload
    termination = response_payload.get("termination")
    stdout = response_payload.get("stdout")
    stderr = response_payload.get("stderr")
    streams_present = stdout is not None
    if streams_present:
        assert stderr is not None
        if stdout["byte_count"] > exact_intent.payload["limits"]["stdout_bytes"]:
            raise SequentialRunComputerExecutionValidationError(
                "provider stdout exceeds the sealed retained-byte limit."
            )
        if stderr["byte_count"] > exact_intent.payload["limits"]["stderr_bytes"]:
            raise SequentialRunComputerExecutionValidationError(
                "provider stderr exceeds the sealed retained-byte limit."
            )
    intent_payload = exact_intent.payload
    terminal = SequentialRunComputerExecutionTerminal(
        {
            "schema_id": SEQUENTIAL_RUN_COMPUTER_TERMINAL_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": intent_payload["operation_id"],
            "intent_event_id": intent_event_id,
            "invocation_id": intent_payload["invocation_id"],
            "job_id": intent_payload["job_id"],
            "run_id": intent_payload["run_id"],
            "move_id": intent_payload["move_id"],
            "move_sequence": intent_payload["move_sequence"],
            "delegation_id": intent_payload["delegation_id"],
            "delegation_scope_digest": intent_payload["delegation_scope_digest"],
            "allowance_ordinal": intent_payload["allowance_ordinal"],
            "physical_resource_lock_id": intent_payload["physical_resource_lock_id"],
            "binding_digest": sequential_computer_binding_digest(intent_payload["binding"]),
            "policy_digest": sequential_run_computer_policy_digest(intent_payload["policy"]),
            "limits_digest": sequential_run_computer_limits_digest(intent_payload["limits"]),
            "plan_commitment": intent_payload["plan_commitment"],
            "operation_request_commitment": intent_payload["operation_request_commitment"],
            "provider_outcome": exact_response.outcome,
            "streams_present": streams_present,
            "termination_kind": None if termination is None else termination["kind"],
            "termination_code": None if termination is None else termination["code"],
            "stdout_retained_byte_count": None if stdout is None else stdout["byte_count"],
            "stdout_complete": None if stdout is None else stdout["complete"],
            "stderr_retained_byte_count": None if stderr is None else stderr["byte_count"],
            "stderr_complete": None if stderr is None else stderr["complete"],
            "request_content_persisted": False,
            "response_content_persisted": False,
            "recorded_at": recorded_at,
        }
    )
    validate_sequential_run_computer_execution_terminal_intent(
        terminal,
        intent=exact_intent,
        intent_event_id=intent_event_id,
    )
    return terminal


def validate_sequential_run_computer_execution_terminal_payload(value: Any) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "run-delegated computer terminal"),
        _TERMINAL_FIELDS,
        "run-delegated computer terminal",
    )
    schema(payload, SEQUENTIAL_RUN_COMPUTER_TERMINAL_SCHEMA_ID)
    for field_name in (
        "operation_id",
        "intent_event_id",
        "invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "delegation_id",
    ):
        uuid(field_name, payload[field_name])
    integer("move_sequence", payload["move_sequence"], minimum=1)
    integer("allowance_ordinal", payload["allowance_ordinal"], minimum=1, maximum=MAX_EXACT_INTEGER)
    for field_name in (
        "delegation_scope_digest",
        "physical_resource_lock_id",
        "binding_digest",
        "policy_digest",
        "limits_digest",
    ):
        sha256(field_name, payload[field_name])
    _require_hmac_sha256("plan_commitment", payload["plan_commitment"])
    _require_hmac_sha256("operation_request_commitment", payload["operation_request_commitment"])
    _validate_provider_observation(payload)
    required_false("request_content_persisted", payload["request_content_persisted"])
    required_false("response_content_persisted", payload["response_content_persisted"])
    timestamp("recorded_at", payload["recorded_at"])
    return freeze(payload)


def validate_sequential_run_computer_execution_terminal_intent(
    terminal: SequentialRunComputerExecutionTerminal,
    *,
    intent: SequentialRunComputerExecutionIntent,
    intent_event_id: str,
) -> None:
    exact_terminal = _revalidate_terminal(terminal)
    exact_intent = _revalidate_intent(intent)
    uuid("intent_event_id", intent_event_id)
    terminal_payload = exact_terminal.payload
    intent_payload = exact_intent.payload
    comparisons = (
        (terminal_payload["operation_id"], intent_payload["operation_id"]),
        (terminal_payload["intent_event_id"], intent_event_id),
        (terminal_payload["invocation_id"], intent_payload["invocation_id"]),
        (terminal_payload["job_id"], intent_payload["job_id"]),
        (terminal_payload["run_id"], intent_payload["run_id"]),
        (terminal_payload["move_id"], intent_payload["move_id"]),
        (terminal_payload["move_sequence"], intent_payload["move_sequence"]),
        (terminal_payload["delegation_id"], intent_payload["delegation_id"]),
        (
            terminal_payload["delegation_scope_digest"],
            intent_payload["delegation_scope_digest"],
        ),
        (terminal_payload["allowance_ordinal"], intent_payload["allowance_ordinal"]),
        (
            terminal_payload["physical_resource_lock_id"],
            intent_payload["physical_resource_lock_id"],
        ),
        (
            terminal_payload["binding_digest"],
            sequential_computer_binding_digest(intent_payload["binding"]),
        ),
        (
            terminal_payload["policy_digest"],
            sequential_run_computer_policy_digest(intent_payload["policy"]),
        ),
        (
            terminal_payload["limits_digest"],
            sequential_run_computer_limits_digest(intent_payload["limits"]),
        ),
        (terminal_payload["plan_commitment"], intent_payload["plan_commitment"]),
        (
            terminal_payload["operation_request_commitment"],
            intent_payload["operation_request_commitment"],
        ),
    )
    if any(left != right for left, right in comparisons):
        raise SequentialRunComputerExecutionValidationError(
            "computer terminal does not match its canonical intent."
        )
    if _time(terminal_payload["recorded_at"]) < _time(intent_payload["recorded_at"]):
        raise SequentialRunComputerExecutionValidationError(
            "computer terminal precedes its canonical intent."
        )
    if terminal_payload["stdout_retained_byte_count"] is not None and (
        terminal_payload["stdout_retained_byte_count"] > intent_payload["limits"]["stdout_bytes"]
    ):
        raise SequentialRunComputerExecutionValidationError(
            "terminal stdout count exceeds the sealed intent limit."
        )
    if terminal_payload["stderr_retained_byte_count"] is not None and (
        terminal_payload["stderr_retained_byte_count"] > intent_payload["limits"]["stderr_bytes"]
    ):
        raise SequentialRunComputerExecutionValidationError(
            "terminal stderr count exceeds the sealed intent limit."
        )
    _validate_termination_for_contract(
        terminal_payload,
        contract_id=intent_payload["binding"]["contract_id"],
    )


def _validate_provider_observation(payload: Mapping[str, Any]) -> None:
    outcome = _require_provider_outcome(payload["provider_outcome"])
    if type(payload["streams_present"]) is not bool:
        raise SequentialRunComputerExecutionValidationError("streams_present must be Boolean.")
    streams_present = payload["streams_present"]
    stream_values = (
        payload["stdout_retained_byte_count"],
        payload["stdout_complete"],
        payload["stderr_retained_byte_count"],
        payload["stderr_complete"],
    )
    if not streams_present:
        if payload["termination_kind"] is not None or payload["termination_code"] is not None:
            raise SequentialRunComputerExecutionValidationError(
                "streamless terminal cannot carry termination metadata."
            )
        if any(value is not None for value in stream_values):
            raise SequentialRunComputerExecutionValidationError(
                "streamless terminal cannot carry stream metadata."
            )
        if outcome not in {
            COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED,
            COMPUTER_EXECUTION_OUTCOME_CANCELLED,
            COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
        }:
            raise SequentialRunComputerExecutionValidationError(
                "provider outcome requires observed termination and streams."
            )
        return
    if (
        payload["termination_kind"] not in {"exit_code", "signal"}
        or type(payload["termination_kind"]) is not str
    ):
        raise SequentialRunComputerExecutionValidationError(
            "observed terminal requires a supported termination kind."
        )
    code = integer(
        "termination_code",
        payload["termination_code"],
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_TERMINATION_CODE,
    )
    if payload["termination_kind"] == "signal" and not 1 <= code <= (
        COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE
    ):
        raise SequentialRunComputerExecutionValidationError(
            "signal termination code is outside the shared response range."
        )
    integer(
        "stdout_retained_byte_count",
        payload["stdout_retained_byte_count"],
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    )
    integer(
        "stderr_retained_byte_count",
        payload["stderr_retained_byte_count"],
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    )
    if type(payload["stdout_complete"]) is not bool or type(payload["stderr_complete"]) is not bool:
        raise SequentialRunComputerExecutionValidationError(
            "stream completeness values must be Boolean."
        )
    if outcome == COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED:
        raise SequentialRunComputerExecutionValidationError(
            "launch_failed cannot carry observations."
        )
    if outcome == COMPUTER_EXECUTION_OUTCOME_COMPLETED and not (
        payload["stdout_complete"] and payload["stderr_complete"]
    ):
        raise SequentialRunComputerExecutionValidationError(
            "completed streams must both be complete."
        )
    if outcome == COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED and (
        payload["stdout_complete"] and payload["stderr_complete"]
    ):
        raise SequentialRunComputerExecutionValidationError(
            "output_limit_exceeded requires an incomplete stream."
        )


def _validate_termination_for_contract(
    terminal: Mapping[str, Any],
    *,
    contract_id: str,
) -> None:
    if not terminal["streams_present"]:
        return
    if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID:
        maximum = (
            COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE
            if terminal["termination_kind"] == "exit_code"
            else COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE
        )
        if terminal["termination_code"] > maximum:
            raise SequentialRunComputerExecutionValidationError(
                "terminal termination code exceeds the POSIX contract range."
            )
        return
    if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID:
        if terminal["termination_kind"] != "exit_code":
            raise SequentialRunComputerExecutionValidationError(
                "Windows terminal cannot report signal termination."
            )
        return
    raise SequentialRunComputerExecutionValidationError(
        "intent binding carries an unsupported computer contract."
    )


def _validate_components_against_delegation(
    *,
    delegation: SequentialRunDelegation,
    agent_binding_digest: str,
    binding: Mapping[str, Any],
    policy: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> None:
    scope = delegation.scope.payload
    if scope["command_origin"] == "local.cli" and (
        policy["presenter_id"],
        policy["approval_method"],
    ) != (
        SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    ):
        raise SequentialRunComputerExecutionValidationError(
            "local CLI delegation requires the controlling-TTY presenter."
        )
    lifetime_seconds = int(
        (_time(scope["expires_at"]) - _time(scope["consumed_at"])).total_seconds()
    )
    comparisons = (
        (sha256("agent_binding_digest", agent_binding_digest), scope["agent_binding_digest"]),
        (sequential_computer_binding_digest(binding), scope["computer_binding_digest"]),
        (binding["physical_resource_lock_id"], scope["physical_resource_lock_id"]),
        (binding["principal_digest"], scope["principal_digest"]),
        (sequential_run_computer_policy_digest(policy), scope["policy_digest"]),
        (sequential_run_computer_limits_digest(limits), scope["limits_digest"]),
        (policy["predicate_count"], scope["predicate_count"]),
        (policy["computer_allowance"], scope["allowance_total"]),
        (policy["delegation_lifetime_seconds"], lifetime_seconds),
        (policy["concurrency"], scope["concurrency"]),
        (policy["computer_output_flow_id"], scope["computer_output_flow_id"]),
    )
    if any(left != right for left, right in comparisons):
        raise SequentialRunComputerExecutionValidationError(
            "computer binding, policy, or limits do not match the delegation scope."
        )


def _validate_binding(value: Any) -> Mapping[str, Any]:
    try:
        return validate_sequential_computer_binding(value)
    except SequentialAgentSessionMetadataValidationError as exc:
        raise SequentialRunComputerExecutionValidationError(
            "sequential computer binding is invalid."
        ) from exc


def _revalidate_delegation(value: Any) -> SequentialRunDelegation:
    if type(value) is not SequentialRunDelegation:
        raise SequentialRunComputerExecutionValidationError(
            "delegation must be an exact SequentialRunDelegation."
        )
    try:
        snapshot = SequentialRunDelegation.from_payload(value.to_payload())
    except Exception as exc:
        raise SequentialRunComputerExecutionValidationError("delegation is invalid.") from exc
    if snapshot != value:
        raise SequentialRunComputerExecutionValidationError("delegation is invalid.")
    return value


def _revalidate_response(value: Any) -> ComputerExecutionResponse:
    if type(value) is not ComputerExecutionResponse:
        raise SequentialRunComputerExecutionValidationError(
            "response must be an exact ComputerExecutionResponse."
        )
    try:
        snapshot = ComputerExecutionResponse.from_payload(
            value.payload,
            contract_id=value.contract_id,
        )
    except ComputerExecutionContractValidationError as exc:
        raise SequentialRunComputerExecutionValidationError(
            "computer response is invalid."
        ) from exc
    if snapshot != value:
        raise SequentialRunComputerExecutionValidationError("computer response is invalid.")
    return value


def _revalidate_intent(value: Any) -> SequentialRunComputerExecutionIntent:
    if type(value) is not SequentialRunComputerExecutionIntent:
        raise SequentialRunComputerExecutionValidationError(
            "intent must be an exact SequentialRunComputerExecutionIntent."
        )
    snapshot = SequentialRunComputerExecutionIntent(value.payload)
    if snapshot != value:
        raise SequentialRunComputerExecutionValidationError("computer intent is invalid.")
    return value


def _revalidate_terminal(value: Any) -> SequentialRunComputerExecutionTerminal:
    if type(value) is not SequentialRunComputerExecutionTerminal:
        raise SequentialRunComputerExecutionValidationError(
            "terminal must be an exact SequentialRunComputerExecutionTerminal."
        )
    snapshot = SequentialRunComputerExecutionTerminal(value.payload)
    if snapshot != value:
        raise SequentialRunComputerExecutionValidationError("computer terminal is invalid.")
    return value


def _require_provider_outcome(value: Any) -> str:
    if type(value) is not str or value not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES:
        raise SequentialRunComputerExecutionValidationError("provider_outcome is unsupported.")
    return value


def _time(value: str) -> datetime:
    timestamp("timestamp", value)
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
