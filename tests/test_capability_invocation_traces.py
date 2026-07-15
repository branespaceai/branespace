from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.capability_invocation_traces import (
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
from branespace.app.services.capability_invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import EventReadResult, SQLiteEventStore
from branespace.kernel.domain.agent_runs import AgentRunInitiator
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    capability_invocation_trace_payload,
    capability_invocation_trace_payload_with_agent_run_initiator,
    parse_capability_invocation_trace_payload,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.events import Event
from tests.test_capability_admission_inspection import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    event_types,
    initialized_home,
    install_enable_activate_plugin,
    write_manifest,
)
from tests.test_capability_invocations import (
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

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"

HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"


class CapabilityInvocationTracePayloadTests(unittest.TestCase):
    def test_builds_metadata_only_trace_payload(self) -> None:
        payload = capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="branespace capability-invocations invoke",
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

        self.assertEqual(
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            "kernel.capability.invocation.traced",
        )
        self.assertEqual(
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            "kernel.capabilities.invocation",
        )
        self.assertEqual(payload["schema_version"], CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION)
        self.assertEqual(payload["invocation_id"], "invocation-1")
        self.assertEqual(payload["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(payload["caller_plugin_id"], CALLER_PLUGIN_ID)
        self.assertEqual(payload["selected_provider_id"], PROVIDER_ID)
        self.assertEqual(payload["selected_provider_plugin_id"], PROVIDER_PLUGIN_ID)
        self.assertEqual(payload["selected_capability_name"], CAPABILITY_NAME)
        self.assertEqual(payload["selected_risk_class"], "low")
        self.assertEqual(payload["invocation_state"], "succeeded")
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])
        self.assertNotIn("payload", payload)
        self.assertNotIn("response_data", payload)

    def test_parse_trace_payload_accepts_exact_schema_version_one_payload(self) -> None:
        payload = capability_invocation_trace_payload(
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

        parsed = parse_capability_invocation_trace_payload(payload)

        self.assertEqual(parsed, payload)
        with self.assertRaises(TypeError):
            parsed["capability_name"] = "changed"

    def test_parse_trace_payload_accepts_closed_initiator_schema_without_caller_field(
        self,
    ) -> None:
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.http")
        payload = capability_invocation_trace_payload_with_agent_run_initiator(
            invocation_id="invocation-1",
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            initiator=initiator.payload,
            capability_name="agent.run",
            requested_provider_id="agent-provider",
            selected_provider_id="agent-provider",
            selected_provider_plugin_id="agent-plugin",
            selected_capability_name="agent.run",
            selected_risk_class="high",
            invocation_state="succeeded",
            invocation_reason="agent_run_completed",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        self.assertEqual(
            payload["schema_version"],
            CAPABILITY_INVOCATION_TRACE_INITIATOR_SCHEMA_VERSION,
        )
        self.assertEqual(payload["initiator"], initiator.payload)
        self.assertNotIn("caller_plugin_id", payload)
        self.assertEqual(parse_capability_invocation_trace_payload_union(payload), payload)
        with self.assertRaises(CapabilityInvocationTraceValidationError):
            parse_capability_invocation_trace_payload(payload)

        mixed = dict(payload)
        mixed["caller_plugin_id"] = "fake.caller"
        with self.assertRaises(CapabilityInvocationTraceValidationError):
            parse_capability_invocation_trace_payload_union(mixed)

        wrong_capability = dict(payload)
        wrong_capability["capability_name"] = "model.infer"
        with self.assertRaises(CapabilityInvocationTraceValidationError):
            parse_capability_invocation_trace_payload_union(wrong_capability)

    def test_parse_trace_payload_rejects_missing_or_non_integer_version(self) -> None:
        for payload in ({}, {"schema_version": True}, {"schema_version": "2"}):
            with (
                self.subTest(payload=payload),
                self.assertRaises(CapabilityInvocationTraceValidationError),
            ):
                parse_capability_invocation_trace_payload(payload)

    def test_parse_trace_payload_rejects_schema_drift_without_exposing_payload_values(self) -> None:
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
        payload["raw_secret"] = "never-print-this"

        with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
            parse_capability_invocation_trace_payload(payload)

        self.assertIn("trace payload fields do not match schema", str(raised.exception))
        self.assertNotIn("never-print-this", str(raised.exception))
        self.assertNotIn("raw_secret", str(raised.exception))

    def test_parse_trace_payload_rejects_missing_field_without_exposing_payload_values(
        self,
    ) -> None:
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
                invocation_reason="never-print-this",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
        )
        del payload["response_error"]

        with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
            parse_capability_invocation_trace_payload(payload)

        self.assertIn("trace payload fields do not match schema", str(raised.exception))
        self.assertNotIn("never-print-this", str(raised.exception))
        self.assertNotIn("response_error", str(raised.exception))

    def test_parse_trace_payload_rejects_unknown_schema_version_without_echoing_value(self) -> None:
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
        payload["schema_version"] = 999

        with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
            parse_capability_invocation_trace_payload(payload)

        self.assertIn("unsupported trace schema_version", str(raised.exception))
        self.assertNotIn("999", str(raised.exception))

    def test_parse_trace_payload_rejects_non_integer_schema_version_values(self) -> None:
        for schema_version in (True, 1.0):
            with self.subTest(schema_version=schema_version):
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
                payload["schema_version"] = schema_version

                with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
                    parse_capability_invocation_trace_payload(payload)

                self.assertIn("unsupported trace schema_version", str(raised.exception))
                self.assertNotIn(str(schema_version), str(raised.exception))

    def test_allows_missing_invocation_id_before_request_envelope(self) -> None:
        payload = capability_invocation_trace_payload(
            invocation_id=None,
            command_name="branespace capability-invocations invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
            capability_name=HIGH_CAPABILITY_NAME,
            requested_provider_id=HIGH_PROVIDER_ID,
            selected_provider_id=None,
            selected_provider_plugin_id=None,
            selected_capability_name=None,
            selected_risk_class=None,
            invocation_state="not_routed",
            invocation_reason="no active provider matched the request.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        self.assertIsNone(payload["invocation_id"])
        self.assertIsNone(payload["selected_provider_id"])
        self.assertIsNone(payload["selected_provider_plugin_id"])
        self.assertIsNone(payload["selected_capability_name"])
        self.assertIsNone(payload["selected_risk_class"])

    def test_rejects_untraceable_state_and_non_boolean_persistence_flags(self) -> None:
        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "invocation_state is not traceable",
        ):
            capability_invocation_trace_payload(
                invocation_id=None,
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=None,
                selected_provider_plugin_id=None,
                selected_capability_name=None,
                selected_risk_class=None,
                invocation_state="payload_invalid",
                invocation_reason="payload must be a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "payload_persisted must be a boolean",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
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
                payload_persisted=1,
            )

    def test_rejects_padded_required_strings_and_json_invalid_values(self) -> None:
        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "caller_plugin_id must not be empty or padded",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=" padded ",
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

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "selected_provider_id must be a string or None",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=object(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "selected_provider_id must not be empty or padded",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=" padded ",
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )


class CapabilityInvocationTraceCommandTests(unittest.TestCase):
    def test_successful_invocation_records_metadata_only_trace_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)

            result = invoke_capability_provider_with_trace(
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
        from branespace.app.services.capability_invocations import invoke_capability_provider
        from tests.test_capability_admission_inspection import (
            CALLER_PLUGIN_ID,
            CAPABILITY_NAME,
            PROVIDER_PLUGIN_ID,
            install_enable_activate_plugin,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            invocation_result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            before_event_count = len(event_types(app_home))

            with patch(
                "branespace.app.services.capability_invocation_traces.commands."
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
                "provider handler raised an exception.",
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
                home=app_home,
                caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
                capability_name=CONTEXT_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
                vault=vault,
            )
            trace_event = read_events(app_home)[-1]
            traces = list_capability_invocation_traces(home=app_home)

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

            def fake_invoke_capability_provider(
                **kwargs: object,
            ) -> CapabilityProviderInvocationResult:
                nonlocal invocation_call_count
                invocation_call_count += 1
                return CapabilityProviderInvocationResult(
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
                    "branespace.app.services.capability_invocation_traces.commands."
                    "invoke_capability_provider",
                    side_effect=fake_invoke_capability_provider,
                ),
                patch(
                    "branespace.app.services.capability_invocation_traces.commands."
                    "SQLiteEventStore",
                ) as store_class,
            ):
                store_class.return_value.append.side_effect = RuntimeError(
                    "database /tmp/secret.sqlite3 failed"
                )
                result = invoke_capability_provider_with_trace(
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


class CapabilityInvocationTraceInspectionTests(unittest.TestCase):
    def test_missing_database_returns_diagnostic_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = (Path(tmpdir) / ".branespace").resolve()

            result = list_capability_invocation_traces(home=app_home)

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

            result = list_capability_invocation_traces(home=app_home)

        self.assertEqual(result.app_home, app_home)
        self.assertIsNotNone(result.database_error)
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.invalid_trace_count, 0)
        self.assertEqual(result.traces, ())
        self.assertEqual(result.invalid_traces, ())

    def test_invalid_pagination_arguments_raise_value_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "after_sequence must be non-negative"):
            list_capability_invocation_traces(home=None, after_sequence=-1)
        with self.assertRaisesRegex(ValueError, "limit must be between 1 and 100"):
            list_capability_invocation_traces(home=None, limit=0)
        with self.assertRaisesRegex(ValueError, "limit must be between 1 and 100"):
            list_capability_invocation_traces(home=None, limit=101)

    def test_successful_invocation_trace_inspection_returns_typed_metadata_only_entry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            invocation = invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"message": "secret payload should stay out"},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            result = list_capability_invocation_traces(home=app_home)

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
                home=app_home,
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            result = list_capability_invocation_traces(home=app_home)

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
                home=app_home,
                caller_plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
                capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            result = list_capability_invocation_traces(home=app_home)

        self.assertEqual(result.traces[0].invocation_state, "response_invalid")
        self.assertNotIn("HOSTILE", repr(result))
        self.assertNotIn("secret-token-123", repr(result))

    def test_trace_inspection_applies_after_sequence_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            first = invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"n": 1},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"n": 2},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"n": 3},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            result = list_capability_invocation_traces(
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

            result = list_capability_invocation_traces(home=app_home)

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

            result = list_capability_invocation_traces(home=app_home)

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
                row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (event_id,),
                ).fetchone()

            result = list_capability_invocation_traces(home=app_home)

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

            result = list_capability_invocation_traces(home=app_home)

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
                "branespace.app.services.capability_invocation_traces.queries."
                "read_event_results_by_type_after",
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
                result = list_capability_invocation_traces(home=app_home)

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
                    "branespace.app.services.capability_invocation_traces.queries."
                    "parse_capability_invocation_trace_payload_union",
                    side_effect=RuntimeError("programming failure should not be diagnostic"),
                ),
                self.assertRaisesRegex(RuntimeError, "programming failure"),
            ):
                list_capability_invocation_traces(home=app_home)

    def test_trace_inspection_does_not_append_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            before_event_types = event_types(app_home)

            list_capability_invocation_traces(home=app_home)

            self.assertEqual(event_types(app_home), before_event_types)


def read_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()
