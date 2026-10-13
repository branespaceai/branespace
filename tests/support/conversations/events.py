from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    model_invocation_terminal_payload,
)


def append_model_invocation_event(app_home: Path, *, terminal_state: str):
    return append_event(
        app_home,
        event_type=f"kernel.model.invocation.{terminal_state}",
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=model_terminal_payload(terminal_state=terminal_state),
    )


def model_terminal_payload(*, terminal_state: str, invocation_id: str = "model-invocation-1"):
    return model_invocation_terminal_payload(
        invocation_id=invocation_id,
        caller_plugin_id="ai.branespace.fixture.caller",
        capability_name="model.infer",
        selected_provider_id="ai.branespace.fixture.model.default",
        selected_provider_plugin_id="ai.branespace.fixture.model",
        selected_model_id="deterministic.echo",
        request_schema_id=MODEL_INFER_REQUEST_SCHEMA_ID,
        response_schema_id=MODEL_INFER_RESPONSE_SCHEMA_ID,
        provider_class="local",
        data_egress_class="local",
        connection_type_id=None,
        authority_scope_schema_id="model.infer.authority_scope.v1",
        authority_scope_digest=(
            "sha256:1111111111111111111111111111111111111111111111111111111111111111"
        ),
        terminal_state=terminal_state,
        terminal_reason=f"{terminal_state}.for_test",
        provider_error_type="provider_failed" if terminal_state == "failed" else None,
        provider_error_reason="provider_failed" if terminal_state == "failed" else None,
        response_error=None,
        usage_summary={},
        provider_trace_summary={},
        payload_persisted=False,
        response_data_persisted=False,
    )


def append_capability_trace_event(app_home: Path):
    return append_event(
        app_home,
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        payload=capability_trace_payload(),
    )


def capability_trace_payload() -> Mapping[str, object]:
    return capability_invocation_trace_payload(
        invocation_id="capability-invocation-1",
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id="ai.branespace.fixture.caller",
        capability_name="fixture.search",
        requested_provider_id="fixture.search.default",
        selected_provider_id="fixture.search.default",
        selected_provider_plugin_id="ai.branespace.fixture.search",
        selected_capability_name="fixture.search",
        selected_risk_class="low",
        invocation_state="succeeded",
        invocation_reason="provider handler returned a JSON object.",
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def append_event(
    app_home: Path,
    *,
    event_type: str,
    payload: Mapping[str, object],
    source: str | None = None,
):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id="test",
            source=(
                source
                if source is not None
                else (
                    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
                    if event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                    else "test"
                )
            ),
            payload=dict(payload),
        )
