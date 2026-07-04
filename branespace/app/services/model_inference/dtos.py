from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LocalModelInferenceInvocationResult:
    app_home: Path | None
    invocation_state: str
    invocation_reason: str
    command_name: str
    command_origin: str
    caller_plugin_id: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None
    text_outputs: tuple[str, ...]
