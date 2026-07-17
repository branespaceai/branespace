from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True, repr=False, slots=True)
class ModelEmbeddingInvocationResult:
    """Bounded public result with no route back to runtime authority objects."""

    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str | None
    vector_space_digest: str | None
    invocation_state: str
    invocation_reason: str
    response_envelope: Any | None = field(repr=False)
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None


@dataclass(frozen=True, repr=False, slots=True)
class ModelEmbeddingTracedInvocationResult:
    invocation_result: ModelEmbeddingInvocationResult = field(repr=False)
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None


@dataclass(frozen=True, slots=True)
class ModelEmbeddingAuthorityCommandResult:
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
    vector_space_schema_id: str
    vector_space_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    status: str
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False
