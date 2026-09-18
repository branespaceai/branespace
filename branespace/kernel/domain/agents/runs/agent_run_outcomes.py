from __future__ import annotations

from collections.abc import (
    Iterable,
    Mapping,
)
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_facts import (
    validate_agent_run_failure_reason_code,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_BOUND_MODEL_ATTEMPT_STATES,
    AGENT_RUN_FAILURE_REASON_CODES,
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
    AGENT_RUN_OUTCOME_UNKNOWN,
    AgentRunContractValidationError,
)


@dataclass(frozen=True, slots=True)
class AgentRunHandlerOutcome:
    state: str
    failure_reason: str | None = None

    def __post_init__(self) -> None:
        if self.state not in {"succeeded", "failed", AGENT_RUN_OUTCOME_UNKNOWN}:
            raise AgentRunContractValidationError("handler outcome state is unsupported.")
        if self.state == "failed":
            validate_agent_run_failure_reason_code(self.failure_reason)
        elif self.failure_reason is not None:
            raise AgentRunContractValidationError(
                "non-failed handler outcomes cannot have a failure reason."
            )


@dataclass(frozen=True, slots=True)
class AgentRunFailureTerminalShape:
    include_relation: bool
    include_trace: bool

    def __post_init__(self) -> None:
        if type(self.include_relation) is not bool or type(self.include_trace) is not bool:
            raise AgentRunContractValidationError("failure shape flags must be booleans.")
        if self.include_relation and not self.include_trace:
            raise AgentRunContractValidationError(
                "a failure relation requires the outer failure trace."
            )


class AgentRunTerminalWriteStage(StrEnum):
    PROVENANCE = "provenance"
    RELATION = "relation"
    TRACE = "trace"
    CLOSURE = "closure"
    TERMINALIZATION = "terminalization"


def classify_agent_run_handler_outcome(
    *,
    cardinality_violated: bool,
    attempt_state: Any,
    provider_failed: bool,
    provider_result_valid: bool,
) -> AgentRunHandlerOutcome:
    for field_name, value in (
        ("cardinality_violated", cardinality_violated),
        ("provider_failed", provider_failed),
        ("provider_result_valid", provider_result_valid),
    ):
        if type(value) is not bool:
            raise AgentRunContractValidationError(f"{field_name} must be a boolean.")

    if attempt_state is not None and (
        not isinstance(attempt_state, str)
        or attempt_state not in AGENT_RUN_BOUND_MODEL_ATTEMPT_STATES
    ):
        raise AgentRunContractValidationError(AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON)
    if attempt_state == AGENT_RUN_OUTCOME_UNKNOWN:
        return AgentRunHandlerOutcome(state=AGENT_RUN_OUTCOME_UNKNOWN)
    if cardinality_violated:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason="bound_model_cardinality_violated",
        )
    if attempt_state is None:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason=(
                "agent_provider_failed" if provider_failed else "bound_model_not_attempted"
            ),
        )
    attempt_failures = {
        "authority_denied": "bound_model_authority_denied",
        "request_invalid": "bound_model_request_invalid",
        "unavailable": "bound_model_unavailable",
        "provenance_invalid": "bound_model_provenance_invalid",
        "response_invalid": "bound_model_response_invalid",
        "failed": "bound_model_failed",
    }
    if attempt_state in attempt_failures:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason=attempt_failures[attempt_state],
        )
    if provider_failed:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason="agent_provider_failed",
        )
    if not provider_result_valid:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason="agent_provider_result_invalid",
        )
    return AgentRunHandlerOutcome(state="succeeded")


def classify_agent_run_success_terminal_write_failure(
    stage: AgentRunTerminalWriteStage,
) -> str:
    if stage is AgentRunTerminalWriteStage.PROVENANCE:
        return "agent_terminal_provenance_failed"
    if stage is AgentRunTerminalWriteStage.TERMINALIZATION:
        return "agent_terminalization_failed"
    raise AgentRunContractValidationError("success terminal failure stage is unsupported.")


def agent_run_failure_terminal_stage_allows_degraded_retry(
    stage: AgentRunTerminalWriteStage,
) -> bool:
    if not isinstance(stage, AgentRunTerminalWriteStage):
        raise AgentRunContractValidationError("terminal write stage is unsupported.")
    return stage in {
        AgentRunTerminalWriteStage.RELATION,
        AgentRunTerminalWriteStage.TRACE,
    }


def agent_run_failure_terminal_shapes(
    *,
    relation_eligible: bool,
) -> tuple[AgentRunFailureTerminalShape, ...]:
    if type(relation_eligible) is not bool:
        raise AgentRunContractValidationError("relation_eligible must be a boolean.")
    relation_shape = (
        (AgentRunFailureTerminalShape(include_relation=True, include_trace=True),)
        if relation_eligible
        else ()
    )
    return (
        *relation_shape,
        AgentRunFailureTerminalShape(include_relation=False, include_trace=True),
        AgentRunFailureTerminalShape(include_relation=False, include_trace=False),
    )


def select_agent_run_failure_reason(
    active_predicates: Mapping[str, bool] | Iterable[str],
) -> str:
    if isinstance(active_predicates, Mapping):
        unknown = set(active_predicates) - AGENT_RUN_FAILURE_REASON_CODES
        if unknown:
            raise AgentRunContractValidationError("failure predicates contain unknown codes.")
        for value in active_predicates.values():
            if type(value) is not bool:
                raise AgentRunContractValidationError("failure predicate values must be booleans.")
        active_codes = {code for code, active in active_predicates.items() if active}
    else:
        if isinstance(active_predicates, str | bytes | bytearray):
            raise AgentRunContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            )
        try:
            active_codes = set(active_predicates)
        except TypeError as exc:
            raise AgentRunContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            ) from exc
        if not all(isinstance(code, str) for code in active_codes):
            raise AgentRunContractValidationError("failure predicate codes must be strings.")
        if active_codes - AGENT_RUN_FAILURE_REASON_CODES:
            raise AgentRunContractValidationError("failure predicates contain unknown codes.")
    for reason in AGENT_RUN_FAILURE_REASON_PRECEDENCE:
        if reason in active_codes:
            return reason
    raise AgentRunContractValidationError("at least one failure predicate must be active.")
