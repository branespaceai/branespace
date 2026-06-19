from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import RiskClass


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_registration_context_collects_provider_descriptors_for_one_plugin(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
        )

        self.assertEqual(len(context.provider_descriptors), 1)
        descriptor = context.provider_descriptors[0]
        self.assertEqual(descriptor.provider_id, "openai.gpt_4o.chat")
        self.assertEqual(descriptor.provider_plugin_id, "ai.branespace.models.openai")
        self.assertEqual(descriptor.capability_name, "model.chat.infer")
        self.assertIs(descriptor.risk_class, RiskClass.MEDIUM)

    def test_registration_context_does_not_allow_plugin_id_override(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.embeddings.default",
                provider_plugin_id="other.plugin",
                capability_name="embedding.create",
                risk_class=RiskClass.LOW,
            )

        context.provide_capability(
            provider_id="openai.embeddings.default",
            capability_name="embedding.create",
            risk_class=RiskClass.LOW,
        )

        self.assertEqual(
            context.provider_descriptors[0].provider_plugin_id,
            "ai.branespace.models.openai",
        )

    def test_registration_context_plugin_id_is_immutable(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(AttributeError):
            context.plugin_id = "other.plugin"

        context.provide_capability(
            provider_id="openai.responses.default",
            capability_name="model.responses.create",
            risk_class=RiskClass.MEDIUM,
        )

        self.assertEqual(
            context.provider_descriptors[0].provider_plugin_id,
            "ai.branespace.models.openai",
        )

    def test_runtime_loading_result_defaults_to_empty_registry(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult

        result = PluginRuntimeLoadingResult.empty()

        self.assertEqual(result.plugin_results, ())
        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
