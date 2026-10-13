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
    CapabilityProviderTracedInvocationResult,
    invoke_capability_provider_with_trace,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
    invoke_capability_provider,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
    invoke_provider_handler,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from tests.support.substrate.home import sqlite_storage_provider

GENERIC_MODEL_EMBED_UNSUPPORTED_REASON = (
    "model.embed is not available through generic capability invocation."
)
OTHER_CAPABILITY_NAME = "fixture.echo"
CALLER_PLUGIN_ID = "ai.example.caller"
PROVIDER_ID = "ai.example.embedding"
PROVIDER_PLUGIN_ID = "ai.example.embedding_plugin"


def prepared_invocation(
    *,
    preparation_capability_name: str,
    request_capability_name: str | None = None,
    selected_capability_name: str | None = None,
    preparation_state: str = "ready",
    preparation_reason: str = "ready",
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
) -> PreparedCapabilityProviderInvocation:
    request = None
    if request_capability_name is not None and selected_capability_name is not None:
        request = CapabilityInvocationRequestEnvelope(
            invocation_id="forged-embedding-invocation",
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
        preparation_state=preparation_state,
        preparation_reason=preparation_reason,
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


class ModelEmbeddingGenericExclusionTests(unittest.TestCase):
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
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    command_origin=command_origin,
                    provider_id=PROVIDER_ID,
                )

            self.assertEqual(result.preflight_state, "command_denied")
            self.assertFalse(result.command_allowed)
            self.assertEqual(
                result.preflight_reason,
                GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
            )
            self.assertIsNone(result.app_home)
            admission.assert_not_called()

    def test_envelope_denies_before_payload_processing_or_preflight(self) -> None:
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
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(result.preparation_state, "command_denied")
        self.assertEqual(
            result.preparation_reason,
            GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
        )
        self.assertIsNone(result.payload_error)
        freeze_payload.assert_not_called()
        preflight.assert_not_called()

    def test_direct_invocation_denies_without_preparation(self) -> None:
        fallback = prepared_invocation(
            preparation_capability_name=OTHER_CAPABILITY_NAME,
            preparation_state="command_denied",
            preparation_reason="unexpected preparation",
        )
        with patch(
            "branespace.app.services.governance.capabilities.invocations.queries."
            "prepare_capability_provider_invocation",
            return_value=fallback,
        ) as prepare:
            result = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(
            result.invocation_reason,
            GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
        )
        self.assertIsNone(result.app_home)
        prepare.assert_not_called()

    def test_preparation_denies_without_runtime_loading(self) -> None:
        with patch(
            "branespace.app.services.governance.capabilities.admissions.queries.load_plugin_runtime_providers"
        ) as load_runtime:
            prepared = prepare_capability_provider_invocation(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(prepared.preparation.preparation_state, "command_denied")
        self.assertEqual(
            prepared.preparation.preparation_reason,
            GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
        )
        self.assertIsNone(prepared.request_envelope)
        load_runtime.assert_not_called()

    def test_forged_prepared_identity_is_denied_without_raw_execution(self) -> None:
        cases = (
            (
                "preparation capability",
                MODEL_EMBED_CAPABILITY_NAME,
                OTHER_CAPABILITY_NAME,
                OTHER_CAPABILITY_NAME,
            ),
            (
                "request capability",
                OTHER_CAPABILITY_NAME,
                MODEL_EMBED_CAPABILITY_NAME,
                OTHER_CAPABILITY_NAME,
            ),
            (
                "selected capability",
                OTHER_CAPABILITY_NAME,
                OTHER_CAPABILITY_NAME,
                MODEL_EMBED_CAPABILITY_NAME,
            ),
        )
        for (
            identity,
            preparation_capability_name,
            request_capability_name,
            selected_capability_name,
        ) in cases:
            prepared = prepared_invocation(
                preparation_capability_name=preparation_capability_name,
                request_capability_name=request_capability_name,
                selected_capability_name=selected_capability_name,
            )
            with (
                self.subTest(identity=identity),
                patch(
                    "branespace.app.services.governance.capabilities.invocations.queries."
                    "_invoke_untyped_prepared_capability_provider",
                    return_value=successful_generic_result(),
                ) as raw_invoke,
            ):
                result = invoke_prepared_capability_provider(prepared)

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(
                result.invocation_reason,
                GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
            )
            self.assertIsNone(result.app_home)
            raw_invoke.assert_not_called()

    def test_raw_prepared_sink_denies_every_forged_embedding_identity(self) -> None:
        cases = (
            (MODEL_EMBED_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME),
        )
        for preparation_name, request_name, selected_name in cases:
            prepared = prepared_invocation(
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
                patch(
                    "branespace.app.services.governance.capabilities.invocations.queries."
                    "load_plugin_runtime_providers"
                ) as load_runtime,
            ):
                result = _invoke_untyped_prepared_capability_provider(prepared)

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, GENERIC_MODEL_EMBED_UNSUPPORTED_REASON)
            self.assertIsNone(result.app_home)
            load_runtime.assert_not_called()

    def test_public_handler_sink_denies_embedding_request_or_handler_identity(self) -> None:
        handler_calls = 0

        def handler(request):
            nonlocal handler_calls
            handler_calls += 1
            return {"unexpected": True}

        cases = (
            (MODEL_EMBED_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME, OTHER_CAPABILITY_NAME),
            (OTHER_CAPABILITY_NAME, OTHER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME),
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
            with self.subTest(
                request_name=request_name,
                selected_name=selected_name,
                handler_name=handler_name,
            ):
                result = invoke_provider_handler(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=handler_ref,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, GENERIC_MODEL_EMBED_UNSUPPORTED_REASON)
            self.assertIsNone(result.app_home)
        self.assertEqual(handler_calls, 0)

    def test_traced_invocation_denies_without_invocation_or_trace_work(self) -> None:
        with (
            patch(
                "branespace.app.services.governance.capabilities.invocation_traces.commands."
                "invoke_capability_provider",
                return_value=successful_generic_result(),
            ) as invoke,
            patch(
                "branespace.app.services.governance.capabilities.invocation_traces.commands."
                "trace_capability_provider_invocation_result",
                return_value=CapabilityProviderTracedInvocationResult(
                    invocation_result=successful_generic_result(),
                    trace_state="skipped",
                    trace_reason="trace event skipped.",
                    trace_event_id=None,
                    trace_event_sequence=None,
                ),
            ) as trace,
        ):
            result = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(result.invocation_result.invocation_state, "command_denied")
        self.assertEqual(
            result.invocation_result.invocation_reason,
            GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
        )
        self.assertEqual(result.trace_state, "skipped")
        self.assertIsNone(result.trace_event_id)
        invoke.assert_not_called()
        trace.assert_not_called()

    def test_local_http_denies_before_preparation_or_idempotency(self) -> None:
        fallback = prepared_invocation(
            preparation_capability_name=OTHER_CAPABILITY_NAME,
            preparation_state="command_denied",
            preparation_reason="unexpected preparation",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
        with (
            patch(
                "branespace.app.services.governance.local_access.http_capability_invocations.commands."
                "prepare_local_http_capability_provider_invocation",
                return_value=fallback,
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
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                payload=object(),
                provider_id=PROVIDER_ID,
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
            )

        self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(result.result_state, "command_denied")
        self.assertEqual(
            result.result_reason,
            GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
        )
        self.assertIsNone(result.idempotency_state)
        self.assertIsNone(result.invocation_state)
        self.assertIsNone(result.trace_event_id)
        prepare.assert_not_called()
        reserve.assert_not_called()

    def test_invalid_origin_wins_before_generic_embedding_rejection(self) -> None:
        result = invoke_capability_provider(
            storage_provider=object(),
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller ",
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            command_origin="plugin.runtime",
            payload=object(),
            provider_id=" padded provider ",
        )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIn("not allowed from origin plugin.runtime", result.invocation_reason)
        self.assertNotEqual(
            result.invocation_reason,
            GENERIC_MODEL_EMBED_UNSUPPORTED_REASON,
        )


if __name__ == "__main__":
    unittest.main()
