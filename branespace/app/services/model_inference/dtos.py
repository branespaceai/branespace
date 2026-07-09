from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class BoundModelInferenceInvocationResult:
    invocation_state: str
    invocation_reason: str
    response_envelope: Any | None
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None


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


@dataclass(frozen=True)
class ModelInferenceAuthorityCommandResult:
    app_home: Path
    operation: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    model_id: str
    data_egress_class: str
    connection_type_id: str | None
    authority_scope_schema_id: str
    authority_scope_digest: str
    status: str
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False
