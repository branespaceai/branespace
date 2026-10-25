import unittest
from hashlib import sha256
from pathlib import Path

from branespace.app.services.extensions.runtime.loading.provider_registration_views import (
    rematerialize_provider_handler_reference,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.app.services.models.context.measurement import ModelMeasurementSession
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.plugin_api.model_context import (
    ContextBudgetError,
    ModelContextFacts,
    native_request_bytes,
    prepared_native_model_request,
)


def handler(request, context):
    return {}


def prepare(request, context):
    return {}


class ProviderPreparationTests(unittest.TestCase):
    def test_preparation_is_explicitly_bound_to_inference_registration(self):
        registration = RuntimeRegistrationContext("ai.example.provider")
        registration.provide_capability(
            provider_id="ai.example.provider.infer",
            capability_name="model.infer",
            risk_class="high",
            handler=handler,
            model_request_preparer=prepare,
        )
        reference = rematerialize_provider_handler_reference(registration.provider_handlers[0])
        self.assertIs(reference.model_request_preparer, prepare)
        self.assertEqual(reference.provider_plugin_id, "ai.example.provider")
        self.assertIs(reference.handler, handler)

    def test_other_capabilities_and_async_callbacks_cannot_claim_model_preparation(self):
        async def asynchronous(request, context):
            return {}

        for capability, callback in (("memory.recall", prepare), ("model.infer", asynchronous)):
            with self.subTest(capability=capability), self.assertRaises((TypeError, ValueError)):
                RuntimeRegistrationContext("ai.example.provider").provide_capability(
                    provider_id="ai.example.provider.infer",
                    capability_name=capability,
                    risk_class="high",
                    handler=handler,
                    model_request_preparer=callback,
                )

    def test_native_request_is_frozen_and_committed_to_its_core_input(self):
        payload = {"input": [{"type": "text", "text": "private input"}]}
        native = {
            "model": "model",
            "input": "private input",
            "instructions": "instruction",
            "tools": [{"name": "task"}],
        }
        prepared = prepared_native_model_request(
            core_request=payload,
            native_request=native,
            facts=ModelContextFacts("unknown"),
            input_tokens=42,
            kind="estimated",
            method="fixture",
        )
        prepared.require_core_request(payload)
        original_digest = sha256(native_request_bytes(native)).hexdigest()
        native["tools"][0]["name"] = "changed"
        self.assertEqual(prepared.measurement.request_digest, original_digest)
        self.assertEqual(prepared.native_request["tools"][0]["name"], "task")
        with self.assertRaises(ContextBudgetError):
            prepared.require_core_request({"input": "changed"})
        self.assertNotIn("private input", repr(prepared))

    def test_model_revision_change_invalidates_measurement_but_pinned_allocation_does_not(self):
        facts = ModelContextFacts("f1", context_window_tokens=1000, model_revision="weights-a")

        def prepare_native(request, context):
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=facts,
                input_tokens=10,
                kind="estimated",
                method="fixture.accounting.v1",
            )

        registration = RuntimeRegistrationContext("ai.example.provider")
        registration.provide_capability(
            provider_id="ai.example.provider.infer",
            capability_name="model.infer",
            risk_class="high",
            handler=handler,
            model_request_preparer=prepare_native,
        )
        reference = rematerialize_provider_handler_reference(registration.provider_handlers[0])
        payload = {
            "model": {"requested_model_id": "alias"},
            "input": [{"type": "text", "text": "x"}],
        }
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id="measurement",
            command_name="kernel.capability.invoke",
            command_origin="test",
            caller_plugin_id="ai.example.engine",
            capability_name="model.infer",
            requested_provider_id=reference.provider_id,
            selected_provider_id=reference.provider_id,
            selected_provider_plugin_id=reference.provider_plugin_id,
            selected_capability_name="model.infer",
            selected_risk_class="high",
            payload=payload,
        )
        session = ModelMeasurementSession(
            home=Path("/tmp"),
            roots=(),
            storage_provider=None,
            handler=reference,
            envelope=envelope,
            authority_scope=ModelInferenceAuthorityScope.from_parts(
                provider_id=reference.provider_id,
                provider_plugin_id=reference.provider_plugin_id,
                provider_class="deterministic_test",
                model_id="alias",
                data_egress_class="none",
                connection_type_id=None,
            ),
            require_current=lambda: None,
            release_revision="release-a",
            vault=object(),
        )
        session.prepare(payload)
        target = session.target
        facts = ModelContextFacts(
            "f2", context_window_tokens=1000, runtime_context_tokens=800, model_revision="weights-a"
        )
        current = session.prepare(payload)
        self.assertEqual(session.target, target)
        session.require_dispatch(current)
        facts = ModelContextFacts(
            "f3", context_window_tokens=1000, runtime_context_tokens=800, model_revision="weights-b"
        )
        with self.assertRaisesRegex(ContextBudgetError, "revision changed"):
            session.prepare(payload)
        with self.assertRaises(ContextBudgetError):
            session.require_dispatch(current)
