from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.services.agent_run_composition_presets import (
    create_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.model_embedding_target_presets import (
    create_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.app.services.onboarding import inspect_onboarding
from branespace.app.services.plugin_management.lifecycle import PluginListEntry, PluginListResult
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.surfaces.http.features.onboarding.schemas import OnboardingResponse


class OnboardingStatusTests(unittest.TestCase):
    def test_completion_requires_independent_inference_and_embedding_defaults(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(home)
            inference = create_agent_run_composition_preset(
                home=home,
                display_name="OpenAI inference",
                agent_provider_id="ai.branespace.core.agentic_engine.agent_run",
                agent_provider_plugin_id="ai.branespace.core.agentic_engine",
                model_provider_id="ai.branespace.provider.openai.default",
                model_provider_plugin_id="ai.branespace.provider.openai",
                model_id="gpt-5.5",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: "preset_00000000000000000000000000000001",
            ).preset
            set_default_agent_run_composition_preset(
                home=home,
                preset_id=inference.preset_id,
                expected_revision=inference.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            inference_only = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
            )

            embedding = create_model_embedding_target_preset(
                home=home,
                display_name="Local embeddings",
                embedding_provider_id="ai.branespace.provider.ollama.embedding",
                embedding_provider_plugin_id="ai.branespace.provider.ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: "embed_preset_00000000000000000000000000000001",
            ).preset
            set_default_model_embedding_target_preset(
                home=home,
                preset_id=embedding.preset_id,
                expected_revision=embedding.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            complete = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
            )
            with patch(
                "branespace.app.services.onboarding.queries.list_plugins",
                return_value=_ready_plugin_inventory(home),
            ):
                ready = inspect_onboarding(
                    home=home,
                    plugin_source_roots=(Path("plugins"),),
                )
            with patch(
                "branespace.app.services.onboarding.queries.list_plugins",
                return_value=_ready_plugin_inventory(home, agentic_drift=True),
            ):
                drifted = inspect_onboarding(
                    home=home,
                    plugin_source_roots=(Path("plugins"),),
                )

        self.assertTrue(inference_only.has_default_preset)
        self.assertFalse(inference_only.has_default_embedding_preset)
        self.assertEqual(inference_only.state, "needs_setup")
        self.assertTrue(complete.has_default_preset)
        self.assertTrue(complete.has_default_embedding_preset)
        self.assertEqual(complete.state, "configured")
        self.assertEqual(complete.schema_version, 6)
        self.assertEqual(complete.readiness_state, "repair_required")
        self.assertFalse(complete.restart_required)
        self.assertTrue(complete.readiness_blockers)
        self.assertEqual(ready.readiness_state, "ready")
        self.assertEqual(ready.readiness_blockers, ())
        self.assertFalse(ready.restart_required)
        self.assertEqual(drifted.readiness_state, "repair_required")
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in drifted.readiness_blockers
            ),
            (
                (
                    "ai.branespace.core.agentic_engine",
                    "activation",
                    "activation_runtime_artifact_drift",
                ),
            ),
        )
        self.assertFalse(drifted.restart_required)
        self.assertEqual(complete.default_inference.provider_key, "openai")
        self.assertEqual(complete.default_inference.model_id, "gpt-5.5")
        self.assertEqual(complete.default_embedding.provider_key, "ollama")
        self.assertEqual(
            complete.default_embedding.model_id,
            "pplx-embed-context-v1-4B",
        )

    def test_first_run_recommendations_are_truthful_and_derive_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(home)
            result = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
                executable_lookup=lambda name: (
                    "/usr/local/bin/ollama" if name == "ollama" else None
                ),
            )
            projection = AppOnboardingReader(
                app_home=home,
                plugin_source_roots=(Path("plugins"),),
                runtime_loaded_plugin_ids=(),
            ).inspect()
            response = OnboardingResponse.from_result(projection)

        self.assertEqual(result.state, "needs_setup")
        self.assertFalse(result.has_default_preset)
        self.assertFalse(result.has_default_embedding_preset)
        self.assertEqual(result.schema_version, 6)
        self.assertEqual(result.readiness_state, "indeterminate")
        self.assertEqual(result.readiness_blockers, ())
        self.assertIsNone(result.default_inference)
        self.assertIsNone(result.default_embedding)
        self.assertTrue(result.ollama_cli_available)
        providers = {provider.provider_key: provider for provider in result.providers}
        self.assertEqual(providers["openai"].support_state, "supported")
        self.assertEqual(providers["ollama"].support_state, "supported")
        self.assertEqual(providers["anthropic"].support_state, "contract_only")
        self.assertEqual(providers["google"].support_state, "contract_only")
        self.assertEqual(providers["openai"].required_secret_names, ("api_key",))
        self.assertEqual(
            providers["openai"].suggested_model_ids,
            ("gpt-5.6", "gpt-5.5"),
        )
        self.assertEqual(
            providers["openai"].embedding_provider_id,
            "ai.branespace.provider.openai.embedding",
        )
        self.assertEqual(
            providers["ollama"].embedding_provider_id,
            "ai.branespace.provider.ollama.embedding",
        )
        self.assertEqual(
            providers["ollama"].suggested_base_url,
            "http://127.0.0.1:11434",
        )
        self.assertIsNone(providers["openai"].suggested_base_url)
        self.assertFalse(providers["openai"].connection_configured)
        self.assertEqual(providers["openai"].readiness_requirement, "runtime")
        self.assertEqual(response.providers[0].required, True)
        foundations = {item.plugin_id: item for item in result.foundations}
        self.assertEqual(
            foundations["ai.branespace.core.models"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.spatial_semantics"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.agentic_engine"].readiness_requirement,
            "runtime",
        )
        self.assertEqual(
            foundations["ai.branespace.spatial.local_lexical"].readiness_requirement,
            "runtime",
        )
        self.assertFalse(foundations["ai.branespace.core.agentic_engine"].source_discovered)
        self.assertFalse(foundations["ai.branespace.spatial.local_lexical"].source_discovered)


def _ready_plugin_inventory(
    home: Path,
    *,
    agentic_drift: bool = False,
) -> PluginListResult:
    plugin_ids = (
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.agentic_engine",
        "ai.branespace.core.models",
        "ai.branespace.core.spatial_semantics",
        "ai.branespace.provider.ollama",
        "ai.branespace.provider.openai",
        "ai.branespace.spatial.local_lexical",
    )
    entries = tuple(
        PluginListEntry(
            plugin_id=plugin_id,
            name=plugin_id,
            version="1.0.0",
            source_discovered=True,
            manifest_path=f"/plugins/{plugin_id}/plugin.json",
            source_version="1.0.0",
            source_manifest_digest="sha256:" + "a" * 64,
            installed=True,
            lifecycle_version="1.0.0",
            lifecycle_state="enabled",
            enabled=True,
            activated=not (agentic_drift and plugin_id == "ai.branespace.core.agentic_engine"),
            activation_failure_code=(
                "activation_runtime_artifact_drift"
                if agentic_drift and plugin_id == "ai.branespace.core.agentic_engine"
                else None
            ),
            runtime_loaded=True,
        )
        for plugin_id in plugin_ids
    )
    return PluginListResult(
        app_home=home,
        source_roots=(Path("plugins"),),
        source_discovered_count=len(entries),
        source_error_count=0,
        source_conflict_count=0,
        source_errors=(),
        source_conflicts=(),
        lifecycle_record_count=len(entries),
        lifecycle_error=None,
        activation_error=None,
        entries=entries,
    )


if __name__ == "__main__":
    unittest.main()
