from __future__ import annotations

import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_traces import (
    TRACE_FAILED_REASON,
    TRACE_FAILED_STATE,
    TRACE_RECORDED_REASON,
    TRACE_RECORDED_STATE,
    TRACE_SKIPPED_REASON,
    TRACE_SKIPPED_STATE,
    CapabilityProviderTracedInvocationResult,
    invoke_capability_provider_with_trace,
    list_capability_invocation_traces,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.authorizations.direct_invocations import (
    SQLiteDirectResourceInvocationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.admission import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    event_types,
)
from tests.support.capabilities.invocation import (
    CONTEXT_CALLER_PLUGIN_ID,
    CONTEXT_CAPABILITY_NAME,
    CONTEXT_PROVIDER_PLUGIN_ID,
    FAILING_CALLER_PLUGIN_ID,
    FAILING_CAPABILITY_NAME,
    FAILING_PROVIDER_PLUGIN_ID,
    HOSTILE_RETURN_CALLER_PLUGIN_ID,
    HOSTILE_RETURN_CAPABILITY_NAME,
    HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
    InvocationRecordingVault,
    create_context_default_connection,
    write_caller_fixture_for_capability,
    write_context_aware_caller_fixture,
    write_context_aware_provider_fixture,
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
    read_events,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin, write_manifest
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
    sqlite_storage_provider,
)


class CapabilityInvocationTraceCommandTests(unittest.TestCase):
    def test_optional_trace_preserves_exact_direct_resource_terminal_trace(self) -> None:
        from branespace.kernel.services.connections.oauth._journals.direct_invocations import (
            direct_resource_dispatch,
            direct_resource_trace,
        )
        from tests.contract.authorization.ceremonies.test_direct_resource_invocations import (
            records,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            base, reservation, dispatch = records()
            reservation = dict(reservation) | {
                "deadline_epoch_ms": time.time_ns() // 1_000_000 + 30_000
            }
            dispatch = direct_resource_dispatch(
                reservation, dispatch["protected_resource_dispatch"]
            )
            terminal = {
                "state": "succeeded",
                "diagnostic_code": None,
                "response_admission_digest": "sha256:" + "a" * 64,
            }
            with closing(connect_existing_database(database_path(app_home))) as connection:
                store = SQLiteDirectResourceInvocationStore(
                    connection, transactions=SQLiteUnitOfWork(connection)
                )
                for marker, settlement in ((None, None), (dispatch, None), (dispatch, terminal)):
                    event = store._append(
                        direct_resource_trace(
                            base, reservation=reservation, dispatch=marker, settlement=settlement
                        )
                    )
            provider = pinned_sqlite_provider(app_home)
            with provider.session(readonly=True) as storage, storage.read_snapshot():
                history = storage.history.current()
            result = CapabilityProviderInvocationResult(
                _storage_provider=provider,
                _storage_history=history,
                app_home=app_home,
                command_name=base["command_name"],
                command_origin=base["command_origin"],
                command_allowed=True,
                command_reason="allowed",
                caller_plugin_id=base["caller_plugin_id"],
                capability_name=base["capability_name"],
                requested_provider_id=base["requested_provider_id"],
                invocation_state="succeeded",
                invocation_reason="succeeded",
                preparation=None,
                request_envelope=SimpleNamespace(**base),
                response_envelope=None,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
            before = len(read_events(app_home))
            for options in ({}, {"wait_for_locks": False}):
                with self.subTest(options=options):
                    traced = trace_capability_provider_invocation_result(result, **options)
                    self.assertEqual(traced.trace_state, TRACE_RECORDED_STATE)
                    self.assertEqual(traced.trace_event_id, event.id)
                    self.assertIs(traced.invocation_result, result)
                    self.assertEqual(len(read_events(app_home)), before)

    def test_successful_invocation_records_metadata_only_trace_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)

            result = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"user_payload": "not persisted"},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsInstance(result, CapabilityProviderTracedInvocationResult)
            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(result.trace_reason, TRACE_RECORDED_REASON)
            self.assertIsNotNone(result.trace_event_id)
            self.assertIsNotNone(result.trace_event_sequence)

            events = read_events(app_home)
            self.assertEqual(len(events), len(before_event_types) + 1)
            trace_event = events[-1]
            request = result.invocation_result.request_envelope
            self.assertEqual(trace_event.event_type, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
            self.assertEqual(trace_event.source, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
            self.assertEqual(trace_event.actor_id, CALLER_PLUGIN_ID)
            self.assertEqual(trace_event.id, result.trace_event_id)
            self.assertEqual(trace_event.sequence, result.trace_event_sequence)
            self.assertEqual(trace_event.payload["invocation_id"], request.invocation_id)
            self.assertEqual(trace_event.payload["caller_plugin_id"], CALLER_PLUGIN_ID)
            self.assertEqual(trace_event.payload["capability_name"], CAPABILITY_NAME)
            self.assertEqual(trace_event.payload["selected_provider_id"], PROVIDER_ID)
            self.assertEqual(
                trace_event.payload["selected_provider_plugin_id"],
                PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(trace_event.payload["selected_capability_name"], CAPABILITY_NAME)
            self.assertEqual(trace_event.payload["selected_risk_class"], "low")
            self.assertEqual(trace_event.payload["invocation_state"], "succeeded")
            self.assertFalse(trace_event.payload["payload_persisted"])
            self.assertFalse(trace_event.payload["response_data_persisted"])
            self.assertNotIn("payload", trace_event.payload)
            self.assertNotIn("response_data", trace_event.payload)
            self.assertNotIn("user_payload", str(trace_event.payload))
            self.assertNotIn("system.provider_probe", str(trace_event.payload.get("response_data")))

    def test_trace_existing_invocation_result_records_trace_without_reinvoking_provider(
        self,
    ) -> None:
        from branespace.app.services.governance.capabilities.invocations import (
            invoke_capability_provider,
        )
        from tests.support.capabilities.admission import (
            CALLER_PLUGIN_ID,
            CAPABILITY_NAME,
            PROVIDER_PLUGIN_ID,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            invocation_result = invoke_capability_provider(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            before_event_count = len(event_types(app_home))

            with patch(
                "branespace.app.services.governance.capabilities.invocation_traces.commands."
                "invoke_capability_provider",
            ) as invoke_provider:
                traced = trace_capability_provider_invocation_result(invocation_result)
            after_event_count = len(event_types(app_home))

        self.assertEqual(traced.trace_state, TRACE_RECORDED_STATE)
        self.assertEqual(after_event_count, before_event_count + 1)
        self.assertIs(traced.invocation_result, invocation_result)
        invoke_provider.assert_not_called()

    def test_provider_failure_trace_excludes_provider_exception_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(plugin_source_root)
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_CALLER_PLUGIN_ID, plugin_source_root)

            result = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            trace_event = read_events(app_home)[-1]
            self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(trace_event.payload["invocation_state"], "provider_failed")
            self.assertEqual(trace_event.payload["provider_error_type"], "ProviderError")
            self.assertEqual(
                trace_event.payload["provider_error_reason"],
                "provider_failed",
            )
            self.assertNotIn("secret-token-123", str(trace_event.payload))

    def test_context_secret_resolution_failure_trace_is_secret_free(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_context_aware_provider_fixture(plugin_source_root)
            write_context_aware_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CONTEXT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CONTEXT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            create_context_default_connection(app_home, plugin_source_root)

            result = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=InvocationRecordingVault({}),
            )
            trace_event = read_events(app_home)[-1]

        self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
        self.assertNotIn("OPENAI_API_KEY", result.trace_reason or "")
        self.assertNotIn("runtime-secret", result.trace_reason or "")
        self.assertEqual(trace_event.payload["invocation_state"], "provider_failed")
        self.assertNotIn("OPENAI_API_KEY", str(trace_event.payload))
        self.assertNotIn("runtime-secret", str(trace_event.payload))

    def test_provider_exception_type_name_trace_is_secret_free(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_context_aware_provider_fixture(
                plugin_source_root,
                raises_exception_type_named_revealed_secret=True,
            )
            write_context_aware_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CONTEXT_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CONTEXT_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            create_context_default_connection(app_home, plugin_source_root)
            vault = InvocationRecordingVault({"env:OPENAI_API_KEY": "runtime-secret"})

            result = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=vault,
            )
            trace_event = read_events(app_home)[-1]
            traces = list_capability_invocation_traces(
                storage_provider=pinned_sqlite_provider(app_home), home=app_home
            )

        self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
        self.assertEqual(trace_event.payload["invocation_state"], "provider_failed")
        self.assertNotIn("runtime-secret", trace_event.payload["provider_error_type"] or "")
        self.assertEqual(trace_event.payload["provider_error_type"], "ProviderError")
        self.assertEqual(traces.traces[0].provider_error_type, "ProviderError")
        self.assertNotIn("runtime-secret", repr(result))
        self.assertNotIn("runtime-secret", str(trace_event.payload))
        self.assertNotIn("runtime-secret", repr(traces))

    def test_hostile_response_invalid_trace_excludes_provider_controlled_text(self) -> None:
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

            result = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
                capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            trace_event = read_events(app_home)[-1]
            self.assertEqual(result.invocation_result.invocation_state, "response_invalid")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(trace_event.payload["invocation_state"], "response_invalid")
            self.assertNotIn("secret-token-123", str(trace_event.payload))

    def test_short_circuit_results_are_not_trace_eligible(self) -> None:
        cases = (
            {
                "name": "command denied",
                "home_preparer": lambda root: root / ".branespace",
                "caller_plugin_id": " padded.caller ",
                "capability_name": " padded.capability ",
                "command_origin": "remote.http",
                "payload": object(),
                "provider_id": " padded.provider ",
                "expected_state": "command_denied",
            },
            {
                "name": "payload invalid",
                "home_preparer": lambda root: root / ".branespace",
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                "payload": [],
                "provider_id": None,
                "expected_state": "payload_invalid",
            },
            {
                "name": "missing database",
                "home_preparer": lambda root: ensure_home(root / ".branespace"),
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                "payload": {},
                "provider_id": None,
                "expected_state": "unavailable",
            },
        )
        for case in cases:
            with self.subTest(case=case["name"]), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = case["home_preparer"](root)

                result = invoke_capability_provider_with_trace(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    caller_plugin_id=case["caller_plugin_id"],
                    capability_name=case["capability_name"],
                    command_origin=case["command_origin"],
                    payload=case["payload"],
                    provider_id=case["provider_id"],
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

                self.assertEqual(result.invocation_result.invocation_state, case["expected_state"])
                self.assertEqual(result.trace_state, TRACE_SKIPPED_STATE)
                self.assertEqual(result.trace_reason, TRACE_SKIPPED_REASON)
                self.assertIsNone(result.trace_event_id)
                self.assertIsNone(result.trace_event_sequence)
                if result.invocation_result.app_home is None:
                    self.assertFalse(app_home.exists())
                else:
                    self.assertFalse(database_path(app_home).exists())

    def test_admission_denied_invocation_records_selected_metadata_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)

            result = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=PERMISSION_GATE_PROVIDER_ID,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            trace_event = read_events(app_home)[-1]
            self.assertEqual(result.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(result.trace_reason, TRACE_RECORDED_REASON)
            self.assertEqual(len(event_types(app_home)), len(before_event_types) + 1)
            self.assertEqual(trace_event.payload["invocation_state"], "admission_denied")
            self.assertEqual(
                trace_event.payload["selected_provider_id"],
                PERMISSION_GATE_PROVIDER_ID,
            )
            self.assertEqual(
                trace_event.payload["selected_provider_plugin_id"],
                PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(
                trace_event.payload["selected_capability_name"],
                PERMISSION_GATE_CAPABILITY_NAME,
            )
            self.assertEqual(trace_event.payload["selected_risk_class"], "high")

    def test_uninitialized_database_file_is_not_trace_eligible(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            db_path = database_path(app_home)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            db_path.touch()

            result = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.invocation_result.invocation_state, "unavailable")
            self.assertEqual(result.trace_state, TRACE_SKIPPED_STATE)
            self.assertEqual(result.trace_reason, TRACE_SKIPPED_REASON)
            self.assertIsNone(result.trace_event_id)
            self.assertIsNone(result.trace_event_sequence)

    def test_unavailable_runtime_failure_with_existing_ledger_is_traced(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            broken_provider_plugin_id = "ai.branespace.fixture.trace_broken_runtime_provider"
            broken_caller_plugin_id = "ai.branespace.fixture.trace_broken_runtime_caller"
            broken_capability_name = "fixture.trace_broken_runtime.invoke"
            write_manifest(
                plugin_source_root / "broken_runtime_provider",
                plugin_id=broken_provider_plugin_id,
                entrypoint="missing_runtime:register",
                provides=[{"name": broken_capability_name, "risk_class": "low"}],
                requires=[],
            )
            write_caller_fixture_for_capability(
                plugin_source_root,
                plugin_dir_name="broken_runtime_caller",
                plugin_id=broken_caller_plugin_id,
                capability_name=broken_capability_name,
            )
            install_enable_activate_plugin(app_home, broken_provider_plugin_id, plugin_source_root)
            install_enable_activate_plugin(app_home, broken_caller_plugin_id, plugin_source_root)

            result = invoke_capability_provider_with_trace(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=broken_caller_plugin_id,
                capability_name=broken_capability_name,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            trace_event = read_events(app_home)[-1]
            self.assertEqual(result.invocation_result.invocation_state, "unavailable")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(trace_event.event_type, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
            self.assertEqual(trace_event.payload["invocation_state"], "unavailable")

    def test_trace_append_failure_does_not_reinvoke_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            invocation_call_count = 0

            provider = pinned_sqlite_provider(app_home)
            with provider.session(readonly=True) as storage, storage.read_snapshot():
                history = storage.history.current()

            def fake_invoke_capability_provider(
                **kwargs: object,
            ) -> CapabilityProviderInvocationResult:
                nonlocal invocation_call_count
                invocation_call_count += 1
                return CapabilityProviderInvocationResult(
                    _storage_provider=provider,
                    _storage_history=history,
                    app_home=app_home,
                    command_name="branespace capability-invocations invoke",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    command_allowed=True,
                    command_reason="command origin allowed.",
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    requested_provider_id=None,
                    invocation_state="succeeded",
                    invocation_reason="provider handler returned a JSON object.",
                    preparation=None,
                    request_envelope=SimpleNamespace(
                        invocation_id="invocation-1",
                        selected_provider_id=PROVIDER_ID,
                        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                        selected_capability_name=CAPABILITY_NAME,
                        selected_risk_class="low",
                    ),
                    response_envelope=None,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                )

            with (
                patch(
                    "branespace.app.services.governance.capabilities.invocation_traces.commands."
                    "invoke_capability_provider",
                    side_effect=fake_invoke_capability_provider,
                ),
                patch(
                    "branespace.data_layer.sqlite.substrate.events.store.SQLiteEventStore.append",
                ) as store_class,
            ):
                store_class.side_effect = RuntimeError("database /tmp/secret.sqlite3 failed")
                result = invoke_capability_provider_with_trace(
                    storage_provider=pinned_sqlite_provider(app_home),
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload={},
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertEqual(invocation_call_count, 1)
            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, TRACE_FAILED_STATE)
            self.assertEqual(result.trace_reason, TRACE_FAILED_REASON)
            self.assertIsNone(result.trace_event_id)
            self.assertIsNone(result.trace_event_sequence)
