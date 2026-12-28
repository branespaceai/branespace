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
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.http.local_server import LocalHttpTestCase
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
)

TRACES = "/api/v1/capability-invocations/traces"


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
