from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.services.onboarding import inspect_onboarding
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.surfaces.http.features.onboarding.schemas import OnboardingResponse


class OnboardingStatusTests(unittest.TestCase):
    def test_first_run_recommendations_are_truthful_and_derive_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(home)
            result = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
                executable_lookup=lambda name: "/usr/local/bin/ollama"
                if name == "ollama"
                else None,
            )
            projection = AppOnboardingReader(
                app_home=home,
                plugin_source_roots=(Path("plugins"),),
                runtime_loaded_plugin_ids=(),
            ).inspect()
            response = OnboardingResponse.from_result(projection)

        self.assertEqual(result.state, "needs_setup")
        self.assertFalse(result.has_default_preset)
        self.assertTrue(result.ollama_cli_available)
        providers = {provider.provider_key: provider for provider in result.providers}
        self.assertEqual(providers["openai"].support_state, "supported")
        self.assertEqual(providers["ollama"].support_state, "supported")
        self.assertEqual(providers["anthropic"].support_state, "contract_only")
        self.assertEqual(providers["google"].support_state, "contract_only")
        self.assertEqual(providers["openai"].required_secret_names, ("api_key",))
        self.assertFalse(providers["openai"].connection_configured)
        self.assertEqual(response.providers[0].required, True)
        foundations = {item.plugin_id: item for item in result.foundations}
        self.assertFalse(
            foundations["ai.branespace.core.agentic_engine"].source_discovered
        )


if __name__ == "__main__":
    unittest.main()
