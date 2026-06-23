from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.capability_invocations import CapabilityProviderInvocationResult

TRACE_RECORDED_STATE = "recorded"
TRACE_SKIPPED_STATE = "skipped"
TRACE_FAILED_STATE = "failed"
TRACE_RECORDED_REASON = "trace event recorded."
TRACE_SKIPPED_REASON = "invocation was not trace-eligible."
TRACE_FAILED_REASON = "trace event could not be recorded."


@dataclass(frozen=True)
class CapabilityProviderTracedInvocationResult:
    invocation_result: CapabilityProviderInvocationResult
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None
