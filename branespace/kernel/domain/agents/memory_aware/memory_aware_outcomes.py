from __future__ import annotations

from collections.abc import (
    Iterable,
    Mapping,
)
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES,
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE,
    AgentRunMemoryAwareContractValidationError,
)


def validate_agent_run_memory_aware_failure_reason_code(value: Any) -> str:
    if type(value) is not str or value not in AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES:
        raise AgentRunMemoryAwareContractValidationError("failure_reason_code is unsupported.")
    return value


def select_agent_run_memory_aware_failure_reason(
    active_predicates: Mapping[str, bool] | Iterable[str],
) -> str:
    """Select one exact Memory-aware failure code in durable precedence order."""

    if isinstance(active_predicates, Mapping):
        unknown = set(active_predicates) - AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES
        if unknown:
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates contain unknown codes."
            )
        for value in active_predicates.values():
            if type(value) is not bool:
                raise AgentRunMemoryAwareContractValidationError(
                    "failure predicate values must be booleans."
                )
        active_codes = {code for code, active in active_predicates.items() if active}
    else:
        if isinstance(active_predicates, str | bytes | bytearray):
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            )
        try:
            active_codes = set(active_predicates)
        except TypeError as exc:
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            ) from exc
        if not all(isinstance(code, str) for code in active_codes):
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicate codes must be strings."
            )
        if active_codes - AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES:
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates contain unknown codes."
            )
    for reason in AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE:
        if reason in active_codes:
            return reason
    raise AgentRunMemoryAwareContractValidationError(
        "at least one failure predicate must be active."
    )
