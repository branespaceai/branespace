from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.services.extensions.management.lifecycle import (
    PluginListEntry,
    PluginListResult,
)
from branespace.app.services.onboarding import inspect_onboarding
from branespace.app.services.onboarding.provider_catalog import (
    _read_onboarding_provider_policy_bytes,
    parse_onboarding_provider_policy,
)
from branespace.surfaces.http.features.onboarding.schemas import OnboardingResponse
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.support.substrate.home import initialized_home


class OnboardingStatusTests(unittest.TestCase):
    def test_first_run_recommendations_are_truthful_and_derive_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(tmpdir)
            result = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
                executable_lookup=lambda name: (
                    "/usr/local/bin/ollama" if name == "ollama" else None
                ),
            )
            doc = json.loads(_read_onboarding_provider_policy_bytes())
            doc["initial_preferences"].update(
                inference_provider_key="anthropic", embedding_provider_key="google"
            )
            with (
                patch(
                    "branespace.app.services.onboarding.queries.onboarding_provider_policy",
                    return_value=parse_onboarding_provider_policy(json.dumps(doc).encode()),
                ),
                AppOnboardingReader(
                    app_home=home,
                    plugin_source_roots=(Path("plugins"),),
                    runtime_loaded_plugin_ids=(),
                ) as reader,
            ):
                response = OnboardingResponse.from_result(reader.inspect())

        self.assertEqual(response.suggested_inference_provider_key, "anthropic")
        self.assertEqual(response.suggested_embedding_provider_key, "google")

        self.assertEqual(result.state, "needs_setup")
        self.assertFalse(result.has_default_preset)
        self.assertFalse(result.has_default_embedding_preset)
        self.assertEqual(result.schema_version, 7)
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
            self.assertEqual(
                providers[key].embedding_provider_id,
                "ai.branespace.provider.gemini.embedding" if key == "google" else None,
            )
            self.assertEqual(providers[key].suggested_model_ids, ())
        self.assertEqual(
            set(providers),
            {
                "openai",
                "anthropic",
                "google",
                "ollama",
                "vllm",
                "azure",
                "bedrock",
                "vertex",
                "cloudflare",
            },
        )
        self.assertEqual(providers["vllm"].kind, "local")
        self.assertEqual(providers["vllm"].model_provider_id, "ai.branespace.provider.vllm.local")
        self.assertEqual(
            providers["vllm"].embedding_provider_id, "ai.branespace.provider.vllm.embedding"
        )
        self.assertEqual(providers["vllm"].required_secret_names, ())
        self.assertEqual(providers["vllm"].suggested_base_url, "http://127.0.0.1:8000")
        self.assertEqual(providers["vllm"].suggested_model_ids, ())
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
        for plugin_id in (
            "ai.branespace.core.models",
            "ai.branespace.core.spatial_semantics",
            "ai.branespace.core.domain_records",
            "ai.branespace.core.relevance",
            "ai.branespace.core.memory",
            "ai.branespace.core.computer_resources",
            "ai.branespace.core.tools",
        ):
            self.assertEqual(foundations[plugin_id].readiness_requirement, "source", plugin_id)
        for plugin_id in (
            "ai.branespace.core.agentic_engine",
            "ai.branespace.relevance.local_vector",
            "ai.branespace.memory.local_vector",
            "ai.branespace.provider.computer.local_macos",
        ):
            self.assertEqual(foundations[plugin_id].readiness_requirement, "runtime", plugin_id)
        for plugin_id, label in (
            ("ai.branespace.core.domain_records", "Core domain-record contracts"),
            ("ai.branespace.core.relevance", "Core relevance contracts"),
            ("ai.branespace.core.tools", "Core image-generation and Web-search contracts"),
        ):
            self.assertEqual(foundations[plugin_id].label, label, plugin_id)
        self.assertFalse(foundations["ai.branespace.core.agentic_engine"].source_discovered)
        self.assertFalse(foundations["ai.branespace.relevance.local_vector"].source_discovered)


class OnboardingObservationTests(unittest.TestCase):
    def _open_storage(self) -> None:
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = self.enterContext(conversation_storage_scope(self.home))

    def inspect(self, **kwargs):
        return inspect_onboarding(
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=self.provider,
            executable_lookup=lambda _: None,
            **kwargs,
        )


def _ready_plugin_inventory(
    home: Path,
    *,
    agentic_drift: bool = False,
    omitted_plugin_id: str | None = None,
) -> PluginListResult:
    plugin_ids = (
        "ai.branespace.context.compaction",
        "ai.branespace.core.context_assembly",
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
            "ai.branespace.core.context_assembly",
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
