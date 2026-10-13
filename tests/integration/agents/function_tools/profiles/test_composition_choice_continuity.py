"""The mounted release, not a mutable source checkout, owns profile choices."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import ModelProviderOptionsResolverReference
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tools.profiles import test_http_presets as http_fixture
from tests.integration.agents.function_tools.profiles import test_preset_commands as fixture
from tests.support.substrate.home import sqlite_storage_provider

PATH = "/api/v1/agent-run-sequential-function-tool-composition-options"


class FunctionToolChoiceContinuityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.FunctionToolPresetCommandTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        endpoint = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.fixture.home),
            app_home=self.fixture.home,
            plugin_source_roots=(self.fixture.root,),
            mounted_runtime=self.fixture.mounted,
        )
        self.addCleanup(endpoint.close)
        self.client = TestClient(
            create_asgi_app(services=http_fixture.services(endpoint)),
            headers=http_fixture.AUTHORIZATION,
        )
        self.addCleanup(self.client.close)

    def choices(self):
        return self.client.get(PATH, params={"execution_profile": fixture.FUNCTION_TOOLS_PROFILE})

    def test_source_edits_preserve_choices_but_canonical_disable_does_not(self):
        before = self.choices()
        self.assertEqual(before.status_code, 200, before.text)
        self.assertIn(
            fixture.MODEL_ID, [item["model_id"] for item in before.json()["model_options"]]
        )
        events = self.fixture.events()
        manifest = self.fixture.root / fixture.MODEL_PLUGIN / "plugin.json"
        original = manifest.read_bytes()
        changed = json.loads(original)
        changed["version"] = "9.9.9"
        manifest.write_text(json.dumps(changed))
        try:
            after = self.choices()
            self.assertEqual(after.status_code, 200, after.text)
            self.assertEqual(after.json(), before.json())
            self.assertEqual(self.fixture.events(), events)
        finally:
            manifest.write_bytes(original)
        disable_plugin(
            home=self.fixture.home,
            plugin_id=fixture.MODEL_PLUGIN,
            plugin_source_roots=(self.fixture.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        disabled = self.choices()
        self.assertEqual(disabled.status_code, 503, disabled.text)

    def test_canonical_change_during_model_query_rejects_entire_stale_response(self):
        original = ModelProviderOptionsResolverReference.resolve
        observed = []

        def disable_during_query(resolver, query, context):
            result = original(resolver, query, context)
            if resolver.provider_plugin_id == fixture.MODEL_PLUGIN and not observed:
                observed.append(resolver.provider_id)
                disable_plugin(
                    home=self.fixture.home,
                    plugin_id=fixture.MODEL_PLUGIN,
                    plugin_source_roots=(self.fixture.root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            return result

        with patch.object(
            ModelProviderOptionsResolverReference, "resolve", new=disable_during_query
        ):
            changed = self.choices()
        self.assertEqual(observed, [fixture.MODEL_PROVIDER])
        self.assertEqual(changed.status_code, 503, changed.text)
        self.assertFalse(self.fixture.computer_calls.exists())


if __name__ == "__main__":
    unittest.main()
