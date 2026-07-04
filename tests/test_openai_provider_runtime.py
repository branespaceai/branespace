from __future__ import annotations

import tempfile
import unittest

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)

OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"


class OpenAIProviderRuntimeTests(unittest.TestCase):
    def test_openai_runtime_registers_model_provider_handler_and_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        provider = next(
            descriptor
            for descriptor in runtime.active_capabilities.descriptors()
            if descriptor.provider_id == OPENAI_PROVIDER_ID
        )
        handler = next(
            handler
            for handler in runtime.provider_handlers
            if handler.provider_id == OPENAI_PROVIDER_ID
        )
        authority = next(
            authority
            for authority in runtime.model_inference_authorities
            if authority.provider_id == OPENAI_PROVIDER_ID
        )
        self.assertEqual(provider.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(provider.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertIs(provider.risk_class, RiskClass.HIGH)
        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "cloud_api")
        self.assertEqual(authority.data_egress_class, "external_provider")
        self.assertEqual(authority.connection_type_id, OPENAI_CONNECTION_TYPE_ID)


if __name__ == "__main__":
    unittest.main()
