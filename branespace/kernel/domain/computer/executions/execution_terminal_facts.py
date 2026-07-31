from __future__ import annotations

from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    _TERMINAL_FIELDS,
    COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID,
    ComputerExecutionFactValidationError,
    ComputerExecutionIntentFact,
    ComputerExecutionTerminalFact,
    _closed_object,
    _new_terminal_fact,
    _require_bool,
    _require_false,
    _require_integer,
    _require_literal,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _revalidate_operation,
    _revalidate_response,
    _timestamp,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    _revalidate_intent_fact_structure,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionOperationState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE,
    COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE,
    COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    COMPUTER_EXECUTE_MAX_TERMINATION_CODE,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    COMPUTER_EXECUTION_OUTCOME_CANCELLED,
    COMPUTER_EXECUTION_OUTCOME_COMPLETED,
    COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
    COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED,
    COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED,
    COMPUTER_EXECUTION_PROVIDER_OUTCOMES,
    ComputerExecutionResponse,
)


def build_computer_execution_terminal_fact(
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
    response: ComputerExecutionResponse,
    recorded_at: str,
) -> ComputerExecutionTerminalFact:
    """Reduce one validated provider response to bounded durable metadata."""

    exact_intent = _revalidate_intent_fact_structure(intent)
    _require_uuid("intent_event_id", intent_event_id)
    exact_response = _revalidate_response(response)
    if exact_response.contract_id != exact_intent.binding.contract_id:
        raise ComputerExecutionFactValidationError(
            "provider response contract does not match the intent binding."
        )
    recorded = _require_timestamp("recorded_at", recorded_at)
    if recorded < _timestamp(exact_intent.recorded_at):
        raise ComputerExecutionFactValidationError(
            "terminal recorded_at must not precede intent recorded_at."
        )

    response_payload = exact_response.payload
    termination = response_payload.get("termination")
    stdout = response_payload.get("stdout")
    stderr = response_payload.get("stderr")
    streams_present = stdout is not None
    if streams_present:
        assert stderr is not None
        if stdout["byte_count"] > exact_intent.limits.stdout_bytes:
            raise ComputerExecutionFactValidationError(
                "provider stdout exceeds the sealed retained-byte limit."
            )
        if stderr["byte_count"] > exact_intent.limits.stderr_bytes:
            raise ComputerExecutionFactValidationError(
                "provider stderr exceeds the sealed retained-byte limit."
            )

    fact = _new_terminal_fact(
        schema_id=COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID,
        operation_id=exact_intent.operation_id,
        intent_event_id=intent_event_id,
        authority_id=exact_intent.authority_id,
        authority_digest=exact_intent.authority_digest,
        binding_digest=exact_intent.binding.digest,
        policy_digest=exact_intent.policy.digest,
        limits_digest=exact_intent.limits.digest,
        provider_outcome=exact_response.outcome,
        streams_present=streams_present,
        termination_kind=None if termination is None else termination["kind"],
        termination_code=None if termination is None else termination["code"],
        stdout_retained_byte_count=None if stdout is None else stdout["byte_count"],
        stdout_complete=None if stdout is None else stdout["complete"],
        stderr_retained_byte_count=None if stderr is None else stderr["byte_count"],
        stderr_complete=None if stderr is None else stderr["complete"],
        request_content_persisted=False,
        response_content_persisted=False,
        recorded_at=recorded_at,
    )
    _validate_terminal_fact(fact)
    validate_computer_execution_terminal_intent(
        fact,
        intent=exact_intent,
        intent_event_id=intent_event_id,
    )
    return fact


def parse_computer_execution_terminal_fact(
    value: object,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
) -> ComputerExecutionTerminalFact:
    """Parse a canonical terminal only with its exact intent/contract context."""

    payload = _closed_object(value, _TERMINAL_FIELDS, "computer execution terminal fact")
    fact = _new_terminal_fact(**{field: payload[field] for field in _TERMINAL_FIELDS})
    _validate_terminal_fact(fact)
    validate_computer_execution_terminal_intent(
        fact,
        intent=intent,
        intent_event_id=intent_event_id,
    )
    return fact


def revalidate_computer_execution_terminal_fact(
    value: object,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
) -> ComputerExecutionTerminalFact:
    if type(value) is not ComputerExecutionTerminalFact:
        raise ComputerExecutionFactValidationError(
            "terminal fact must be an exact ComputerExecutionTerminalFact."
        )
    parsed = parse_computer_execution_terminal_fact(
        value.payload,
        intent=intent,
        intent_event_id=intent_event_id,
    )
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution terminal fact is invalid.")
    return value


def _revalidate_terminal_fact_structure(
    value: object,
) -> ComputerExecutionTerminalFact:
    if type(value) is not ComputerExecutionTerminalFact:
        raise ComputerExecutionFactValidationError(
            "terminal fact must be an exact ComputerExecutionTerminalFact."
        )
    payload = _closed_object(
        value.payload,
        _TERMINAL_FIELDS,
        "computer execution terminal fact",
    )
    parsed = _new_terminal_fact(**{field: payload[field] for field in _TERMINAL_FIELDS})
    _validate_terminal_fact(parsed)
    if parsed != value:
        raise ComputerExecutionFactValidationError("computer execution terminal fact is invalid.")
    return value


def validate_computer_execution_terminal_intent(
    fact: ComputerExecutionTerminalFact,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
) -> None:
    """Prove one terminal is the exact metadata-only successor of one intent."""

    exact_fact = _revalidate_terminal_fact_structure(fact)
    exact_intent = _revalidate_intent_fact_structure(intent)
    _require_uuid("intent_event_id", intent_event_id)
    comparisons = (
        (exact_fact.operation_id, exact_intent.operation_id),
        (exact_fact.intent_event_id, intent_event_id),
        (exact_fact.authority_id, exact_intent.authority_id),
        (exact_fact.authority_digest, exact_intent.authority_digest),
        (exact_fact.binding_digest, exact_intent.binding.digest),
        (exact_fact.policy_digest, exact_intent.policy.digest),
        (exact_fact.limits_digest, exact_intent.limits.digest),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution terminal does not match its canonical intent."
        )
    if _timestamp(exact_fact.recorded_at) < _timestamp(exact_intent.recorded_at):
        raise ComputerExecutionFactValidationError(
            "computer execution terminal precedes its intent."
        )
    if exact_fact.stdout_retained_byte_count is not None and (
        exact_fact.stdout_retained_byte_count > exact_intent.limits.stdout_bytes
    ):
        raise ComputerExecutionFactValidationError(
            "terminal stdout count exceeds the sealed intent limit."
        )
    if exact_fact.stderr_retained_byte_count is not None and (
        exact_fact.stderr_retained_byte_count > exact_intent.limits.stderr_bytes
    ):
        raise ComputerExecutionFactValidationError(
            "terminal stderr count exceeds the sealed intent limit."
        )
    _validate_termination_for_contract(
        exact_fact,
        contract_id=exact_intent.binding.contract_id,
    )


def validate_computer_execution_terminal_operation(
    fact: ComputerExecutionTerminalFact,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
    operation: ComputerExecutionOperationRecord,
    terminal_event_id: str,
) -> None:
    """Cross-check a terminal-recorded projection against its canonical fact."""

    exact_fact = revalidate_computer_execution_terminal_fact(
        fact,
        intent=intent,
        intent_event_id=intent_event_id,
    )
    exact_operation = _revalidate_operation(operation)
    _require_uuid("terminal_event_id", terminal_event_id)
    if exact_operation.state is not ComputerExecutionOperationState.TERMINAL_RECORDED:
        raise ComputerExecutionFactValidationError(
            "terminal fact requires a terminal-recorded operation."
        )
    comparisons = (
        (exact_fact.operation_id, exact_operation.operation_id),
        (exact_fact.intent_event_id, exact_operation.intent_event_id),
        (terminal_event_id, exact_operation.terminal_event_id),
        (exact_fact.authority_id, exact_operation.authority_id),
        (exact_fact.authority_digest, exact_operation.authority_digest),
        (exact_fact.binding_digest, exact_operation.binding_digest),
        (exact_fact.policy_digest, exact_operation.policy_digest),
        (exact_fact.limits_digest, exact_operation.limits_digest),
        (exact_fact.provider_outcome, exact_operation.provider_outcome),
        (exact_fact.recorded_at, exact_operation.updated_at),
    )
    if any(left != right for left, right in comparisons):
        raise ComputerExecutionFactValidationError(
            "computer execution operation does not match its canonical terminal fact."
        )


def _validate_terminal_fact(fact: ComputerExecutionTerminalFact) -> None:
    _require_literal("schema_id", fact.schema_id, COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID)
    _require_uuid("operation_id", fact.operation_id)
    _require_uuid("intent_event_id", fact.intent_event_id)
    _require_uuid("authority_id", fact.authority_id)
    for field_name in (
        "authority_digest",
        "binding_digest",
        "policy_digest",
        "limits_digest",
    ):
        _require_sha256(field_name, getattr(fact, field_name))
    if type(fact.provider_outcome) is not str or (
        fact.provider_outcome not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES
    ):
        raise ComputerExecutionFactValidationError("provider_outcome is unsupported.")
    _require_bool("streams_present", fact.streams_present)
    _require_false("request_content_persisted", fact.request_content_persisted)
    _require_false("response_content_persisted", fact.response_content_persisted)
    _require_timestamp("recorded_at", fact.recorded_at)

    stream_values = (
        fact.stdout_retained_byte_count,
        fact.stdout_complete,
        fact.stderr_retained_byte_count,
        fact.stderr_complete,
    )
    if not fact.streams_present:
        if fact.termination_kind is not None or fact.termination_code is not None:
            raise ComputerExecutionFactValidationError(
                "a streamless terminal fact cannot carry termination metadata."
            )
        if any(value is not None for value in stream_values):
            raise ComputerExecutionFactValidationError(
                "a streamless terminal fact cannot carry stream metadata."
            )
        if fact.provider_outcome not in {
            COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED,
            COMPUTER_EXECUTION_OUTCOME_CANCELLED,
            COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
        }:
            raise ComputerExecutionFactValidationError(
                "provider outcome requires observed termination and streams."
            )
        return

    if type(fact.termination_kind) is not str or fact.termination_kind not in {
        "exit_code",
        "signal",
    }:
        raise ComputerExecutionFactValidationError(
            "observed terminal facts require a supported termination kind."
        )
    code = _require_integer(
        "termination_code",
        fact.termination_code,
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_TERMINATION_CODE,
    )
    if fact.termination_kind == "signal" and code == 0:
        raise ComputerExecutionFactValidationError("signal termination code must be positive.")
    if fact.termination_kind == "signal" and code > COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE:
        raise ComputerExecutionFactValidationError(
            "signal termination code exceeds the shared response contract range."
        )
    _require_integer(
        "stdout_retained_byte_count",
        fact.stdout_retained_byte_count,
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    )
    _require_bool("stdout_complete", fact.stdout_complete)
    _require_integer(
        "stderr_retained_byte_count",
        fact.stderr_retained_byte_count,
        minimum=0,
        maximum=COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    )
    _require_bool("stderr_complete", fact.stderr_complete)

    if fact.provider_outcome == COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED:
        raise ComputerExecutionFactValidationError(
            "launch_failed terminal facts cannot carry observations."
        )
    if fact.provider_outcome == COMPUTER_EXECUTION_OUTCOME_COMPLETED and not (
        fact.stdout_complete and fact.stderr_complete
    ):
        raise ComputerExecutionFactValidationError(
            "completed terminal fact streams must both be complete."
        )
    if fact.provider_outcome == COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED and (
        fact.stdout_complete and fact.stderr_complete
    ):
        raise ComputerExecutionFactValidationError(
            "output_limit_exceeded requires at least one incomplete stream."
        )


def _validate_termination_for_contract(
    fact: ComputerExecutionTerminalFact,
    *,
    contract_id: str,
) -> None:
    if not fact.streams_present:
        return
    assert fact.termination_kind is not None
    assert fact.termination_code is not None
    if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID:
        maximum = (
            COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE
            if fact.termination_kind == "exit_code"
            else COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE
        )
        if fact.termination_code > maximum:
            raise ComputerExecutionFactValidationError(
                "terminal termination code exceeds the POSIX contract range."
            )
        return
    if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID:
        if fact.termination_kind != "exit_code":
            raise ComputerExecutionFactValidationError(
                "Windows terminal facts cannot report signal termination."
            )
        return
    raise ComputerExecutionFactValidationError(
        "intent binding carries an unsupported computer execution contract."
    )
