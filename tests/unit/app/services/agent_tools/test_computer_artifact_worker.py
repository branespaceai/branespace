from __future__ import annotations

import unittest
from types import SimpleNamespace

from branespace.app.runtime.agent_worker.host_protocol import (
    _admit_operation_request,
    _AgentRunSequentialWorkerOperationState,
    _dispatch_host_operation,
    _validate_and_record_operation_result,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
)
from branespace.app.services.agents.tools.execution.protocol import FunctionToolProtocolState
from branespace.app.services.agents.tools.execution.worker_context import (
    _build_function_tool_worker_context,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition import (
    COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID,
    ComputerArtifactAcquisitionResult,
)
from tests.contract.tools.agent.test_binding_authority import DIGEST, typed_binding_payload
from tests.unit.agents.runs.test_sequential_agent_worker_semantic_protocol import (
    _function_tool_provider_context,
    _semantic_input,
)
from tests.unit.app.runtime.test_agent_run_worker_context import (
    _computer_plan,
    _Exchange,
    _request,
    _settings,
)

REQUEST = {"schema_version": 1, "path": "/synthetic/image.png"}
RESULT = {
    "schema_version": 1,
    "state": "admitted",
    "artifact": {
        "artifact_id": "10000000-0000-4000-8000-000000000001",
        "version_id": "20000000-0000-4000-8000-000000000002",
        "display_name": "image.png",
        "media_type": "image/png",
        "content_size_bytes": 123,
    },
}


def context_fixture(**options):
    bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
    exchange = _Exchange()
    exchange.responses["computer_artifact_acquisition"] = RESULT
    _, context = _build_function_tool_worker_context(
        request=_request(),
        execution_profile=options.pop("execution_profile", OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE),
        binding_digest=DIGEST,
        memory_mode="disabled",
        plugin_settings=_settings(),
        computer_plan=_computer_plan(),
        exchange=exchange,
        tool_definitions=[item.definition.payload for item in bindings.bindings],
        tool_binding_set_digest=bindings.digest,
        **options,
    )
    return context, exchange


class ComputerArtifactWorkerTests(unittest.TestCase):
    def test_missing_support_stays_unavailable_and_never_calls_host(self):
        context, exchange = context_fixture()
        self.assertFalse(context.computer_artifact_acquisition_available)
        with self.assertRaises(RuntimeError):
            context.acquire_computer_artifact(REQUEST)
        self.assertEqual(exchange.calls, [])

    def test_exact_metadata_callback_is_frozen_and_never_returns_bytes(self):
        context, exchange = context_fixture(computer_artifact_acquisition_available=True)
        result = context.acquire_computer_artifact(REQUEST)
        self.assertEqual(result, RESULT)
        self.assertEqual(exchange.calls, [("computer_artifact_acquisition", {"request": REQUEST})])
        with self.assertRaises(TypeError):
            result["artifact"]["display_name"] = "changed.png"
        self.assertEqual(context._snapshot().callback_successes, 1)
        self.assertNotIn("path", result["artifact"])

    def test_known_denial_and_unavailability_remain_values_not_callback_success_claims(self):
        for state in ("denied", "unavailable"):
            with self.subTest(state=state):
                context, exchange = context_fixture(computer_artifact_acquisition_available=True)
                exchange.responses["computer_artifact_acquisition"] = {
                    "schema_version": 1,
                    "state": state,
                }
                self.assertEqual(context.acquire_computer_artifact(REQUEST)["state"], state)
                self.assertFalse(context._snapshot().revoked)

    def test_availability_cannot_be_enabled_for_fixed_older_profiles(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                context_fixture(
                    execution_profile=profile, computer_artifact_acquisition_available=True
                )
        for flag in (1, "true", None):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                context_fixture(computer_artifact_acquisition_available=flag)

    def test_invalid_request_has_no_host_dispatch(self):
        for request in (
            {"schema_version": 1, "path": "relative.png"},
            REQUEST | {"bytes": "private"},
            REQUEST | {"schema_version": True},
            REQUEST | {"path": "https://example.test/image.png"},
        ):
            with self.subTest(request=request):
                context, exchange = context_fixture(computer_artifact_acquisition_available=True)
                with self.assertRaises(RuntimeError):
                    context.acquire_computer_artifact(request)
                self.assertEqual(exchange.calls, [])

    def test_unknown_or_malformed_callback_stops_without_repeating(self):
        failures = [
            RESULT | {"bytes": "private"},
            {"schema_version": 1, "state": "outcome_unknown"},
            {
                "schema_id": COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID,
                "schema_version": 1,
                "role": "computer_artifact_acquisition",
                "reason": "outcome_unknown",
            },
        ]
        for failure in failures:
            with self.subTest(failure=failure):
                context, exchange = context_fixture(computer_artifact_acquisition_available=True)
                exchange.responses["computer_artifact_acquisition"] = failure
                with self.assertRaises(RuntimeError):
                    context.acquire_computer_artifact(REQUEST)
                with self.assertRaises(RuntimeError):
                    context.acquire_computer_artifact(REQUEST)
                self.assertEqual(len(exchange.calls), 1)

    def test_parent_admission_requires_exact_optional_profile_and_retained_role(self):
        semantic = SimpleNamespace(
            provider_context={
                "execution_profile": OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                "computer_artifact_acquisition_available": True,
            }
        )
        request = _AgentRunSequentialWorkerOperationRequest(
            "computer_artifact_acquisition", 1, {"request": REQUEST}
        )
        state = _AgentRunSequentialWorkerOperationState()
        _admit_operation_request(request, semantic_input=semantic, state=state)
        for replacement in (
            {"computer_artifact_acquisition_available": False},
            {"execution_profile": FUNCTION_TOOLS_PROFILE},
        ):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                _admit_operation_request(
                    request,
                    semantic_input=SimpleNamespace(
                        provider_context=semantic.provider_context | replacement
                    ),
                    state=state,
                )
        context, _ = context_fixture()
        state.function_tools = FunctionToolProtocolState(
            [item.definition.payload for item in context.tool_definitions]
        )
        state.function_tools.close()
        with self.assertRaises(ValueError):
            _admit_operation_request(request, semantic_input=semantic, state=state)

    def test_host_callback_exception_is_not_reclassified_as_known_denial(self):
        request = _AgentRunSequentialWorkerOperationRequest(
            "computer_artifact_acquisition", 1, {"request": REQUEST}
        )

        def callback(**kwargs):
            raise RuntimeError("synthetic uncertain settlement")

        with self.assertRaisesRegex(RuntimeError, "synthetic uncertain"):
            _dispatch_host_operation(SimpleNamespace(acquire_computer_artifact=callback), request)
        missing = _dispatch_host_operation(SimpleNamespace(), request)
        self.assertEqual(missing.state, "failed")
        self.assertEqual(missing.result["schema_id"], COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID)

    def test_parent_rejects_unexpected_artifact_material_before_delivery(self):
        request = _AgentRunSequentialWorkerOperationRequest(
            "computer_artifact_acquisition", 1, {"request": REQUEST}
        )
        result = _AgentRunSequentialWorkerOperationResult(
            "computer_artifact_acquisition", 1, "succeeded", RESULT | {"bytes": "private"}
        )
        validated = _validate_and_record_operation_result(
            request,
            result,
            semantic_input=SimpleNamespace(),
            state=_AgentRunSequentialWorkerOperationState(),
        )
        self.assertEqual(validated.state, "failed")
        self.assertEqual(validated.result["reason"], "response_invalid")
        self.assertNotIn("private", str(validated.result))

    def test_start_metadata_defaults_closed_and_only_exact_v2_can_enable_it(self):
        original = _function_tool_provider_context()
        self.assertFalse(
            _semantic_input(provider_context=original).provider_context[
                "computer_artifact_acquisition_available"
            ]
        )
        optional = original | {
            "execution_profile": OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            "computer_artifact_acquisition_available": True,
        }
        self.assertTrue(
            _semantic_input(provider_context=optional).provider_context[
                "computer_artifact_acquisition_available"
            ]
        )
        with self.assertRaises(ValueError):
            _semantic_input(
                provider_context=original | {"computer_artifact_acquisition_available": True}
            )

    def test_result_is_closed_bounded_and_metadata_only(self):
        for field, value in (
            ("artifact_id", "not-an-id"),
            ("version_id", "foreign"),
            ("display_name", "/private/image.png"),
            ("media_type", "text/plain;foo"),
            ("content_size_bytes", True),
            ("content_size_bytes", 16 * 1024 * 1024 + 1),
            ("data", "private"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                ComputerArtifactAcquisitionResult(
                    RESULT | {"artifact": RESULT["artifact"] | {field: value}}
                )
        for invalid in (
            RESULT | {"state": "denied"},
            {"schema_version": 1, "state": "admitted"},
            RESULT | {"schema_version": True},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ComputerArtifactAcquisitionResult(invalid)
