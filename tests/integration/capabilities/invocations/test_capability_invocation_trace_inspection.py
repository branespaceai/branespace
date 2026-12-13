from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.capabilities.invocation_traces import (
    TRACE_RECORDED_STATE,
    invoke_capability_provider_with_trace,
    list_capability_invocation_traces,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import EventReadResult, SQLiteEventStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.support.capabilities.admission import (
    PLUGIN_SOURCE_ROOT,
    event_types,
)
from tests.support.capabilities.invocation import (
    FAILING_CALLER_PLUGIN_ID,
    FAILING_CAPABILITY_NAME,
    FAILING_PROVIDER_PLUGIN_ID,
    HOSTILE_RETURN_CALLER_PLUGIN_ID,
    HOSTILE_RETURN_CAPABILITY_NAME,
    HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
    write_failing_caller_fixture,
    write_failing_provider_fixture,
    write_hostile_return_caller_fixture,
    write_hostile_return_provider_fixture,
)
from tests.support.capabilities.invocation_traces import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
    sqlite_storage_provider,
)


class CapabilityInvocationTraceInspectionTests(unittest.TestCase):
    def test_missing_database_returns_diagnostic_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = (Path(tmpdir) / ".branespace").resolve()

            result = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            )

            self.assertEqual(result.app_home, app_home)
            self.assertIsNotNone(result.database_error)
            self.assertEqual(result.returned_count, 0)
            self.assertEqual(result.invalid_trace_count, 0)
            self.assertEqual(result.traces, ())
            self.assertEqual(result.invalid_traces, ())
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())

    def test_unreadable_database_returns_database_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            db_path = database_path(app_home)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            db_path.write_text("not a sqlite database", encoding="utf-8")

            result = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            )

        self.assertEqual(result.app_home, app_home)
        self.assertIsNotNone(result.database_error)
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.invalid_trace_count, 0)
        self.assertEqual(result.traces, ())
        self.assertEqual(result.invalid_traces, ())

    def test_invalid_pagination_arguments_raise_value_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "after_sequence must be non-negative"):
            list_capability_invocation_traces(
                storage_provider=object(), home=None, after_sequence=-1
            )
        with self.assertRaisesRegex(ValueError, "limit must be between 1 and 100"):
            list_capability_invocation_traces(storage_provider=object(), home=None, limit=0)
        with self.assertRaisesRegex(ValueError, "limit must be between 1 and 100"):
            list_capability_invocation_traces(storage_provider=object(), home=None, limit=101)

    def test_successful_invocation_trace_inspection_returns_typed_metadata_only_entry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            invocation = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"message": "secret payload should stay out"},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            result = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

        self.assertEqual(invocation.trace_state, TRACE_RECORDED_STATE)
        self.assertEqual(result.database_error, None)
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_trace_count, 0)
        self.assertEqual(len(result.traces), 1)
        trace = result.traces[0]
        self.assertEqual(trace.sequence, invocation.trace_event_sequence)
        self.assertEqual(trace.event_id, invocation.trace_event_id)
        self.assertEqual(trace.actor_id, CALLER_PLUGIN_ID)
        self.assertEqual(trace.source, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
        self.assertEqual(trace.schema_version, CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION)
        self.assertEqual(trace.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(trace.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(trace.capability_name, CAPABILITY_NAME)
        self.assertEqual(trace.selected_provider_id, PROVIDER_ID)
        self.assertEqual(trace.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(trace.selected_capability_name, CAPABILITY_NAME)
        self.assertEqual(trace.selected_risk_class, "low")
        self.assertEqual(trace.invocation_state, "succeeded")
        self.assertFalse(trace.payload_persisted)
        self.assertFalse(trace.response_data_persisted)
        self.assertNotIn("secret payload should stay out", repr(result))
        self.assertNotIn("provider_probe", trace.command_name)

    def test_provider_failure_trace_inspection_keeps_exception_message_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(plugin_source_root)
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                FAILING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                FAILING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            result = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

        self.assertEqual(result.traces[0].invocation_state, "provider_failed")
        self.assertEqual(result.traces[0].provider_error_type, "ProviderError")
        self.assertNotIn("provider exploded", repr(result))
        self.assertNotIn("secret-token-123", repr(result))

    def test_response_invalid_trace_inspection_keeps_hostile_response_data_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_hostile_return_provider_fixture(plugin_source_root)
            write_hostile_return_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                HOSTILE_RETURN_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
                capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            result = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

        self.assertEqual(result.traces[0].invocation_state, "response_invalid")
        self.assertNotIn("HOSTILE", repr(result))
        self.assertNotIn("secret-token-123", repr(result))

    def test_trace_inspection_applies_after_sequence_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            first = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"n": 1},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"n": 2},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"n": 3},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            result = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                after_sequence=first.trace_event_sequence or 0,
                limit=1,
            )

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(len(result.traces), 1)
        self.assertGreater(result.traces[0].sequence, first.trace_event_sequence or 0)

    def test_invalid_trace_payload_reports_bounded_diagnostic_without_raw_payload(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                invalid_event = SQLiteEventStore(connection).append(
                    event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    actor_id=CALLER_PLUGIN_ID,
                    source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                    payload={
                        "schema_version": 1,
                        "unexpected_field": "never-print-this",
                    },
                )

            result = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_trace_count, 1)
        self.assertEqual(result.traces, ())
        self.assertEqual(result.invalid_traces[0].sequence, invalid_event.sequence)
        self.assertEqual(result.invalid_traces[0].event_id, invalid_event.id)
        self.assertIn(
            "trace payload fields do not match schema",
            result.invalid_traces[0].error,
        )
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("raw_secret", repr(result))

    def test_trace_reader_rejects_event_actor_that_does_not_match_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            payload = capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=PROVIDER_ID,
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
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    actor_id="different.actor",
                    source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                    payload=payload,
                )

            result = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

        self.assertEqual(result.traces, ())
        self.assertEqual(result.invalid_trace_count, 1)
        self.assertEqual(
            result.invalid_traces[0].error,
            "trace event actor does not match caller identity.",
        )

    def test_row_level_invalid_trace_event_reports_diagnostic_without_raw_payload(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            storage = pinned_sqlite_provider(app_home)
            event_id = "row-level-invalid-trace-event"
            raw_payload_json = (
                '{"token":"never-print-this","response":"provider-response-should-not-print"}'
            )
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
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (event_id,),
                ).fetchone()

            with self.assertRaises(CoreStorageUnavailable):
                select_core_storage(app_home)
            corrupt_head = list_capability_invocation_traces(
                storage_provider=storage, home=app_home
            )
            self.assertEqual(
                corrupt_head.database_error, "selected Core event ledger could not be read."
            )
            self.assertEqual(corrupt_head.returned_count, 0)
            self.assertNotIn("never-print-this", repr(corrupt_head))
            self.assertNotIn("token", repr(corrupt_head))

            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type="fixture.head.settled",
                    actor_id=CALLER_PLUGIN_ID,
                    source="fixture.head",
                    payload={},
                )

            result = list_capability_invocation_traces(storage_provider=storage, home=app_home)

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_trace_count, 1)
        self.assertEqual(result.traces, ())
        self.assertEqual(len(result.invalid_traces), 1)
        invalid_trace = result.invalid_traces[0]
        self.assertEqual(invalid_trace.sequence, row["sequence"])
        self.assertEqual(invalid_trace.event_id, event_id)
        self.assertEqual(invalid_trace.created_at, row["created_at"])
        self.assertIn("payload must not contain raw secret values", invalid_trace.error)
        self.assertLessEqual(len(invalid_trace.error), 200)
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("provider-response-should-not-print", repr(result))
        self.assertNotIn("token", repr(result))
        self.assertNotIn(raw_payload_json, repr(result))

    def test_trace_source_mismatch_reports_bounded_invalid_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                invalid_event = SQLiteEventStore(connection).append(
                    event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    actor_id=CALLER_PLUGIN_ID,
                    source="kernel.unexpected.source",
                    payload=capability_invocation_trace_payload(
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
                    ),
                )

            result = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_trace_count, 1)
        self.assertEqual(result.traces, ())
        self.assertEqual(result.invalid_traces[0].sequence, invalid_event.sequence)
        self.assertEqual(result.invalid_traces[0].event_id, invalid_event.id)
        self.assertIn("trace event source does not match", result.invalid_traces[0].error)

    def test_trace_event_type_mismatch_reports_bounded_invalid_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            event = Event(
                sequence=1,
                id="event-1",
                event_type="kernel.unexpected.event",
                actor_id=CALLER_PLUGIN_ID,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload=capability_invocation_trace_payload(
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
                ),
                created_at="2026-06-23T00:00:00Z",
            )

            with patch(
                "branespace.data_layer.sqlite.substrate.events.store."
                "SQLiteEventStore.read_results_after",
                return_value=(
                    EventReadResult(
                        sequence=event.sequence,
                        event_id=event.id,
                        event_type=event.event_type,
                        created_at=event.created_at,
                        event=event,
                        error=None,
                    ),
                ),
            ):
                result = list_capability_invocation_traces(
                    storage_provider=pinned_sqlite_provider(app_home), home=app_home
                )

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_trace_count, 1)
        self.assertEqual(result.traces, ())
        self.assertEqual(result.invalid_traces[0].event_id, "event-1")
        self.assertIn("event type does not match", result.invalid_traces[0].error)

    def test_trace_conversion_programming_errors_are_not_invalid_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    actor_id=CALLER_PLUGIN_ID,
                    source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                    payload=capability_invocation_trace_payload(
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
                    ),
                )

            with (
                patch(
                    "branespace.app.services.governance.capabilities.invocation_traces.queries."
                    "parse_capability_invocation_trace_payload_union",
                    side_effect=RuntimeError("programming failure should not be diagnostic"),
                ),
                self.assertRaisesRegex(RuntimeError, "programming failure"),
            ):
                list_capability_invocation_traces(
                    storage_provider=pinned_sqlite_provider(app_home), home=app_home
                )

    def test_trace_inspection_does_not_append_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            before_event_types = event_types(app_home)

            list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

            self.assertEqual(event_types(app_home), before_event_types)
