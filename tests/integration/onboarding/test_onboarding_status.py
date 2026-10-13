from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.extensions.management.lifecycle import (
    PluginListEntry,
    PluginListResult,
)
from branespace.app.services.models.embedding_presets import (
    create_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.app.services.onboarding import inspect_onboarding
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.surfaces.http.features.onboarding.schemas import OnboardingResponse


class OnboardingStatusTests(unittest.TestCase):
    def test_completion_requires_independent_inference_and_embedding_defaults(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(home)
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
            with (
                patch(
                    "branespace.app.services.onboarding.queries.list_plugins",
                    return_value=_ready_plugin_inventory(home),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "inspect_standard_memory_settings_currentness",
                    return_value=SimpleNamespace(state="current"),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "list_sequential_agent_run_composition_presets",
                    return_value=SimpleNamespace(default=SimpleNamespace()),
                ),
            ):
                ready = inspect_onboarding(
                    home=home,
                    plugin_source_roots=(Path("plugins"),),
                )
            with (
                patch(
                    "branespace.app.services.onboarding.queries.list_plugins",
                    return_value=_ready_plugin_inventory(
                        home,
                        omitted_plugin_id="ai.branespace.core.tools",
                    ),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "inspect_standard_memory_settings_currentness",
                    return_value=SimpleNamespace(state="current"),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "list_sequential_agent_run_composition_presets",
                    return_value=SimpleNamespace(default=SimpleNamespace()),
                ),
            ):
                existing_home_before_tools_source = inspect_onboarding(
                    home=home,
                    plugin_source_roots=(Path("plugins"),),
                )
            with (
                patch(
                    "branespace.app.services.onboarding.queries.list_plugins",
                    return_value=_ready_plugin_inventory(
                        home,
                        omitted_plugin_id="ai.branespace.core.domain_records",
                    ),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "inspect_standard_memory_settings_currentness",
                    return_value=SimpleNamespace(state="current"),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "list_sequential_agent_run_composition_presets",
                    return_value=SimpleNamespace(default=SimpleNamespace()),
                ),
            ):
                missing_domain_record_contract_source = inspect_onboarding(
                    home=home,
                    plugin_source_roots=(Path("plugins"),),
                )
            with (
                patch(
                    "branespace.app.services.onboarding.queries.list_plugins",
                    return_value=_ready_plugin_inventory(home),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "inspect_standard_memory_settings_currentness",
                    return_value=SimpleNamespace(state="current"),
                ),
            ):
                missing_sequential_default = inspect_onboarding(
                    home=home,
                    plugin_source_roots=(Path("plugins"),),
                )
            with (
                patch(
                    "branespace.app.services.onboarding.queries.list_plugins",
                    return_value=_ready_plugin_inventory(home, agentic_drift=True),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "inspect_standard_memory_settings_currentness",
                    return_value=SimpleNamespace(state="current"),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "list_sequential_agent_run_composition_presets",
                    return_value=SimpleNamespace(default=SimpleNamespace()),
                ),
            ):
                drifted = inspect_onboarding(
                    home=home,
                    plugin_source_roots=(Path("plugins"),),
                )
            with (
                patch(
                    "branespace.app.services.onboarding.queries.list_plugins",
                    return_value=_ready_plugin_inventory(home),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "inspect_standard_memory_settings_currentness",
                    return_value=SimpleNamespace(state="stale"),
                ),
                patch(
                    "branespace.app.services.onboarding.queries."
                    "list_sequential_agent_run_composition_presets",
                    return_value=SimpleNamespace(default=SimpleNamespace()),
                ),
            ):
                stale_memory_settings = inspect_onboarding(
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
        self.assertEqual(ready.readiness_state, "ready", ready.readiness_blockers)
        self.assertEqual(ready.readiness_blockers, ())
        self.assertFalse(ready.restart_required)
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in existing_home_before_tools_source.readiness_blockers
            ),
            (
                (
                    "ai.branespace.core.tools",
                    "source",
                    "source_not_discovered",
                ),
            ),
        )
        self.assertEqual(
            existing_home_before_tools_source.readiness_state,
            "repair_required",
        )
        self.assertFalse(existing_home_before_tools_source.restart_required)
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in missing_domain_record_contract_source.readiness_blockers
            ),
            (
                (
                    "ai.branespace.core.domain_records",
                    "source",
                    "source_not_discovered",
                ),
            ),
        )
        self.assertEqual(
            missing_domain_record_contract_source.readiness_state,
            "repair_required",
        )
        self.assertEqual(missing_sequential_default.readiness_state, "repair_required")
        self.assertIn(
            (
                "ai.branespace.core.agentic_engine",
                "runtime",
                "sequential_default_missing",
            ),
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in missing_sequential_default.readiness_blockers
            ),
        )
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
        self.assertEqual(stale_memory_settings.readiness_state, "repair_required")
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in stale_memory_settings.readiness_blockers
            ),
            (
                (
                    "ai.branespace.memory.local_vector",
                    "runtime",
                    "plugin_settings_release_stale",
                ),
            ),
        )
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
            initialize_selected_core(home)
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
        for key, plugin in (("anthropic", "anthropic"), ("google", "gemini")):
            self.assertEqual(providers[key].support_state, "supported")
            self.assertEqual(
                providers[key].model_provider_id, f"ai.branespace.provider.{plugin}.default"
            )
            self.assertIsNone(providers[key].embedding_provider_id)
            self.assertEqual(providers[key].suggested_model_ids, ())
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
            foundations["ai.branespace.core.domain_records"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.domain_records"].label,
            "Core domain-record contracts",
        )
        self.assertEqual(
            foundations["ai.branespace.core.relevance"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.relevance"].label,
            "Core relevance contracts",
        )
        self.assertEqual(
            foundations["ai.branespace.core.memory"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.computer_resources"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.tools"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.tools"].label,
            "Core image-generation and Web-search contracts",
        )
        self.assertEqual(
            foundations["ai.branespace.core.agentic_engine"].readiness_requirement,
            "runtime",
        )
        self.assertEqual(
            foundations["ai.branespace.relevance.local_vector"].readiness_requirement,
            "runtime",
        )
        self.assertEqual(
            foundations["ai.branespace.memory.local_vector"].readiness_requirement,
            "runtime",
        )
        self.assertEqual(
            foundations["ai.branespace.provider.computer.local_macos"].readiness_requirement,
            "runtime",
        )
        self.assertFalse(foundations["ai.branespace.core.agentic_engine"].source_discovered)
        self.assertFalse(foundations["ai.branespace.relevance.local_vector"].source_discovered)


def _ready_plugin_inventory(
    home: Path,
    *,
    agentic_drift: bool = False,
    omitted_plugin_id: str | None = None,
) -> PluginListResult:
    plugin_ids = (
        "ai.branespace.core.conversations",
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.artifacts",
        "ai.branespace.core.agentic_engine",
        "ai.branespace.core.computer_resources",
        "ai.branespace.core.domain_records",
        "ai.branespace.core.memory",
        "ai.branespace.core.models",
        "ai.branespace.core.relevance",
        "ai.branespace.core.spatial_semantics",
        "ai.branespace.core.tools",
        "ai.branespace.provider.ollama",
        "ai.branespace.provider.openai",
        "ai.branespace.provider.computer.local_macos",
        "ai.branespace.scheduler.local",
        "ai.branespace.memory.local_vector",
        "ai.branespace.relevance.local_vector",
    )
    source_only_plugin_ids = frozenset(
        {
            "ai.branespace.core.agent_runtime",
            "ai.branespace.core.artifacts",
            "ai.branespace.core.computer_resources",
            "ai.branespace.core.domain_records",
            "ai.branespace.core.memory",
            "ai.branespace.core.models",
            "ai.branespace.core.relevance",
            "ai.branespace.core.spatial_semantics",
            "ai.branespace.core.tools",
        }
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
            installed=plugin_id not in source_only_plugin_ids,
            lifecycle_version=(None if plugin_id in source_only_plugin_ids else "1.0.0"),
            lifecycle_state=(None if plugin_id in source_only_plugin_ids else "enabled"),
            enabled=plugin_id not in source_only_plugin_ids,
            activated=(
                plugin_id not in source_only_plugin_ids
                and not (agentic_drift and plugin_id == "ai.branespace.core.agentic_engine")
            ),
            activation_failure_code=(
                "activation_runtime_artifact_drift"
                if agentic_drift and plugin_id == "ai.branespace.core.agentic_engine"
                else None
            ),
            runtime_loaded=plugin_id not in source_only_plugin_ids,
        )
        for plugin_id in plugin_ids
        if plugin_id != omitted_plugin_id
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
