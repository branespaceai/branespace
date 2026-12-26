from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_preflights import (
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    invoke_capability_from_local_http,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PLUGIN_SOURCE_ROOT,
    activate_probe,
    grant_and_revoke_permission_gate,
    grant_permission_gate,
    initialized_permission_gate_home,
)
from tests.support.capabilities.invocation import (
    FAILING_CALLER_PLUGIN_ID,
    FAILING_CAPABILITY_NAME,
    FAILING_PROVIDER_PLUGIN_ID,
    write_failing_caller_fixture,
    write_failing_provider_fixture,
)
from tests.support.capabilities.local_http import (
    assert_no_permission_prompt_events,
    capability_invocation_trace_events,
    command_idempotency_rows,
    event_types,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
    sqlite_storage_provider,
)

NOW = datetime(2026, 6, 24, 10, 0, 0, tzinfo=UTC)
NOW_TEXT = "2026-06-24T10:00:00Z"
EXPIRES_AT_TEXT = "2026-06-25T10:00:00Z"


def fixed_clock() -> datetime:
    return NOW


def invoke_gate(home: Path, payload: dict[str, str]):
    return invoke_capability_from_local_http(
        home=home,
        authority_scope=f"app_home:{home}",
        idempotency_key="request-1",
        caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
        capability_name=PERMISSION_GATE_CAPABILITY_NAME,
        provider_id=PERMISSION_GATE_PROVIDER_ID,
        payload=payload,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        clock=fixed_clock,
        storage_provider=pinned_sqlite_provider(home),
    )


class LocalHttpCapabilityInvocationTests(unittest.TestCase):
    def test_missing_storage_interface_is_a_construction_error(self) -> None:
        from branespace.app.services.governance.local_access.http_capability_invocations.commands import (
            prepare_local_http_capability_provider_invocation,
        )

        arguments = dict(
            home=Path("/must/not-be-resolved"),
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            provider_id=None,
            payload={},
            plugin_source_roots=(),
            storage_provider=None,
        )
        with self.assertRaisesRegex(TypeError, "composed storage interface"):
            prepare_local_http_capability_provider_invocation(**arguments)
        with self.assertRaisesRegex(TypeError, "composed storage interface"):
            invoke_capability_from_local_http(
                **arguments, authority_scope="test", idempotency_key="test"
            )

    def test_model_infer_is_denied_before_preparation_or_storage_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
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
                    storage_provider=sqlite_storage_provider(app_home),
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

    def test_unpinned_initialized_storage_cannot_reserve_or_invoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = activate_probe(initialized_home(Path(tmpdir)))
            arguments = invocation_kwargs(home, payload={"client": "http"})
            arguments["storage_provider"] = sqlite_storage_provider(home)
            result = invoke_capability_from_local_http(**arguments)

            self.assertEqual(result.result_state, "unavailable")
            self.assertIsNone(result.idempotency_state)
            self.assertIsNone(result.response_envelope)
            self.assertEqual(command_idempotency_rows(home), ())
            self.assertEqual(capability_invocation_trace_events(home), ())

    def test_home_lost_after_pinning_is_not_recreated(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = activate_probe(initialized_home(Path(tmpdir)))
            arguments = invocation_kwargs(home, payload={})
            offline = home.rename(Path(tmpdir) / "offline")
            result = invoke_capability_from_local_http(**arguments)

            self.assertEqual(result.result_state, "unavailable")
            self.assertIsNone(result.idempotency_state)
            self.assertFalse(home.exists())
            offline.rename(home)
            self.assertEqual(command_idempotency_rows(home), ())
            self.assertEqual(capability_invocation_trace_events(home), ())
            restored = invoke_capability_from_local_http(**arguments)
            self.assertEqual(restored.result_state, "completed")

    def test_ready_first_attempt_invokes_once_traces_and_completes_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = activate_probe(initialized_home(Path(tmpdir)))

            result = invoke_capability_from_local_http(
                **invocation_kwargs(app_home, payload={"client": "http"})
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
            app_home = activate_probe(initialized_home(Path(tmpdir)))

            def replace_reservation(prepared):
                result = invoke_prepared_capability_provider(prepared)
                self.assertEqual(result.invocation_state, "succeeded")
                with closing(connect_database(database_path(app_home))) as db, db:
                    changed = db.execute(
                        "UPDATE command_idempotency SET invocation_id = 'replacement' "
                        "WHERE state = 'in_progress' AND idempotency_key = 'request-1'"
                    )
                    self.assertEqual(changed.rowcount, 1)
                return result

            with self.assertRaisesRegex(
                CommandIdempotencyCommandError, "Command idempotency persistence is unavailable"
            ):
                invoke_capability_from_local_http(
                    invoke=replace_reservation,
                    **invocation_kwargs(app_home, payload={"client": "http"}),
                )

            with closing(connect_database(database_path(app_home))) as db:
                (row,) = db.execute("SELECT invocation_id, state FROM command_idempotency")
            self.assertEqual(tuple(row), ("replacement", "in_progress"))
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 1)

    def _assert_gate_denied(self, home: Path, marker: str) -> None:
        before = event_types(home)
        result = invoke_gate(home, {"client_secret": marker})

        self.assertEqual(result.result_state, "admission_denied")
        self.assertEqual(result.result_reason, "risk class high requires an explicit grant.")
        self.assertIsNone(result.idempotency_state)
        self.assertIsNone(result.trace_state)
        self.assertIsNone(result.request_envelope)
        self.assertEqual(result.requested_provider_id, PERMISSION_GATE_PROVIDER_ID)
        self.assertNotIn(marker, repr(result))
        self.assertEqual(command_idempotency_rows(home), ())
        self.assertEqual(capability_invocation_trace_events(home), ())
        after = event_types(home)
        self.assertEqual(after, before)
        assert_no_permission_prompt_events(self, after)

    def test_permission_gate_denies_before_grant_without_idempotency_or_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            self._assert_gate_denied(initialized_permission_gate_home(tmpdir), "deny-secret-123")

    def test_permission_gate_after_revoke_denies_without_idempotency_or_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_permission_gate_home(tmpdir)
            grant_and_revoke_permission_gate(home)
            self._assert_gate_denied(home, "revoked-secret-123")

    def test_permission_gate_after_cli_grant_completes_idempotency_and_traces(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_permission_gate(app_home)

            result = invoke_gate(app_home, {})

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
            app_home = activate_probe(initialized_home(Path(tmpdir)))
            kwargs = invocation_kwargs(app_home, payload={"client": "http"})

            first = invoke_capability_from_local_http(**kwargs)
            second = invoke_capability_from_local_http(**kwargs)

            self.assertEqual(first.result_state, "completed")
            self.assertEqual(second.result_state, "duplicate_completed")
            self.assertIsNone(second.response_envelope)
            self.assertEqual(len(capability_invocation_trace_events(app_home)), 1)

    def test_same_key_different_payload_conflicts_without_reinvoking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = activate_probe(initialized_home(Path(tmpdir)))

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
            app_home = activate_probe(initialized_home(Path(tmpdir)))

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
                storage_provider=sqlite_storage_provider(missing_home),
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
                storage_provider=pinned_sqlite_provider(app_home),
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
        "storage_provider": pinned_sqlite_provider(app_home),
        "authority_scope": f"app_home:{app_home}",
        "idempotency_key": "request-1",
        "caller_plugin_id": CALLER_PLUGIN_ID,
        "capability_name": CAPABILITY_NAME,
        "payload": payload,
        "plugin_source_roots": (PLUGIN_SOURCE_ROOT,),
        "clock": fixed_clock,
    }


if __name__ == "__main__":
    unittest.main()
