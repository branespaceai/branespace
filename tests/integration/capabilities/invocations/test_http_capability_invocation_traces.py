from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.governance.capabilities.composition import (
    AppCapabilityInvocationTraceReader,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.capabilities.admission import event_ids
from tests.support.capabilities.invocation_traces import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.http.local_server import LocalHttpTestCase
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
    sqlite_storage_provider,
)

TRACES = "/api/v1/capability-invocations/traces"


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


def insert_malformed_trace_row(app_home: Path) -> tuple[int, str, str]:
    event_id = "malformed-trace-row"
    raw_payload_json = '{"token":"never-print-this"}'
    with closing(connect_database(database_path(app_home))) as connection:
        connection.execute(
            """
            INSERT INTO events (id, event_type, actor_id, source, payload_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                event_id,
                CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                CALLER_PLUGIN_ID,
                CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                raw_payload_json,
            ),
        )
        connection.commit()
        row = connection.execute(
            """
            SELECT sequence, id, created_at
            FROM events
            WHERE id = ?
            """,
            (event_id,),
        ).fetchone()
    if row is None:
        raise AssertionError("malformed trace row was not inserted")
    return row["sequence"], row["id"], row["created_at"]


def settle_non_trace_head_event(app_home: Path) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        SQLiteEventStore(connection).append(
            event_type="fixture.head.settled",
            actor_id=CALLER_PLUGIN_ID,
            source="fixture.head",
            payload={},
        )


class HttpCapabilityInvocationTraceSurfaceTests(LocalHttpTestCase):
    def trace_client(self, app_home: Path, storage_provider):
        """Compose the actual read surface without normal startup admission."""
        services = HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            capability_invocation_trace_reader=AppCapabilityInvocationTraceReader(
                app_home=app_home, storage_provider=storage_provider
            ),
        )
        return self.client(create_asgi_app(services=services))

    def test_app_server_reader_projects_trace_query_result(self) -> None:
        app_home = initialized_home(self.new_root())
        event = append_trace_event(app_home)

        result = AppCapabilityInvocationTraceReader(
            app_home=app_home,
            storage_provider=pinned_sqlite_provider(app_home),
        ).list_traces(after_sequence=0, limit=50)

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

    def test_trace_endpoint_returns_typed_trace_response(self) -> None:
        app_home = initialized_home(self.new_root())
        event = append_trace_event(app_home)

        response = self.trace_client(app_home, pinned_sqlite_provider(app_home)).get(TRACES)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "app_home": str(app_home),
                "database_error": None,
                "after_sequence": 0,
                "limit": 50,
                "returned_count": 1,
                "invalid_trace_count": 0,
                "traces": [
                    {
                        "sequence": event.sequence,
                        "event_id": event.id,
                        "actor_id": CALLER_PLUGIN_ID,
                        "source": CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                        "created_at": event.created_at,
                        "schema_version": 1,
                        "invocation_id": "invocation-1",
                        "command_name": "kernel.capability_invocations.invoke",
                        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                        "caller_plugin_id": CALLER_PLUGIN_ID,
                        "capability_name": CAPABILITY_NAME,
                        "requested_provider_id": None,
                        "selected_provider_id": PROVIDER_ID,
                        "selected_provider_plugin_id": PROVIDER_PLUGIN_ID,
                        "selected_capability_name": CAPABILITY_NAME,
                        "selected_risk_class": "low",
                        "invocation_state": "succeeded",
                        "invocation_reason": "provider handler returned a JSON object.",
                        "provider_error_type": None,
                        "provider_error_reason": None,
                        "response_error": None,
                        "payload_persisted": False,
                        "response_data_persisted": False,
                    }
                ],
                "invalid_traces": [],
            },
        )

    def test_trace_endpoint_reports_missing_database_without_creating_it(self) -> None:
        app_home = self.new_root() / ".branespace"

        response = self.trace_client(app_home, sqlite_storage_provider(app_home)).get(TRACES)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["database_error"], "selected Core event ledger could not be read."
        )
        self.assertEqual(response.json()["returned_count"], 0)
        self.assertEqual(response.json()["invalid_trace_count"], 0)
        self.assertEqual(response.json()["traces"], [])
        self.assertEqual(response.json()["invalid_traces"], [])
        self.assertFalse(database_path(app_home).exists())
        self.assertFalse(app_home.exists())

    def test_trace_endpoint_rejects_invalid_pagination_parameters(self) -> None:
        app_home = initialized_home(self.new_root())
        client = self.trace_client(app_home, pinned_sqlite_provider(app_home))

        self.assertEqual(client.get(TRACES, params={"after_sequence": -1}).status_code, 422)
        self.assertEqual(client.get(TRACES, params={"limit": 0}).status_code, 422)
        self.assertEqual(client.get(TRACES, params={"limit": 101}).status_code, 422)

    def test_trace_endpoint_reports_invalid_trace_payload_without_raw_payload(self) -> None:
        app_home = initialized_home(self.new_root())
        event = append_trace_event(
            app_home,
            payload_overrides={"unexpected_field": "never-print-this"},
        )

        response = self.trace_client(app_home, pinned_sqlite_provider(app_home)).get(TRACES)

        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["returned_count"], 1)
        self.assertEqual(body["invalid_trace_count"], 1)
        self.assertEqual(body["traces"], [])
        self.assertEqual(
            body["invalid_traces"],
            [
                {
                    "sequence": event.sequence,
                    "event_id": event.id,
                    "created_at": event.created_at,
                    "error": "trace payload fields do not match schema.",
                }
            ],
        )
        self.assertNotIn("never-print-this", repr(body))
        self.assertNotIn("raw_secret", repr(body))

    def test_trace_endpoint_reports_malformed_trace_row_without_raw_payload(self) -> None:
        app_home = initialized_home(self.new_root())
        storage = pinned_sqlite_provider(app_home)
        sequence, event_id, created_at = insert_malformed_trace_row(app_home)
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(app_home)
        client = self.trace_client(app_home, storage)
        corrupt_head = client.get(TRACES).json()
        self.assertEqual(
            corrupt_head["database_error"], "selected Core event ledger could not be read."
        )
        self.assertEqual(corrupt_head["returned_count"], 0)
        self.assertNotIn("never-print-this", repr(corrupt_head))
        self.assertNotIn("token", repr(corrupt_head))

        settle_non_trace_head_event(app_home)
        response = client.get(TRACES)

        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["returned_count"], 1)
        self.assertEqual(body["invalid_trace_count"], 1)
        self.assertEqual(body["traces"], [])
        self.assertEqual(body["invalid_traces"][0]["sequence"], sequence)
        self.assertEqual(body["invalid_traces"][0]["event_id"], event_id)
        self.assertEqual(body["invalid_traces"][0]["created_at"], created_at)
        self.assertIn(
            "payload must not contain raw secret values",
            body["invalid_traces"][0]["error"],
        )
        self.assertNotIn("never-print-this", repr(body))
        self.assertNotIn("token", repr(body))
        self.assertNotIn("Traceback", repr(body))

    def test_trace_endpoint_does_not_append_events(self) -> None:
        app_home = initialized_home(self.new_root())
        append_trace_event(app_home)
        before_event_ids = event_ids(app_home)

        response = self.trace_client(app_home, pinned_sqlite_provider(app_home)).get(TRACES)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(event_ids(app_home), before_event_ids)

    def test_trace_endpoint_ignores_plugin_source_root_query_parameter(self) -> None:
        app_home = initialized_home(self.new_root())
        event = append_trace_event(app_home)
        before_event_ids = event_ids(app_home)

        response = self.trace_client(app_home, pinned_sqlite_provider(app_home)).get(
            TRACES,
            params={"plugin_source_root": "plugins"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["returned_count"], 1)
        self.assertEqual(response.json()["traces"][0]["sequence"], event.sequence)
        self.assertNotIn("plugin_source_root", repr(response.json()))
        self.assertEqual(event_ids(app_home), before_event_ids)
