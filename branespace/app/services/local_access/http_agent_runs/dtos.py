from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class LocalHttpAgentRunResult:
    command_name: str
    command_origin: str
    initiator_kind: str
    initiator_id: str
    capability_name: str
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_model_id: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    invocation_state: str | None
    invocation_reason: str | None
    agent_run_invocation_id: str | None
    job_id: str | None
    run_id: str | None
    move_id: str | None
    child_model_invocation_id: str | None
    response_payload: Mapping[str, Any] | None
    trace_event_id: str | None
    trace_event_sequence: int | None
    model_invocation_terminal_event_id: str | None = None
    model_input_message_ids: tuple[str, ...] = ()
