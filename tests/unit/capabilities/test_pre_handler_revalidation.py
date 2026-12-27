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
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN

CALLER_PLUGIN_ID = "ai.example.pre_handler_caller"
CAPABILITY_NAME = "example.pre_handler"
PROVIDER_ID = "ai.example.pre_handler_provider"
PROVIDER_PLUGIN_ID = "ai.example.pre_handler_plugin"


def invoke_native_model(handler, authority):
    from branespace.plugin_api.model_context import (
        ModelContextFacts,
        prepared_native_model_request,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        preparation, request = invocation_inputs(Path(tmpdir))
        request = replace(
            request, capability_name="model.infer", selected_capability_name="model.infer"
        )
        preparation.capability_name = "model.infer"
        preparation.request_envelope = request
        prepared = prepared_native_model_request(
            core_request=request.payload,
            native_request={"input": "fixture"},
            facts=ModelContextFacts("fixture"),
            input_tokens=1,
            kind="estimated",
            method="fixture",
        )
        return invoke_provider_handler(
            preparation=preparation,
            request_envelope=request,
            handler_ref=ProviderHandlerReference(
                provider_id=PROVIDER_ID,
                provider_plugin_id=PROVIDER_PLUGIN_ID,
                capability_name="model.infer",
                handler=handler,
            ),
            plugin_source_roots=(),
            vault=None,
            storage_provider=object(),
            native_model_request=prepared,
            operation_authority_guard=authority,
            provider_exception_is_outcome_unknown=True,
        )


class PreHandlerRevalidationTests(unittest.TestCase):
    def test_native_request_refusal_is_known_only_before_release(self):
        for mode, expected in (
            ("denied", "admission_denied"),
            ("swallowed", "admission_denied"),
            ("reapproved", "admission_denied"),
            ("guard_error", "outcome_unknown"),
            ("guard_not_boolean", "outcome_unknown"),
            ("provider_error", "outcome_unknown"),
            ("released", "outcome_unknown"),
            ("released_error", "outcome_unknown"),
            ("cleanup_error", "outcome_unknown"),
        ):
            with self.subTest(mode=mode):
                self._assert_native_request_refusal(mode, expected)

    def _assert_native_request_refusal(self, mode, expected):
        allowed, released, checked = [mode in {"released", "released_error"}], [], []

        def authority():
            checked.append(True)
            if mode == "guard_error":
                raise RuntimeError("authority observation unavailable")
            return None if mode == "guard_not_boolean" else allowed[0]

        def handler(envelope, context):
            if mode == "provider_error":
                raise RuntimeError("unknown provider outcome")
            try:
                released.append(context.consume_prepared_model_request(envelope.payload))
            except RuntimeError:
                if mode == "swallowed":
                    return {}
                if mode == "reapproved":
                    allowed[0] = True
                    released.append(context.consume_prepared_model_request(envelope.payload))
                raise
            if mode == "released_error":
                raise RuntimeError("provider failed after request release")
            allowed[0] = False
            context.consume_prepared_model_request(envelope.payload)

        invalidate = ProviderInvocationContext._invalidate_operation_scope

        def cleanup(context):
            invalidate(context)
            if mode == "cleanup_error":
                raise RuntimeError("cleanup unavailable")

        with patch.object(ProviderInvocationContext, "_invalidate_operation_scope", cleanup):
            result = invoke_native_model(handler, authority)
        self.assertEqual(result.invocation_state, expected)
        self.assertIsNone(result.response_envelope)
        self.assertEqual(len(released), int(mode in {"released", "released_error"}))
        self.assertEqual(
            len(checked), 0 if mode == "provider_error" else 2 if mode == "released" else 1
        )

    def test_exact_provider_failures_are_reported_without_releasing_a_native_request(self):
        def unexpected_authority_check():
            self.fail("provider requested native bytes")

        for code in (
            CapabilityProviderFailureCode.ACCESS_DENIED,
            CapabilityProviderFailureCode.RESOURCE_UNAVAILABLE,
            CapabilityProviderFailureCode.REQUEST_REJECTED,
        ):
            with self.subTest(code=code):
                result = invoke_native_model(
                    lambda _request, _context, failure=code: CapabilityProviderFailure(failure),
                    unexpected_authority_check,
                )
                self.assertEqual(result.invocation_state, "provider_failed")
                self.assertEqual(result.provider_error_reason, code.value)
                self.assertIsNone(result.response_envelope)

    def test_unconfirmed_authority_and_cleanup_take_precedence_over_typed_failures(self):
        def typed_failure_after_guard(request, context):
            with self.assertRaises(RuntimeError):
                context.consume_prepared_model_request(request.payload)
            return CapabilityProviderFailure(CapabilityProviderFailureCode.REQUEST_REJECTED)

        def unavailable():
            raise RuntimeError("authority observation unavailable")

        for guard, expected in (
            (lambda: False, "admission_denied"),
            (lambda: None, "outcome_unknown"),
            (unavailable, "outcome_unknown"),
        ):
            with self.subTest(expected=expected, guard=guard):
                result = invoke_native_model(typed_failure_after_guard, guard)
                self.assertEqual(result.invocation_state, expected)
                self.assertIsNone(result.response_envelope)

        def typed_failure(_request, _context):
            return CapabilityProviderFailure(CapabilityProviderFailureCode.RESOURCE_UNAVAILABLE)

        invalidate = ProviderInvocationContext._invalidate_operation_scope

        def fail_after_cleanup(context):
            invalidate(context)
            raise RuntimeError("cleanup unavailable")

        with patch.object(
            ProviderInvocationContext, "_invalidate_operation_scope", fail_after_cleanup
        ):
            result = invoke_native_model(typed_failure, lambda: True)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertIsNone(result.response_envelope)

    def test_success_requires_the_exact_admitted_native_request(self):
        def consume(request, context):
            self.assertEqual(
                context.consume_prepared_model_request(request.payload), {"input": "fixture"}
            )
            return {"state": "handled"}

        incomplete = invoke_native_model(
            lambda _request, _context: {"state": "handled"}, lambda: True
        )
        self.assertEqual(incomplete.invocation_state, "outcome_unknown")
        self.assertIsNone(incomplete.response_envelope)
        completed = invoke_native_model(consume, lambda: True)
        self.assertEqual(completed.invocation_state, "succeeded")
        self.assertEqual(dict(completed.response_envelope.data), {"state": "handled"})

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
                handler_ref=handler_reference(handler),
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
                handler_ref=handler_reference(handler),
                plugin_source_roots=(),
                vault=None,
                provider_exception_is_outcome_unknown=True,
            )
        self.assertEqual(calls, [request])
        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertIsNone(result.response_envelope)

    def test_prepared_wrapper_checks_once_before_an_available_handler(self) -> None:
        for shape, state, expected in (
            ("request", "succeeded", ["check", "handler"]),
            ("context", "succeeded", ["check", "handler"]),
            ("missing", "handler_missing", []),
        ):
            with self.subTest(shape=shape), tempfile.TemporaryDirectory() as tmpdir:
                events = []

                def check(events=events, shape=shape) -> str | None:
                    events.append("check")
                    return "authority_denied" if shape == "missing" else None

                preparation, request = invocation_inputs(Path(tmpdir))
                runtime = PluginRuntimeLoadingResult.empty()
                if shape != "missing":
                    handler = recording_handler(
                        events, accepts_context=shape == "context", state="handled"
                    )
                    runtime = replace(runtime, provider_handlers=(handler_reference(handler),))

                result = _invoke_untyped_prepared_capability_provider(
                    PreparedCapabilityProviderInvocation(
                        preparation=preparation,
                        request_envelope=request,
                        response_envelope=None,
                        plugin_source_roots=(),
                        runtime_loading_result=runtime,
                    ),
                    revalidate=False,
                    pre_handler_check=check,
                )

                self.assertEqual(result.invocation_state, state)
                self.assertEqual(events, expected)

    def test_final_revalidation_fences_both_provider_handler_shapes(self) -> None:
        for accepts_context in (False, True):
            with (
                self.subTest(accepts_context=accepts_context),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                events = []

                def deny_at_final_fence(events=events) -> str:
                    events.append("check")
                    return "authority_denied"

                preparation, request = invocation_inputs(Path(tmpdir))
                handler = recording_handler(
                    events, accepts_context=accepts_context, state="must-not-run"
                )
                result = invoke_provider_handler(
                    preparation=preparation,
                    request_envelope=request,
                    handler_ref=handler_reference(handler),
                    plugin_source_roots=(),
                    vault=None,
                    pre_handler_check=deny_at_final_fence,
                )

                self.assertEqual(result.invocation_state, "admission_denied")
                self.assertEqual(events, ["check"])


def recording_handler(events, *, accepts_context, state):
    def without_context(_request):
        events.append("handler")
        return {"state": state}

    def with_context(_request, _context):
        events.append("handler")
        return {"state": state}

    return with_context if accepts_context else without_context


def handler_reference(handler):
    return ProviderHandlerReference(
        provider_id=PROVIDER_ID,
        provider_plugin_id=PROVIDER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        handler=handler,
    )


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
