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
    inspect_capability_invocation_preflight,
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
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
)
from tests.support.substrate.home import sqlite_storage_provider

TYPED_CAPABILITY_NAMES = (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
)
OTHER_CAPABILITY_NAME = "fixture.echo"
CALLER_PLUGIN_ID = "ai.example.caller"
PROVIDER_ID = "ai.example.excluded"
PROVIDER_PLUGIN_ID = "ai.example.excluded_plugin"
INVALID_COMMAND_ORIGIN = "plugin.runtime"


def generic_unsupported_reason(capability_name: str) -> str:
    return f"{capability_name} is not available through generic capability invocation."


def prepared_invocation(
    *,
    preparation_capability_name: str,
    request_capability_name: str | None = None,
    selected_capability_name: str | None = None,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
) -> PreparedCapabilityProviderInvocation:
    request = None
    if request_capability_name is not None and selected_capability_name is not None:
        request = CapabilityInvocationRequestEnvelope(
            invocation_id="forged-excluded-invocation",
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


def successful_generic_result() -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=None,
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=OTHER_CAPABILITY_NAME,
        requested_provider_id=PROVIDER_ID,
        invocation_state="succeeded",
        invocation_reason="provider handler returned a JSON object.",
        preparation=None,
        request_envelope=None,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


class TypedCapabilityGenericExclusionTests(unittest.TestCase):
    def test_preflight_denies_before_admission_or_home_work(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            for command_origin in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN):
                with (
                    self.subTest(
                        capability_name=capability_name,
                        command_origin=command_origin,
                    ),
                    patch(
                        "branespace.app.services.governance.capabilities.invocation_preflights.queries."
                        "inspect_capability_admission"
                    ) as admission,
                ):
                    result = inspect_capability_invocation_preflight(
                        home=Path("/must/not/be/resolved"),
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        capability_name=capability_name,
                        command_origin=command_origin,
                        provider_id=PROVIDER_ID,
                    )

                self.assertEqual(result.preflight_state, "command_denied")
                self.assertFalse(result.command_allowed)
                self.assertEqual(
                    result.preflight_reason,
                    generic_unsupported_reason(capability_name),
                )
                self.assertIsNone(result.app_home)
                admission.assert_not_called()

    def test_envelope_denies_before_payload_processing_or_preflight(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            with (
                self.subTest(capability_name=capability_name),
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
                    capability_name=capability_name,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=object(),
                    provider_id=" padded provider remains unvalidated ",
                )

            self.assertEqual(result.preparation_state, "command_denied")
            self.assertEqual(
                result.preparation_reason,
                generic_unsupported_reason(capability_name),
            )
            self.assertIsNone(result.payload_error)
            freeze_payload.assert_not_called()
            preflight.assert_not_called()

    def test_direct_invocation_denies_without_preparation(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            with (
                self.subTest(capability_name=capability_name),
                patch.object(
                    invocation_queries,
                    "prepare_capability_provider_invocation",
                ) as prepare,
            ):
                result = invoke_capability_provider(
                    storage_provider=object(),
                    home=Path("/must/not/be/resolved"),
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=capability_name,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=object(),
                    provider_id=PROVIDER_ID,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(
                result.invocation_reason,
                generic_unsupported_reason(capability_name),
            )
            self.assertIsNone(result.app_home)
            prepare.assert_not_called()

    def test_preparation_denies_without_payload_or_runtime_work(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            with (
                self.subTest(capability_name=capability_name),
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
                    capability_name=capability_name,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=object(),
                    provider_id=PROVIDER_ID,
                )

            self.assertEqual(prepared.preparation.preparation_state, "command_denied")
            self.assertEqual(
                prepared.preparation.preparation_reason,
                generic_unsupported_reason(capability_name),
            )
            self.assertIsNone(prepared.request_envelope)
            freeze_payload.assert_not_called()
            load_runtime.assert_not_called()

    def test_forged_prepared_identity_denies_without_raw_execution(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            cases = (
                (capability_name, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
                (OTHER_CAPABILITY_NAME, capability_name, OTHER_CAPABILITY_NAME),
                (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, capability_name),
            )
            for preparation_name, request_name, selected_name in cases:
                prepared = prepared_invocation(
                    preparation_capability_name=preparation_name,
                    request_capability_name=request_name,
                    selected_capability_name=selected_name,
                )
                with (
                    self.subTest(
                        capability_name=capability_name,
                        preparation_name=preparation_name,
                        request_name=request_name,
                        selected_name=selected_name,
                    ),
                    patch.object(
                        invocation_queries,
                        "_invoke_untyped_prepared_capability_provider",
                        return_value=successful_generic_result(),
                    ) as raw_invoke,
                ):
                    result = invoke_prepared_capability_provider(prepared)

                self.assertEqual(result.invocation_state, "command_denied")
                self.assertEqual(
                    result.invocation_reason,
                    generic_unsupported_reason(capability_name),
                )
                self.assertIsNone(result.app_home)
                raw_invoke.assert_not_called()

    def test_raw_prepared_sink_denies_every_forged_excluded_identity(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            cases = (
                (capability_name, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
                (OTHER_CAPABILITY_NAME, capability_name, OTHER_CAPABILITY_NAME),
                (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, capability_name),
            )
            for preparation_name, request_name, selected_name in cases:
                prepared = prepared_invocation(
                    preparation_capability_name=preparation_name,
                    request_capability_name=request_name,
                    selected_capability_name=selected_name,
                )
                with (
                    self.subTest(
                        capability_name=capability_name,
                        preparation_name=preparation_name,
                        request_name=request_name,
                        selected_name=selected_name,
                    ),
                    patch.object(invocation_queries, "load_plugin_runtime_providers") as load,
                ):
                    result = invocation_queries._invoke_untyped_prepared_capability_provider(
                        prepared,
                        revalidate=False,
                    )

                self.assertEqual(result.invocation_state, "command_denied")
                self.assertEqual(
                    result.invocation_reason,
                    generic_unsupported_reason(capability_name),
                )
                self.assertIsNone(result.app_home)
                load.assert_not_called()

    def test_public_handler_sink_denies_excluded_identity_before_effects(self) -> None:
        handler_calls = 0

        def handler(_request: object) -> dict[str, bool]:
            nonlocal handler_calls
            handler_calls += 1
            return {"unexpected": True}

        for capability_name in TYPED_CAPABILITY_NAMES:
            cases = (
                (capability_name, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
                (OTHER_CAPABILITY_NAME, capability_name, OTHER_CAPABILITY_NAME),
                (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, capability_name),
            )
            for request_name, selected_name, handler_name in cases:
                prepared = prepared_invocation(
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
                        capability_name=capability_name,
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
                self.assertEqual(
                    result.invocation_reason,
                    generic_unsupported_reason(capability_name),
                )
                self.assertIsNone(result.app_home)
                vault_registry.assert_not_called()

        self.assertEqual(handler_calls, 0)

    def test_traced_invocation_denies_without_invocation_or_trace_work(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            with (
                self.subTest(capability_name=capability_name),
                patch(
                    "branespace.app.services.governance.capabilities.invocation_traces.commands."
                    "invoke_capability_provider"
                ) as invoke,
                patch(
                    "branespace.app.services.governance.capabilities.invocation_traces.commands."
                    "trace_capability_provider_invocation_result"
                ) as trace,
            ):
                result = invoke_capability_provider_with_trace(
                    storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                    home=Path("/must/not/be/resolved"),
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=capability_name,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=object(),
                    provider_id=PROVIDER_ID,
                )

            self.assertEqual(result.invocation_result.invocation_state, "command_denied")
            self.assertEqual(
                result.invocation_result.invocation_reason,
                generic_unsupported_reason(capability_name),
            )
            self.assertEqual(result.trace_state, "skipped")
            self.assertIsNone(result.trace_event_id)
            invoke.assert_not_called()
            trace.assert_not_called()

    def test_trace_wrapper_rejects_forged_excluded_result_before_database_work(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            identity_cases = (
                (
                    capability_name,
                    OTHER_CAPABILITY_NAME,
                    OTHER_CAPABILITY_NAME,
                    OTHER_CAPABILITY_NAME,
                ),
                (
                    OTHER_CAPABILITY_NAME,
                    capability_name,
                    OTHER_CAPABILITY_NAME,
                    OTHER_CAPABILITY_NAME,
                ),
                (
                    OTHER_CAPABILITY_NAME,
                    OTHER_CAPABILITY_NAME,
                    capability_name,
                    OTHER_CAPABILITY_NAME,
                ),
                (
                    OTHER_CAPABILITY_NAME,
                    OTHER_CAPABILITY_NAME,
                    OTHER_CAPABILITY_NAME,
                    capability_name,
                ),
            )
            for (
                result_capability_name,
                preparation_name,
                request_name,
                selected_name,
            ) in identity_cases:
                prepared = prepared_invocation(
                    preparation_capability_name=preparation_name,
                    request_capability_name=request_name,
                    selected_capability_name=selected_name,
                )
                forged = CapabilityProviderInvocationResult(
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
                with (
                    self.subTest(
                        capability_name=capability_name,
                        result_capability_name=result_capability_name,
                        preparation_name=preparation_name,
                        request_name=request_name,
                        selected_name=selected_name,
                    ),
                    patch(
                        "branespace.app.services.governance.capabilities.invocation_traces.commands."
                        "connection_storage"
                    ) as connection_storage,
                    patch(
                        "branespace.app.services.governance.capabilities.invocation_traces.commands."
                        "record_trace_event"
                    ) as record_trace,
                ):
                    result = trace_capability_provider_invocation_result(forged)

                self.assertEqual(
                    result.invocation_result.invocation_state,
                    "command_denied",
                )
                self.assertEqual(
                    result.invocation_result.invocation_reason,
                    generic_unsupported_reason(capability_name),
                )
                self.assertEqual(result.trace_state, "skipped")
                connection_storage.assert_not_called()
                record_trace.assert_not_called()

    def test_local_http_denies_before_preparation_or_idempotency(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            with (
                self.subTest(capability_name=capability_name),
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
                    capability_name=capability_name,
                    payload=object(),
                    provider_id=PROVIDER_ID,
                    storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                )

            self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertEqual(result.result_state, "command_denied")
            self.assertEqual(
                result.result_reason,
                generic_unsupported_reason(capability_name),
            )
            self.assertIsNone(result.idempotency_state)
            self.assertIsNone(result.invocation_state)
            self.assertIsNone(result.trace_event_id)
            prepare.assert_not_called()
            reserve.assert_not_called()

    def test_invalid_origin_wins_across_generic_excluded_entry_points(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            preflight = inspect_capability_invocation_preflight(
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                provider_id=" padded provider ",
            )
            envelope = prepare_capability_invocation_envelope(
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider ",
            )
            direct = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider ",
            )
            prepared = prepared_invocation(
                preparation_capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
            )
            prepared_result = invoke_prepared_capability_provider(prepared)
            raw_prepared = prepared_invocation(
                preparation_capability_name=OTHER_CAPABILITY_NAME,
                request_capability_name=capability_name,
                selected_capability_name=OTHER_CAPABILITY_NAME,
                command_origin=INVALID_COMMAND_ORIGIN,
            )
            raw_handler_result = invocation_queries.invoke_provider_handler(
                preparation=raw_prepared.preparation,
                request_envelope=raw_prepared.request_envelope,
                handler_ref=ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PROVIDER_PLUGIN_ID,
                    capability_name=OTHER_CAPABILITY_NAME,
                    handler=lambda _request: {"unexpected": True},
                ),
                plugin_source_roots=(),
                vault=None,
            )
            traced = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider ",
            )

            for result_reason in (
                preflight.preflight_reason,
                envelope.preparation_reason,
                direct.invocation_reason,
                prepared_result.invocation_reason,
                raw_handler_result.invocation_reason,
                traced.invocation_result.invocation_reason,
            ):
                with self.subTest(
                    capability_name=capability_name,
                    result_reason=result_reason,
                ):
                    self.assertIn(
                        f"not allowed from origin {INVALID_COMMAND_ORIGIN}",
                        result_reason,
                    )
                    self.assertNotEqual(
                        result_reason,
                        generic_unsupported_reason(capability_name),
                    )


if __name__ == "__main__":
    unittest.main()
