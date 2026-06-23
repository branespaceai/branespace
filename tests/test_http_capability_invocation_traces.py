from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient  # noqa: F401

from branespace.app.server.capability_invocation_traces import (
    AppCapabilityInvocationTraceReader,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN

CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"
PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"


def append_trace_event(
    app_home: Path,
    *,
    payload_overrides: dict[str, object] | None = None,
):
    payload = dict(
        capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            requested_provider_id=None,
            selected_provider_id=PROVIDER_ID,
            selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
            selected_capability_name=CAPABILITY_NAME,
            selected_risk_class="low",
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
    )
    if payload_overrides is not None:
        payload.update(payload_overrides)
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=CALLER_PLUGIN_ID,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=payload,
        )


class HttpCapabilityInvocationTraceSurfaceTests(unittest.TestCase):
    def test_app_server_reader_projects_trace_query_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            event = append_trace_event(app_home)

            result = AppCapabilityInvocationTraceReader(app_home=app_home).list_traces(
                after_sequence=0,
                limit=50,
            )

        self.assertEqual(result.app_home, str(app_home))
        self.assertEqual(result.database_error, None)
        self.assertEqual(result.after_sequence, 0)
        self.assertEqual(result.limit, 50)
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_trace_count, 0)
        self.assertEqual(result.invalid_traces, ())
        self.assertEqual(len(result.traces), 1)
        trace = result.traces[0]
        self.assertEqual(trace.sequence, event.sequence)
        self.assertEqual(trace.event_id, event.id)
        self.assertEqual(trace.actor_id, CALLER_PLUGIN_ID)
        self.assertEqual(trace.source, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
        self.assertEqual(trace.schema_version, 1)
        self.assertEqual(trace.invocation_id, "invocation-1")
        self.assertEqual(trace.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(trace.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(trace.capability_name, CAPABILITY_NAME)
        self.assertEqual(trace.selected_provider_id, PROVIDER_ID)
        self.assertEqual(trace.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(trace.payload_persisted, False)
        self.assertEqual(trace.response_data_persisted, False)
