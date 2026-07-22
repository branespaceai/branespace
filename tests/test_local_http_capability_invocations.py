from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.capability_invocation_preflights import (
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
)
from branespace.app.services.command_idempotency import CommandIdempotencyCommandError
from branespace.app.services.local_http_capability_invocations import (
    invoke_capability_from_local_http,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_PLUGIN_ID,
    grant_and_revoke_permission_gate,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_capability_invocations import (
    FAILING_CALLER_PLUGIN_ID,
    FAILING_CAPABILITY_NAME,
    FAILING_PROVIDER_PLUGIN_ID,
    write_failing_caller_fixture,
    write_failing_provider_fixture,
)

NOW = datetime(2026, 6, 24, 10, 0, 0, tzinfo=UTC)
NOW_TEXT = "2026-06-24T10:00:00Z"
EXPIRES_AT_TEXT = "2026-06-25T10:00:00Z"


def fixed_clock() -> datetime:
    return NOW


def assert_no_permission_prompt_events(
    test_case: unittest.TestCase,
    event_type_values: tuple[str, ...],
) -> None:
    prompt_events = tuple(
        event_type
        for event_type in event_type_values
        if (
            "permission_prompt" in event_type
            or "permission.prompt" in event_type
            or "permission.recovery" in event_type
        )
    )
    test_case.assertEqual(prompt_events, ())


class LocalHttpCapabilityInvocationTests(unittest.TestCase):
    def test_model_infer_is_denied_before_preparation_or_storage_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with patch(
                "branespace.app.services.local_http_capability_invocations.commands."
                "prepare_local_http_capability_provider_invocation"
            ) as prepare:
                result = invoke_capability_from_local_http(
                    home=app_home,
                    authority_scope=f"app_home:{app_home}",
                    idempotency_key="request-1",
                    caller_plugin_id="fixture.model.caller",
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    provider_id="fixture.model.provider",
                    payload={"secret": "must-not-be-processed"},
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    clock=fixed_clock,
                )

            self.assertEqual(result.result_state, "command_denied")
            self.assertEqual(
                result.result_reason,
                LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            )
            self.assertIsNone(result.idempotency_state)
            self.assertIsNone(result.invocation_state)
            self.assertIsNone(result.trace_event_id)
            prepare.assert_not_called()
            self.assertFalse(app_home.exists())

    def test_ready_first_attempt_invokes_once_traces_and_completes_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = invoke_capability_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="request-1",
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                payload={"client": "http"},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                clock=fixed_clock,
            )

            self.assertEqual(result.result_state, "completed")
            self.assertEqual(result.idempotency_state, "reserved")
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(result.command_origin, "local.http")
            self.assertIsNotNone(result.response_envelope)
            self.assertEqual(result.response_envelope.data["probe"], "system.provider_probe")

            trace_events = capability_invocation_trace_events(app_home)
            self.assertEqual(len(trace_events), 1)
            self.assertEqual(trace_events[0].payload["command_origin"], "local.http")

            rows = command_idempotency_rows(app_home)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], "completed")
            self.assertEqual(rows[0]["created_at"], NOW_TEXT)
            self.assertEqual(rows[0]["expires_at"], EXPIRES_AT_TEXT)

    def test_stale_completion_never_returns_the_provider_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            with (
                patch(
                    "branespace.app.services.local_http_capability_invocations.commands."
                    "complete_command_idempotency",
                    side_effect=CommandIdempotencyCommandError("stale reservation"),
                ),
                self.assertRaisesRegex(CommandIdempotencyCommandError, "stale reservation"),
            ):
                invoke_capability_from_local_http(
                    home=app_home,
                    authority_scope=f"app_home:{app_home}",
                    idempotency_key="request-1",
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    payload={"client": "http"},
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    clock=fixed_clock,
                )

            rows = command_idempotency_rows(app_home)
            self.assertEqual(rows[0]["state"], "in_progress")
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 1)

    def test_permission_gate_denies_before_grant_without_idempotency_or_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)

            result = invoke_capability_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="request-1",
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                provider_id=PERMISSION_GATE_PROVIDER_ID,
                payload={"client_secret": "deny-secret-123"},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                clock=fixed_clock,
            )

            self.assertEqual(result.result_state, "admission_denied")
            self.assertEqual(
                result.result_reason,
                "risk class high requires an explicit grant.",
            )
            self.assertIsNone(result.idempotency_state)
            self.assertIsNone(result.trace_state)
            self.assertNotIn("deny-secret-123", repr(result))
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            assert_no_permission_prompt_events(self, after_event_types)

    def test_permission_gate_after_revoke_denies_without_idempotency_or_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)

            result = invoke_capability_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="request-1",
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                provider_id=PERMISSION_GATE_PROVIDER_ID,
                payload={"client_secret": "revoked-secret-123"},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                clock=fixed_clock,
            )

            self.assertEqual(result.result_state, "admission_denied")
            self.assertEqual(result.result_reason, "risk class high requires an explicit grant.")
            self.assertIsNone(result.idempotency_state)
            self.assertIsNone(result.trace_state)
            self.assertIsNone(result.request_envelope)
            self.assertEqual(result.requested_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertNotIn("revoked-secret-123", repr(result))
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            assert_no_permission_prompt_events(self, after_event_types)

    def test_permission_gate_after_cli_grant_completes_idempotency_and_traces(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = invoke_capability_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="request-1",
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                provider_id=PERMISSION_GATE_PROVIDER_ID,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                clock=fixed_clock,
            )

            self.assertEqual(result.result_state, "completed")
            self.assertEqual(result.idempotency_state, "reserved")
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(result.command_origin, "local.http")
            self.assertIsNotNone(result.request_envelope)
            self.assertEqual(result.request_envelope.selected_risk_class, "high")
            self.assertIsNotNone(result.response_envelope)
            self.assertEqual(
                result.response_envelope.data["probe"],
                "system.permission_gate_probe",
            )
            self.assertEqual(result.response_envelope.data["permission_gate"], "granted")

            rows = command_idempotency_rows(app_home)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], "completed")

            trace_events = capability_invocation_trace_events(app_home)
            self.assertEqual(len(trace_events), 1)
            self.assertEqual(trace_events[0].payload["command_origin"], "local.http")
            self.assertEqual(trace_events[0].payload["selected_risk_class"], "high")

    def test_duplicate_completed_returns_metadata_without_response_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            kwargs = invocation_kwargs(app_home, payload={"client": "http"})

            first = invoke_capability_from_local_http(**kwargs)
            second = invoke_capability_from_local_http(**kwargs)

            self.assertEqual(first.result_state, "completed")
            self.assertEqual(second.result_state, "duplicate_completed")
            self.assertIsNone(second.response_envelope)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 1)

    def test_same_key_different_payload_conflicts_without_reinvoking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            first = invoke_capability_from_local_http(
                **invocation_kwargs(app_home, payload={"value": 1})
            )
            second = invoke_capability_from_local_http(
                **invocation_kwargs(app_home, payload={"value": 2})
            )

            self.assertEqual(first.result_state, "completed")
            self.assertEqual(second.result_state, "idempotency_conflict")
            self.assertIsNone(second.response_envelope)
            self.assertEqual(len(command_idempotency_rows(app_home)), 1)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 1)

    def test_invalid_payload_and_unavailable_preflight_do_not_reserve_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            invalid = invoke_capability_from_local_http(
                **invocation_kwargs(app_home, payload=["not-object"])
            )

            self.assertEqual(invalid.result_state, "payload_invalid")
            self.assertIsNone(invalid.idempotency_state)
            self.assertEqual(len(command_idempotency_rows(app_home)), 0)

        with tempfile.TemporaryDirectory() as tmpdir:
            missing_home = Path(tmpdir) / ".branespace"

            unavailable = invoke_capability_from_local_http(
                home=missing_home,
                authority_scope=f"app_home:{missing_home}",
                idempotency_key="request-1",
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                clock=fixed_clock,
            )

            self.assertEqual(unavailable.result_state, "unavailable")
            self.assertIsNone(unavailable.idempotency_state)
            self.assertFalse(missing_home.exists())
            self.assertFalse(database_path(ensure_home(missing_home)).exists())

    def test_provider_failure_fails_idempotency_without_exception_message_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(plugin_source_root)
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_CALLER_PLUGIN_ID, plugin_source_root)

            result = invoke_capability_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="request-1",
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                clock=fixed_clock,
            )

            self.assertEqual(result.result_state, "failed")
            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertEqual(result.idempotency_record_state, "failed")
            self.assertEqual(result.idempotency_failure_category, "provider_invocation")
            self.assertEqual(result.idempotency_failure_reason, "provider_failed")
            self.assertNotIn("secret-token-123", repr(result))


def invocation_kwargs(app_home: Path, *, payload: object) -> dict[str, object]:
    return {
        "home": app_home,
        "authority_scope": f"app_home:{app_home}",
        "idempotency_key": "request-1",
        "caller_plugin_id": CALLER_PLUGIN_ID,
        "capability_name": CAPABILITY_NAME,
        "payload": payload,
        "plugin_source_roots": (PLUGIN_SOURCE_ROOT,),
        "clock": fixed_clock,
    }


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT state, failure_category, failure_reason, created_at, expires_at
            FROM command_idempotency
            ORDER BY created_at, idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def capability_invocation_trace_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events_by_type(
            event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,)
        )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
