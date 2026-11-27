from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.models.inference import prepare_model_inference_provider_invocation
from branespace.app.services.models.inference.authority_queries import (
    read_exact_model_inference_grant,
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
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.models.inference.test_model_inference_delegation_traces import (
    SelectedCompositeDelegationContract,
)
from tests.support.conversations.selected import (
    PostgreSQLProvenanceFixture,
    SQLiteProvenanceFixture,
)
from tests.support.models.event_command_faults import canonical_event_fault
from tests.support.models.inference_invocations import prepared_scoped_invocation
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    model_request,
)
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

            started = record_model_invocation_started_event(
                runtime_snapshot=prepared.runtime_loading_result, app_home=app_home, context=context
            )
            completed = record_model_invocation_terminal_event(
                runtime_snapshot=prepared.runtime_loading_result,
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
                    runtime_snapshot=prepared.runtime_loading_result,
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
                runtime_snapshot=prepared.runtime_loading_result,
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
                runtime_snapshot=prepared.runtime_loading_result,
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
                    runtime_snapshot=prepared.runtime_loading_result,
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
                "record_model_invocation_started_event_in_current_transaction",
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


class _ModelEventFaultProvider:
    """Inject acknowledgement failures around a real native session."""

    def __init__(self, provider, phase):
        self.provider, self.phase, self.enabled = provider, phase, False

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def append_canonical_event(self, command, *, wait_for_locks=True):
        if not self.enabled:
            return self.provider.append_canonical_event(command, wait_for_locks=wait_for_locks)
        with canonical_event_fault(self.phase):
            return self.provider.append_canonical_event(command, wait_for_locks=wait_for_locks)

    @contextmanager
    def session(self, **options):
        with self.provider.session(**options) as session, self._faults(session):
            yield session
        self._cleanup_fault()

    @contextmanager
    def phase_session(self, **options):
        with self.provider.phase_session(**options) as owner, self._faults(owner._session):
            yield owner
        self._cleanup_fault()

    @contextmanager
    def _faults(self, session):
        with ExitStack() as patches:
            if self.enabled and self.phase == "readback":
                append, read = session.events.append, session.events.get_event
                written = False

                def append_then_arm(**values):
                    nonlocal written
                    event = append(**values)
                    written = True
                    return event

                def read_after_commit(event_id):
                    if written:
                        raise CoreStorageUnavailable("synthetic event readback failure")
                    return read(event_id)

                patches.enter_context(patch.object(session.events, "append", append_then_arm))
                patches.enter_context(patch.object(session.events, "get_event", read_after_commit))
            yield

    def _cleanup_fault(self):
        if self.enabled and self.phase == "cleanup":
            raise CoreStorageUnavailable("synthetic session cleanup failure")


class SelectedModelPersistenceContract:
    configure = SelectedCompositeDelegationContract.configure
    invoke = SelectedCompositeDelegationContract.invoke
    evidence = SelectedCompositeDelegationContract.evidence

    def prepare(self, provider=None):
        prepared = prepare_model_inference_provider_invocation(
            home=self.home,
            storage_provider=self.provider if provider is None else provider,
            caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=model_request("private selected model input"),
            provider_id=MODEL_PROVIDER_ID,
            downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
            plugin_source_roots=(self.plugins,),
        )
        self.assertEqual(prepared.preparation.preparation_state, "ready", prepared.preparation)
        context = model_invocation_context_from_prepared(prepared)
        self.assertIsNotNone(context)
        return prepared.runtime_loading_result, context

    def expected_grant(self, context):
        return ScopedPermissionGrant(
            caller_plugin_id=context.caller_plugin_id,
            capability_name=context.capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=context.authority_scope_schema_id,
            authority_scope_digest=context.authority_scope_digest,
        )

    def model_facts(self, context):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(
                event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE,),
                invocation_id=context.invocation_id,
            )

    def test_native_model_execution_retains_authority_and_durable_facts(self):
        self.configure()
        runtime, context = self.prepare()
        records = read_exact_model_inference_grant(
            app_home=self.home,
            storage_provider=self.provider,
            runtime_loading_result=runtime,
            expected=self.expected_grant(context),
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].authority_scope_digest, context.authority_scope_digest)
        result = self.invoke()
        self.assertEqual(result.invocation_result.invocation_state, "succeeded", result)
        terminal, relations, _ = self.evidence(result)
        self.assertEqual((len(terminal), len(relations)), (1, 1))
        self.assertEqual(self.primary_calls.read_text(), "called\n")
        self.assertEqual(self.child_calls.read_text(), "called\n")

    def test_missing_publication_cannot_write_model_facts(self):
        self.configure()
        runtime, context = self.prepare()
        for missing in (None, replace(runtime, _publication_metadata=None)):
            with self.subTest(snapshot=type(missing)), self.assertRaises(ValueError):
                record_model_invocation_started_event(
                    app_home=self.home, context=context, runtime_snapshot=missing
                )
        self.assertEqual(self.model_facts(context), ())
        self.assertFalse(self.primary_calls.exists())

    def test_exact_grant_requires_supplied_storage_and_runtime(self):
        self.configure()
        runtime, context = self.prepare()
        for provider, snapshot in ((None, runtime), (self.provider, None)):
            with (
                self.subTest(provider=provider is None, runtime=snapshot is None),
                self.assertRaises(ScopedPermissionGrantReadError),
            ):
                read_exact_model_inference_grant(
                    app_home=self.home,
                    expected=self.expected_grant(context),
                    storage_provider=provider,
                    runtime_loading_result=snapshot,
                )
        self.assertFalse(self.primary_calls.exists())

    def test_model_fact_readback_failure_keeps_committed_fact_unknown(self):
        self.check_uncertain_fact("readback")

    def test_model_fact_cleanup_failure_preserves_known_commit(self):
        self.check_uncertain_fact("cleanup")

    def test_model_fact_rejects_unowned_write_before_fixed_append(self):
        from branespace.app.services.models.inference import invocation_events
        from branespace.data_layer.common.transactions.canonical_commands import event_commands
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.configure()
        runtime, context = self.prepare()
        acquire = event_commands._acquire

        def changed_acquisition(owner, **options):
            observation = acquire(owner, **options)
            invocation_events.record_model_invocation_started_event_in_current_transaction(
                events=owner._session.events, context=context
            )
            return observation

        with (
            patch.object(event_commands, "_acquire", changed_acquisition),
            self.assertRaises(TransactionScopeError),
        ):
            record_model_invocation_started_event(
                app_home=self.home, context=context, runtime_snapshot=runtime
            )
        self.assertEqual(self.model_facts(context), ())
        self.assertFalse(self.primary_calls.exists())

    def check_uncertain_fact(self, phase):
        from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError

        self.configure()
        provider = _ModelEventFaultProvider(self.provider, phase)
        runtime, context = self.prepare(provider)
        provider.enabled = True
        expected = (
            TransactionCommittedCleanupError
            if phase == "cleanup"
            else TransactionOutcomeUnknownError
        )
        with self.assertRaises(expected):
            record_model_invocation_started_event(
                app_home=self.home, context=context, runtime_snapshot=runtime
            )
        facts = self.model_facts(context)
        self.assertEqual(len(facts), 1)
        self.assertFalse(facts[0].payload["payload_persisted"])
        self.assertFalse(self.primary_calls.exists())
        self.assertFalse(self.child_calls.exists())


class SQLiteSelectedModelPersistenceTests(
    SelectedModelPersistenceContract, SQLiteProvenanceFixture
):
    pass


class PostgreSQLSelectedModelPersistenceTests(
    SelectedModelPersistenceContract, PostgreSQLProvenanceFixture
):
    pass
