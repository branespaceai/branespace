from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    commands as trace_commands,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.capabilities.invocations import (
    membrane as invocation_membrane,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tests.support.substrate.home import sqlite_storage_provider

CAPABILITY_NAME = AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
OTHER_CAPABILITY_NAME = "fixture.echo"
CALLER_PLUGIN_ID = "ai.example.caller"
PROVIDER_ID = "ai.example.transform"
PROVIDER_PLUGIN_ID = "ai.example.transform_plugin"
INVALID_COMMAND_ORIGIN = "plugin.runtime"
UNSUPPORTED_REASON = (
    "agent.run.sequential.response.transform is not available through generic "
    "capability invocation."
)


def _prepared_invocation(
    *,
    preparation_capability_name: str,
    request_capability_name: str,
    selected_capability_name: str,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
) -> PreparedCapabilityProviderInvocation:
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="forged-transform-invocation",
        command_name="kernel.capability_invocations.invoke",
        command_origin=command_origin,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=request_capability_name,
        requested_provider_id=PROVIDER_ID,
        selected_provider_id=PROVIDER_ID,
        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
        selected_capability_name=selected_capability_name,
        selected_risk_class="high",
        payload={},
    )
    preparation = SimpleNamespace(
        app_home=Path("/must/not/be/used"),
        command_name="kernel.capability_invocations.invoke",
        command_origin=command_origin,
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=preparation_capability_name,
        requested_provider_id=PROVIDER_ID,
        preparation_state="ready",
        preparation_reason="ready",
        request_envelope=request,
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=request,
        response_envelope=None,
        plugin_source_roots=(),
    )


def _forged_result(
    *,
    result_capability_name: str,
    preparation_capability_name: str,
    request_capability_name: str,
    selected_capability_name: str,
) -> CapabilityProviderInvocationResult:
    prepared = _prepared_invocation(
        preparation_capability_name=preparation_capability_name,
        request_capability_name=request_capability_name,
        selected_capability_name=selected_capability_name,
    )
    return CapabilityProviderInvocationResult(
        app_home=Path("/must/not/be/inspected"),
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=result_capability_name,
        requested_provider_id=PROVIDER_ID,
        invocation_state="succeeded",
        invocation_reason="forged",
        preparation=prepared.preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


class SequentialResponseTransformGenericExclusionTests(unittest.TestCase):
    def test_exclusion_targets_only_the_exact_capability(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(CAPABILITY_NAME),
            UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "agent.run.sequential.response.transform.v2",
            "agent.run.sequential.response.transform.custom",
            "agent.run.sequential.response.transforms",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_preflight_denies_before_admission_or_home_work(self) -> None:
        for command_origin in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN):
            with (
                self.subTest(command_origin=command_origin),
                patch(
                    "branespace.app.services.governance.capabilities.invocation_preflights.queries."
                    "inspect_capability_admission"
                ) as admission,
            ):
                result = inspect_capability_invocation_preflight(
                    home=Path("/must/not/be/resolved"),
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=command_origin,
                    provider_id=PROVIDER_ID,
                )

            self.assertEqual(result.preflight_state, "command_denied")
            self.assertFalse(result.command_allowed)
            self.assertEqual(result.preflight_reason, UNSUPPORTED_REASON)
            self.assertIsNone(result.app_home)
            admission.assert_not_called()

    def test_envelope_denies_before_payload_freezing_or_preflight(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "freeze_invocation_json_object"
            ) as freeze_payload,
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "inspect_capability_invocation_preflight"
            ) as preflight,
        ):
            result = prepare_capability_invocation_envelope(
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller remains unvalidated ",
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider remains unvalidated ",
            )

        self.assertEqual(result.preparation_state, "command_denied")
        self.assertEqual(result.preparation_reason, UNSUPPORTED_REASON)
        self.assertIsNone(result.payload_error)
        freeze_payload.assert_not_called()
        preflight.assert_not_called()

    def test_direct_invocation_and_preparation_deny_before_runtime_work(self) -> None:
        with patch.object(
            invocation_queries,
            "prepare_capability_provider_invocation",
        ) as prepare:
            direct = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=PROVIDER_ID,
            )

        with (
            patch(
                "branespace.app.services.governance.capabilities.invocation_envelopes.queries."
                "freeze_invocation_json_object"
            ) as freeze_payload,
            patch(
                "branespace.app.services.governance.capabilities.admissions.queries."
                "load_plugin_runtime_providers"
            ) as load_runtime,
        ):
            prepared = prepare_capability_provider_invocation(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(direct.invocation_state, "command_denied")
        self.assertEqual(direct.invocation_reason, UNSUPPORTED_REASON)
        self.assertIsNone(direct.app_home)
        prepare.assert_not_called()
        self.assertEqual(prepared.preparation.preparation_state, "command_denied")
        self.assertIsNone(prepared.request_envelope)
        freeze_payload.assert_not_called()
        load_runtime.assert_not_called()

    def test_prepared_and_raw_sinks_deny_every_forged_identity(self) -> None:
        identity_cases = (
            (CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, CAPABILITY_NAME),
        )
        for preparation_name, request_name, selected_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(invocation_queries, "load_plugin_runtime_providers") as load,
            ):
                public_result = invoke_prepared_capability_provider(prepared)
                raw_result = invocation_queries._invoke_untyped_prepared_capability_provider(
                    prepared,
                    revalidate=False,
                )

            for result in (public_result, raw_result):
                self.assertEqual(result.invocation_state, "command_denied")
                self.assertEqual(result.invocation_reason, UNSUPPORTED_REASON)
                self.assertIsNone(result.app_home)
            load.assert_not_called()

    def test_public_handler_sink_denies_request_selected_or_handler_identity(self) -> None:
        handler_calls = 0

        def handler(_request: object) -> dict[str, bool]:
            nonlocal handler_calls
            handler_calls += 1
            return {"unexpected": True}

        identity_cases = (
            (CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, CAPABILITY_NAME),
        )
        for request_name, selected_name, handler_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=OTHER_CAPABILITY_NAME,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            handler_ref = ProviderHandlerReference(
                provider_id=PROVIDER_ID,
                provider_plugin_id=PROVIDER_PLUGIN_ID,
                capability_name=handler_name,
                handler=handler,
            )
            with (
                self.subTest(
                    request_name=request_name,
                    selected_name=selected_name,
                    handler_name=handler_name,
                ),
                patch.object(
                    invocation_membrane,
                    "default_secret_vault_registry",
                ) as vault_registry,
            ):
                result = invocation_queries.invoke_provider_handler(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=handler_ref,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, UNSUPPORTED_REASON)
            vault_registry.assert_not_called()

        self.assertEqual(handler_calls, 0)

    def test_traced_invocation_denies_without_invocation_or_trace_work(self) -> None:
        with (
            patch.object(trace_commands, "invoke_capability_provider") as invoke,
            patch.object(
                trace_commands,
                "trace_capability_provider_invocation_result",
            ) as trace,
        ):
            result = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(result.invocation_result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_result.invocation_reason, UNSUPPORTED_REASON)
        self.assertEqual(result.trace_state, "skipped")
        self.assertIsNone(result.trace_event_id)
        invoke.assert_not_called()
        trace.assert_not_called()

    def test_trace_sinks_reject_every_forged_identity_before_database_work(self) -> None:
        identity_cases = (
            (CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, CAPABILITY_NAME),
        )
        for result_name, preparation_name, request_name, selected_name in identity_cases:
            forged = _forged_result(
                result_capability_name=result_name,
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    result_name=result_name,
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(trace_commands, "connection_storage") as connection_storage,
                patch.object(trace_commands, "record_trace_event") as record_trace,
            ):
                traced = trace_capability_provider_invocation_result(forged)

            self.assertEqual(traced.invocation_result.invocation_state, "command_denied")
            self.assertEqual(traced.invocation_result.invocation_reason, UNSUPPORTED_REASON)
            self.assertEqual(traced.trace_state, "skipped")
            connection_storage.assert_not_called()
            record_trace.assert_not_called()

        forged = _forged_result(
            result_capability_name=CAPABILITY_NAME,
            preparation_capability_name=OTHER_CAPABILITY_NAME,
            request_capability_name=OTHER_CAPABILITY_NAME,
            selected_capability_name=OTHER_CAPABILITY_NAME,
        )
        self.assertFalse(trace_commands.is_trace_eligible(forged))
        with self.assertRaisesRegex(ValueError, "dedicated atomic trace path"):
            trace_commands.record_trace_event(forged)
        with self.assertRaisesRegex(ValueError, "dedicated atomic trace path"):
            trace_commands.trace_payload_from_result(forged)

    def test_local_http_denies_before_preparation_or_idempotency(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
                "prepare_local_http_capability_provider_invocation"
            ) as prepare,
            patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
                "reserve_command_idempotency"
            ) as reserve,
        ):
            result = invoke_capability_from_local_http(
                home=Path("/must/not/be/resolved"),
                authority_scope="must-not-be-processed",
                idempotency_key="must-not-be-reserved",
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                payload=object(),
                provider_id=PROVIDER_ID,
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
            )

        self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(result.result_state, "command_denied")
        self.assertEqual(result.result_reason, UNSUPPORTED_REASON)
        self.assertIsNone(result.idempotency_state)
        self.assertIsNone(result.invocation_state)
        self.assertIsNone(result.trace_event_id)
        prepare.assert_not_called()
        reserve.assert_not_called()

    def test_invalid_command_origin_takes_precedence(self) -> None:
        preflight = inspect_capability_invocation_preflight(
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=CAPABILITY_NAME,
            command_origin=INVALID_COMMAND_ORIGIN,
            provider_id=" padded provider ",
        )
        envelope = prepare_capability_invocation_envelope(
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=CAPABILITY_NAME,
            command_origin=INVALID_COMMAND_ORIGIN,
            payload=object(),
            provider_id=" padded provider ",
        )
        direct = invoke_capability_provider(
            storage_provider=object(),
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=CAPABILITY_NAME,
            command_origin=INVALID_COMMAND_ORIGIN,
            payload=object(),
            provider_id=" padded provider ",
        )
        traced = invoke_capability_provider_with_trace(
            storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=CAPABILITY_NAME,
            command_origin=INVALID_COMMAND_ORIGIN,
            payload=object(),
            provider_id=" padded provider ",
        )

        for reason in (
            preflight.preflight_reason,
            envelope.preparation_reason,
            direct.invocation_reason,
            traced.invocation_result.invocation_reason,
        ):
            with self.subTest(reason=reason):
                self.assertIn(
                    f"not allowed from origin {INVALID_COMMAND_ORIGIN}",
                    reason,
                )
                self.assertNotEqual(reason, UNSUPPORTED_REASON)


if __name__ == "__main__":
    unittest.main()
