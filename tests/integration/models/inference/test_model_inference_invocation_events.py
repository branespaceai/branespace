from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.models.inference.invocation_events import (
    MODEL_GENERIC_RESPONSE_INVALID_REASON,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_RESPONSE_ERROR_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_context_from_prepared,
    record_model_invocation_started_event,
    record_model_invocation_terminal_event,
    record_terminal_event_best_effort,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.models.inference_invocations import prepared_scoped_invocation
from tests.support.models.inference_provider import model_request
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ModelInferenceInvocationEventHelperTests(unittest.TestCase):
    def test_context_derives_metadata_from_prepared_scoped_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)

            context = model_invocation_context_from_prepared(prepared)

            self.assertIsNotNone(context)
            assert context is not None
            self.assertEqual(context.selected_model_id, "deterministic.echo")
            self.assertEqual(context.provider_class, "cloud_api")
            self.assertEqual(context.data_egress_class, "external_provider")
            self.assertEqual(context.authority_scope_schema_id, "model.infer.authority_scope.v1")
            self.assertTrue(context.authority_scope_digest.startswith("sha256:"))

    def test_started_and_terminal_events_are_appended_as_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None

            started = record_model_invocation_started_event(app_home=app_home, context=context)
            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            self.assertEqual(started.source, MODEL_INVOCATION_EVENT_SOURCE)
            self.assertEqual(completed.source, MODEL_INVOCATION_EVENT_SOURCE)
            events = read_events_by_type(
                database_path(app_home),
                event_types=(
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                [event.event_type for event in events],
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
            )
            self.assertFalse(events[0].payload["payload_persisted"])
            self.assertFalse(events[1].payload["response_data_persisted"])
            self.assertEqual(events[1].payload["terminal_reason"], MODEL_RESPONSE_VALID_REASON)
            self.assertNotIn("prompt", str(events[0].payload))
            self.assertNotIn("scoped:", str(events[1].payload))

    def test_terminal_event_rejects_unknown_code_shaped_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None

            with self.assertRaises(ValueError):
                record_model_invocation_terminal_event(
                    app_home=app_home,
                    context=context,
                    terminal_state="completed",
                    terminal_reason="raw_provider_response",
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                )

            events = read_events_by_type(
                database_path(app_home),
                event_types=(MODEL_INVOCATION_COMPLETED_EVENT_TYPE,),
            )
            self.assertEqual(events, ())

    def test_best_effort_provider_failure_terminal_event_sanitizes_raw_result_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            result = result_for_context(
                app_home=app_home,
                context=context,
                invocation_state="provider_failed",
                invocation_reason="raw_provider_response",
                provider_error_type="RawProviderError",
                provider_error_reason="secret_token_123",
                response_error=None,
            )

            record_terminal_event_best_effort(
                app_home=app_home,
                context=context,
                result=result,
            )

            events = read_events_by_type(
                database_path(app_home),
                event_types=(MODEL_INVOCATION_FAILED_EVENT_TYPE,),
            )
            self.assertEqual(len(events), 1)
            payload = events[0].payload
            self.assertEqual(payload["terminal_reason"], MODEL_PROVIDER_FAILED_REASON)
            self.assertEqual(payload["provider_error_type"], MODEL_PROVIDER_ERROR_TYPE)
            self.assertEqual(payload["provider_error_reason"], "provider_failed")
            self.assertIsNone(payload["response_error"])
            self.assertNotIn("raw_provider_response", str(payload))
            self.assertNotIn("RawProviderError", str(payload))
            self.assertNotIn("secret_token_123", str(payload))

    def test_best_effort_response_invalid_terminal_event_sanitizes_raw_result_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            result = result_for_context(
                app_home=app_home,
                context=context,
                invocation_state="response_invalid",
                invocation_reason="raw_provider_response",
                provider_error_type=None,
                provider_error_reason=None,
                response_error="contract_failed_secret_token_123",
            )

            record_terminal_event_best_effort(
                app_home=app_home,
                context=context,
                result=result,
            )

            events = read_events_by_type(
                database_path(app_home),
                event_types=(MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,),
            )
            self.assertEqual(len(events), 1)
            payload = events[0].payload
            self.assertEqual(payload["terminal_reason"], MODEL_RESPONSE_CONTRACT_INVALID_REASON)
            self.assertIsNone(payload["provider_error_type"])
            self.assertIsNone(payload["provider_error_reason"])
            self.assertEqual(payload["response_error"], MODEL_RESPONSE_ERROR_TYPE)
            self.assertNotIn("raw_provider_response", str(payload))
            self.assertNotIn("contract_failed_secret_token_123", str(payload))

    def test_best_effort_generic_response_invalid_terminal_reasons_are_sanitized(
        self,
    ) -> None:
        cases = (
            "provider response was not a valid JSON object.",
            "data must be a JSON object.",
            "data must be JSON-compatible: unsupported value",
        )
        for reason in cases:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmpdir:
                app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
                grant_scoped_model_infer(app_home, model_id="deterministic.echo")
                prepared = prepared_scoped_invocation(app_home, plugin_source_root)
                context = model_invocation_context_from_prepared(prepared)
                assert context is not None
                result = result_for_context(
                    app_home=app_home,
                    context=context,
                    invocation_state="response_invalid",
                    invocation_reason=reason,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=reason,
                )

                record_terminal_event_best_effort(
                    app_home=app_home,
                    context=context,
                    result=result,
                )

                events = read_events_by_type(
                    database_path(app_home),
                    event_types=(MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,),
                )
                self.assertEqual(len(events), 1)
                payload = events[0].payload
                self.assertEqual(payload["terminal_reason"], MODEL_GENERIC_RESPONSE_INVALID_REASON)
                self.assertEqual(payload["response_error"], MODEL_RESPONSE_ERROR_TYPE)
                self.assertNotIn(reason, str(payload))


class ModelInferenceInvocationEventIntegrationTests(unittest.TestCase):
    def test_scoped_model_success_records_started_and_completed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assert_model_event_types(
                app_home,
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
            )

    def test_scoped_model_provider_failure_records_started_and_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir), provider_raises=True)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
            self.assert_model_event_types(
                app_home,
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_FAILED_EVENT_TYPE],
            )

    def test_closed_provider_failure_code_agrees_in_generic_and_model_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(
                Path(tmpdir),
                provider_failure_code="authentication_failed",
            )
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(
                result.invocation_result.provider_error_reason,
                "authentication_failed",
            )
            trace_events = read_events_by_type(
                database_path(app_home),
                event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
            )
            model_events = self.read_model_events(app_home)
            self.assertEqual(len(trace_events), 1)
            self.assertEqual(
                trace_events[0].payload["provider_error_reason"],
                "authentication_failed",
            )
            self.assertEqual(model_events[-1].payload["terminal_state"], "failed")
            self.assertEqual(
                model_events[-1].payload["terminal_reason"],
                MODEL_PROVIDER_FAILED_REASON,
            )
            self.assertEqual(
                model_events[-1].payload["provider_error_reason"],
                "authentication_failed",
            )

    def test_scoped_model_response_invalid_records_started_and_response_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir), invalid_response=True)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "response_invalid")
            self.assert_model_event_types(
                app_home,
                [
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                ],
            )

    def test_scoped_model_generic_response_invalid_records_generic_terminal_reason(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(
                Path(tmpdir),
                generic_invalid_response=True,
            )
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "response_invalid")
            events = self.read_model_events(app_home)
            self.assertEqual(
                [event.event_type for event in events],
                [
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                ],
            )
            self.assertEqual(
                events[1].payload["terminal_reason"],
                MODEL_GENERIC_RESPONSE_INVALID_REASON,
            )

    def test_started_append_failure_prevents_provider_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            from unittest.mock import patch

            with patch(
                "branespace.app.services.models.inference.commands."
                "record_model_invocation_started_event",
                side_effect=RuntimeError("event store unavailable"),
            ):
                result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "unavailable")
            self.assertEqual(
                result.invocation_result.invocation_reason,
                "model_invocation_record_failed",
            )
            self.assertFalse(call_log_path.exists())
            self.assert_model_event_types(app_home, [])

    def test_terminal_append_failure_returns_provider_result_without_fake_terminal(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            from unittest.mock import patch

            with patch(
                "branespace.app.services.models.inference.invocation_events."
                "record_model_invocation_terminal_event",
                side_effect=RuntimeError("terminal write failed"),
            ):
                result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, "recorded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assert_model_event_types(app_home, [MODEL_INVOCATION_STARTED_EVENT_TYPE])

    def test_denied_scoped_model_records_no_model_invocation_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))

            result = invoke_scoped_model(app_home, plugin_source_root, "blocked")

            self.assertEqual(result.invocation_result.invocation_state, "admission_denied")
            self.assertFalse(call_log_path.exists())
            self.assert_model_event_types(app_home, [])

    def assert_model_event_types(self, app_home: Path, expected: list[str]) -> None:
        events = self.read_model_events(app_home)
        self.assertEqual([event.event_type for event in events], expected)

    def read_model_events(self, app_home: Path):
        return read_events_by_type(
            database_path(app_home),
            event_types=(
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            ),
        )


def invoke_scoped_model(app_home: Path, plugin_source_root: Path, text: str):
    from branespace.app.services.models.inference import invoke_model_inference_with_trace

    return invoke_model_inference_with_trace(
        home=app_home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_request(text),
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        plugin_source_roots=(plugin_source_root,),
    )


def result_for_context(
    *,
    app_home: Path,
    context,
    invocation_state: str,
    invocation_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=app_home,
        command_name=context.command_name,
        command_origin=context.command_origin,
        command_allowed=True,
        command_reason="allowed",
        caller_plugin_id=context.caller_plugin_id,
        capability_name=context.capability_name,
        requested_provider_id=context.selected_provider_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
        preparation=None,
        request_envelope=None,
        response_envelope=None,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
