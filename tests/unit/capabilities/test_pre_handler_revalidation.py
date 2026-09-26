from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    ProviderHandlerReference,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
    invoke_provider_handler,
)
from branespace.app.services.governance.connection_context import ProviderInvocationContext
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN

CALLER_PLUGIN_ID = "ai.example.pre_handler_caller"
CAPABILITY_NAME = "example.pre_handler"
PROVIDER_ID = "ai.example.pre_handler_provider"
PROVIDER_PLUGIN_ID = "ai.example.pre_handler_plugin"


class PreHandlerRevalidationTests(unittest.TestCase):
    def test_cleanup_failure_after_denial_does_not_invent_provider_uncertainty(self) -> None:
        calls = []
        invalidate = ProviderInvocationContext._invalidate_operation_scope

        def fail_cleanup(context):
            invalidate(context)
            raise RuntimeError("private cleanup error")

        def handler(request, context):
            calls.append(request)
            return {"state": "must-not-run"}

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.object(ProviderInvocationContext, "_invalidate_operation_scope", fail_cleanup),
            self.assertLogs(level="WARNING"),
        ):
            preparation, request = invocation_inputs(Path(tmpdir))
            result = invoke_provider_handler(
                preparation=preparation,
                request_envelope=request,
                handler_ref=ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PROVIDER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    handler=handler,
                ),
                plugin_source_roots=(),
                vault=None,
                pre_handler_check=lambda: "authority_denied",
                provider_exception_is_outcome_unknown=True,
            )
        self.assertEqual(calls, [])
        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertIsNone(result.response_envelope)

    def test_context_free_handler_exception_preserves_effect_uncertainty(self) -> None:
        calls = []

        def handler(request):
            calls.append(request)
            raise RuntimeError("private provider error")

        with tempfile.TemporaryDirectory() as tmpdir, self.assertLogs(level="WARNING"):
            preparation, request = invocation_inputs(Path(tmpdir))
            result = invoke_provider_handler(
                preparation=preparation,
                request_envelope=request,
                handler_ref=ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PROVIDER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    handler=handler,
                ),
                plugin_source_roots=(),
                vault=None,
                provider_exception_is_outcome_unknown=True,
            )
        self.assertEqual(calls, [request])
        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertIsNone(result.response_envelope)

    def test_prepared_wrapper_runs_final_revalidation_once_at_membrane(self) -> None:
        for accepts_context in (False, True):
            with (
                self.subTest(accepts_context=accepts_context),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                handler_calls = 0
                check_calls = 0

                def handle_without_context(_request):
                    nonlocal handler_calls
                    handler_calls += 1
                    return {"state": "handled"}

                def handle_with_context(_request, _context):
                    nonlocal handler_calls
                    handler_calls += 1
                    return {"state": "handled"}

                def pass_final_fence() -> None:
                    nonlocal check_calls
                    check_calls += 1

                app_home = Path(tmpdir)
                preparation, request = invocation_inputs(app_home)
                handler_ref = ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PROVIDER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    handler=(handle_with_context if accepts_context else handle_without_context),
                )
                runtime = replace(
                    PluginRuntimeLoadingResult.empty(),
                    provider_handlers=(handler_ref,),
                )

                result = _invoke_untyped_prepared_capability_provider(
                    PreparedCapabilityProviderInvocation(
                        preparation=preparation,
                        request_envelope=request,
                        response_envelope=None,
                        plugin_source_roots=(),
                        runtime_loading_result=runtime,
                    ),
                    revalidate=False,
                    pre_handler_check=pass_final_fence,
                )

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(check_calls, 1)
                self.assertEqual(handler_calls, 1)

    def test_prepared_wrapper_preserves_handler_missing_before_final_fence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            check_calls = 0

            def deny_at_final_fence() -> str:
                nonlocal check_calls
                check_calls += 1
                return "authority_denied"

            preparation, request = invocation_inputs(Path(tmpdir))
            result = _invoke_untyped_prepared_capability_provider(
                PreparedCapabilityProviderInvocation(
                    preparation=preparation,
                    request_envelope=request,
                    response_envelope=None,
                    plugin_source_roots=(),
                    runtime_loading_result=PluginRuntimeLoadingResult.empty(),
                ),
                revalidate=False,
                pre_handler_check=deny_at_final_fence,
            )

        self.assertEqual(result.invocation_state, "handler_missing")
        self.assertEqual(check_calls, 0)

    def test_final_revalidation_fences_both_provider_handler_shapes(self) -> None:
        for accepts_context in (False, True):
            with (
                self.subTest(accepts_context=accepts_context),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                handler_calls = 0
                check_calls = 0

                def handle_without_context(_request):
                    nonlocal handler_calls
                    handler_calls += 1
                    return {"state": "must-not-run"}

                def handle_with_context(_request, _context):
                    nonlocal handler_calls
                    handler_calls += 1
                    return {"state": "must-not-run"}

                def deny_at_final_fence() -> str:
                    nonlocal check_calls
                    check_calls += 1
                    return "authority_denied"

                app_home = Path(tmpdir)
                preparation, request = invocation_inputs(app_home)
                result = invoke_provider_handler(
                    preparation=preparation,
                    request_envelope=request,
                    handler_ref=ProviderHandlerReference(
                        provider_id=PROVIDER_ID,
                        provider_plugin_id=PROVIDER_PLUGIN_ID,
                        capability_name=CAPABILITY_NAME,
                        handler=(
                            handle_with_context if accepts_context else handle_without_context
                        ),
                    ),
                    plugin_source_roots=(),
                    vault=None,
                    pre_handler_check=deny_at_final_fence,
                )

                self.assertEqual(result.invocation_state, "admission_denied")
                self.assertEqual(check_calls, 1)
                self.assertEqual(handler_calls, 0)


def invocation_inputs(app_home: Path):
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="pre-handler-invocation",
        command_name="test pre-handler revalidation",
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        requested_provider_id=PROVIDER_ID,
        selected_provider_id=PROVIDER_ID,
        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
        selected_capability_name=CAPABILITY_NAME,
        selected_risk_class="high",
        payload={},
    )
    preparation = SimpleNamespace(
        app_home=app_home,
        command_name=request.command_name,
        command_origin=request.command_origin,
        command_allowed=True,
        command_reason="test command allowed",
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        requested_provider_id=request.requested_provider_id,
        preparation_state="ready",
        request_envelope=request,
    )
    return preparation, request


if __name__ == "__main__":
    unittest.main()
