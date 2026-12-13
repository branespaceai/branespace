from __future__ import annotations

import unittest
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch, sentinel

from branespace.app.runtime.computer.platforms import resolve_local_computer_platform
from branespace.app.services.extensions.runtime import OnboardingRuntimeExpansionError
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetCommandOutcomeUnknown,
)
from branespace.app.services.onboarding import (
    OnboardingCommandError,
    OnboardingCommandOutcomeUnknown,
    apply_onboarding,
    compile_onboarding_plan,
    prepare_onboarding_provider,
)
from branespace.app.services.onboarding import commands as onboarding_commands
from branespace.app.services.onboarding.provider_catalog import onboarding_providers
from branespace.app.services.onboarding.storage import OnboardingStorage
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

COMMANDS = "branespace.app.services.onboarding.commands"

STANDARD_MEMORY_SETTINGS = "branespace.app.services.onboarding.standard_memory_settings"


class OnboardingCommandTests(unittest.TestCase):
    def test_plan_routes_requested_models_and_connection_inputs_by_role(self):
        expected_foundations = (
            "ai.branespace.core.context_assembly",
            "ai.branespace.context.compaction",
            "ai.branespace.core.conversations",
            "ai.branespace.core.artifacts",
            "ai.branespace.core.models",
            "ai.branespace.core.agent_runtime",
            "ai.branespace.core.memory",
            "ai.branespace.core.computer_resources",
            "ai.branespace.core.tools",
            "ai.branespace.core.spatial_semantics",
            "ai.branespace.core.domain_records",
            "ai.branespace.core.relevance",
            "ai.branespace.core.agentic_engine",
            "ai.branespace.memory.local_vector",
            "ai.branespace.scheduler.local",
            resolve_local_computer_platform().plugin_id,
            "ai.branespace.relevance.local_vector",
        )

        providers = onboarding_providers()
        by_key = {p.provider_key: p for p in providers}
        self.assertEqual(len(by_key), len(providers))
        for key, name in (("google", "gemini"), ("openai", "openai"), ("anthropic", "anthropic")):
            self.assertEqual(
                by_key[key].model_provider_id, f"ai.branespace.provider.{name}.default"
            )
        self.assertEqual(
            by_key["google"].embedding_provider_id, "ai.branespace.provider.gemini.embedding"
        )
        self.assertEqual(
            by_key["ollama"].embedding_provider_id, "ai.branespace.provider.ollama.embedding"
        )
        self.assertIsNone(by_key["anthropic"].embedding_provider_id)

        def settings(provider):
            return (
                {"organization_id": "org_test"}
                if provider.provider_key == "openai"
                else {"role_tag": provider.provider_key}
            )

        def secrets(provider):
            return {
                k: f"fixture-{provider.provider_key}-{k}" for k in provider.required_secret_names
            }

        for inf, emb in product(providers, repeat=2):
            with self.subTest(inference=inf.provider_key, embedding=emb.provider_key):
                inputs = dict(
                    inference_provider_key=inf.provider_key,
                    inference_model_id="account-discovered-future-model",
                    inference_settings=settings(inf),
                    inference_secret_values=secrets(inf),
                    embedding_provider_key=emb.provider_key,
                    embedding_model_id="local-embedding-model",
                    embedding_settings=settings(emb),
                    embedding_secret_values=secrets(emb),
                )
                if emb.embedding_provider_id is None:
                    with self.assertRaisesRegex(
                        OnboardingCommandError, "no shipped embedding runtime"
                    ):
                        compile_onboarding_plan(**inputs)
                    continue
                plan = compile_onboarding_plan(**inputs)
                self.assertEqual(plan.schema_version, 1)
                self.assertEqual(plan.inference_preset.model_id, inputs["inference_model_id"])
                self.assertEqual(
                    plan.embedding_preset.embedding_model_id, inputs["embedding_model_id"]
                )
                self.assertEqual(plan.inference_preset.model_provider_id, inf.model_provider_id)
                self.assertEqual(
                    plan.embedding_preset.embedding_provider_id, emb.embedding_provider_id
                )
                self.assertEqual(plan.inference_preset.model_provider_plugin_id, inf.plugin_id)
                self.assertEqual(plan.embedding_preset.embedding_provider_plugin_id, emb.plugin_id)
                expected = (inf,) if inf == emb else (inf, emb)
                self.assertEqual(
                    plan.required_plugin_ids,
                    (*expected_foundations, *(p.plugin_id for p in expected)),
                )
                self.assertEqual(len(plan.connections), len(expected))
                for connection, provider in zip(plan.connections, expected, strict=True):
                    self.assertEqual(connection.provider_keys, (provider.provider_key,))
                    self.assertEqual(connection.connection_type_id, provider.connection_type_id)
                    self.assertEqual(connection.settings, settings(provider))
                    self.assertEqual(
                        connection.required_secret_names, provider.required_secret_names
                    )
                    self.assertEqual(
                        connection.provided_secret_names, tuple(sorted(secrets(provider)))
                    )
                    for secret in secrets(provider).values():
                        self.assertNotIn(secret, repr(plan))
                if inf == emb:
                    inputs["embedding_settings"] = {k: "conflict" for k in settings(emb)}
                    with self.assertRaisesRegex(
                        OnboardingCommandError, "conflicting connection setting"
                    ):
                        compile_onboarding_plan(**inputs)

    def test_activation_failure_identifies_exact_plugin_for_review(self) -> None:
        plugin_id = "example.semantic_source"
        entry = plugin_entry(enabled=True, lifecycle_version="0.1.7")
        entry.activated = False
        with (
            patch(f"{COMMANDS}._current_plugin", return_value=entry),
            patch(f"{COMMANDS}._require_plugin_sources"),
            patch(
                f"{COMMANDS}.activate_plugin",
                return_value=SimpleNamespace(
                    activated=False,
                    failure_code="activation_manifest_invalid",
                    failure_detail="entrypoints must not be empty.",
                ),
            ),
            self.assertRaises(OnboardingCommandError) as caught,
        ):
            onboarding_commands._ensure_plugin_activated(
                home=None,
                roots=(),
                plugin_id=plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
            )
        self.assertEqual(caught.exception.failure_code, "activation_manifest_invalid")
        self.assertEqual(caught.exception.repair_plugin_ids, (plugin_id,))

    def test_enable_reconciles_a_changed_source_release_before_activation(self) -> None:
        before = plugin_entry(enabled=True, lifecycle_version="0.1.6")
        after_install = plugin_entry(enabled=False, lifecycle_version="0.1.7")
        with (
            patch(f"{COMMANDS}._require_plugin_sources"),
            patch(
                f"{COMMANDS}._current_plugin",
                side_effect=(before, after_install),
            ),
            patch(
                f"{COMMANDS}.install_plugin",
                return_value=SimpleNamespace(
                    release_replaced=True,
                    already_installed=False,
                ),
            ) as install,
            patch(f"{COMMANDS}.enable_plugin") as enable,
        ):
            changed = onboarding_commands._ensure_plugin_enabled(
                home=None,
                roots=(),
                plugin_id="ai.branespace.provider.openai",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
            )

        self.assertTrue(changed)
        install.assert_called_once()
        enable.assert_called_once()

    def test_enable_rechecks_an_exact_installed_release_without_mutation(self) -> None:
        current = plugin_entry(enabled=True, lifecycle_version="0.1.7")
        with (
            patch(f"{COMMANDS}._require_plugin_sources"),
            patch(
                f"{COMMANDS}._current_plugin",
                side_effect=(current, current),
            ),
            patch(
                f"{COMMANDS}.install_plugin",
                return_value=SimpleNamespace(
                    release_replaced=False,
                    already_installed=True,
                ),
            ) as install,
            patch(f"{COMMANDS}.enable_plugin") as enable,
        ):
            changed = onboarding_commands._ensure_plugin_enabled(
                home=None,
                roots=(),
                plugin_id="ai.branespace.provider.openai",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
            )

        self.assertFalse(changed)
        install.assert_called_once()
        enable.assert_not_called()

    def test_apply_uses_one_preflight_then_the_shared_mutation_services(self) -> None:
        lifecycle_calls: list[tuple[str, str]] = []

        def reconcile_source_only_plugin(**kwargs: object) -> bool:
            plugin_id = str(kwargs["plugin_id"])
            lifecycle_calls.append(("source", plugin_id))
            return plugin_id == "ai.branespace.core.models"

        def ensure_plugin_enabled(**kwargs: object) -> bool:
            lifecycle_calls.append(("enable", str(kwargs["plugin_id"])))
            return True

        def ensure_plugin_activated(**kwargs: object) -> bool:
            lifecycle_calls.append(("activate", str(kwargs["plugin_id"])))
            return True

        with (
            patch(f"{COMMANDS}._preflight_apply") as preflight,
            patch(
                f"{COMMANDS}._reconcile_source_only_plugin",
                side_effect=reconcile_source_only_plugin,
            ) as reconcile_source,
            patch(
                f"{COMMANDS}._ensure_plugin_enabled",
                side_effect=ensure_plugin_enabled,
            ) as ensure_enabled,
            patch(
                f"{COMMANDS}._ensure_plugin_activated",
                side_effect=ensure_plugin_activated,
            ) as ensure_activated,
            patch(f"{COMMANDS}._should_reuse_default", return_value=False),
            patch(
                f"{COMMANDS}.onboard_connection",
                side_effect=(
                    SimpleNamespace(connection_id="conn_openai"),
                    SimpleNamespace(connection_id="conn_ollama"),
                ),
            ) as onboard_connection,
            patch(f"{COMMANDS}._ensure_inference_preset", return_value="preset_test"),
            patch(
                f"{COMMANDS}._ensure_embedding_preset",
                return_value="embed_preset_test",
            ),
        ):
            result = apply_onboarding(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                inference_provider_key="openai",
                inference_model_id="gpt-5.5",
                inference_settings={},
                inference_secret_values={"api_key": "test-only-secret"},
                embedding_provider_key="ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                embedding_settings={},
                embedding_secret_values={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        preflight.assert_called_once()
        self.assertEqual(reconcile_source.call_count, 10)
        self.assertEqual(ensure_enabled.call_count, 9)
        self.assertEqual(ensure_activated.call_count, 9)
        computer = resolve_local_computer_platform().plugin_id
        self.assertEqual(
            lifecycle_calls,
            [
                ("source", "ai.branespace.core.context_assembly"),
                ("source", "ai.branespace.core.artifacts"),
                ("source", "ai.branespace.core.models"),
                ("source", "ai.branespace.core.agent_runtime"),
                ("source", "ai.branespace.core.memory"),
                ("source", "ai.branespace.core.computer_resources"),
                ("source", "ai.branespace.core.tools"),
                ("source", "ai.branespace.core.spatial_semantics"),
                ("source", "ai.branespace.core.domain_records"),
                ("source", "ai.branespace.core.relevance"),
                ("enable", "ai.branespace.context.compaction"),
                ("enable", "ai.branespace.core.conversations"),
                ("enable", "ai.branespace.core.agentic_engine"),
                ("enable", "ai.branespace.memory.local_vector"),
                ("enable", "ai.branespace.scheduler.local"),
                ("enable", computer),
                ("enable", "ai.branespace.relevance.local_vector"),
                ("enable", "ai.branespace.provider.openai"),
                ("enable", "ai.branespace.provider.ollama"),
                ("activate", "ai.branespace.context.compaction"),
                ("activate", "ai.branespace.core.conversations"),
                ("activate", "ai.branespace.core.agentic_engine"),
                ("activate", "ai.branespace.memory.local_vector"),
                ("activate", "ai.branespace.scheduler.local"),
                ("activate", computer),
                ("activate", "ai.branespace.relevance.local_vector"),
                ("activate", "ai.branespace.provider.openai"),
                ("activate", "ai.branespace.provider.ollama"),
            ],
        )
        self.assertEqual(onboard_connection.call_count, 2)
        self.assertEqual(result.state, "configured")
        self.assertTrue(result.restart_required)
        self.assertEqual(result.inference_preset_id, "preset_test")
        self.assertEqual(result.embedding_preset_id, "embed_preset_test")
        self.assertEqual(
            result.completed_steps[:20],
            (
                "source:ai.branespace.core.context_assembly",
                "source:ai.branespace.core.artifacts",
                "plugin:ai.branespace.core.models:disabled",
                "source:ai.branespace.core.models",
                "source:ai.branespace.core.agent_runtime",
                "source:ai.branespace.core.memory",
                "source:ai.branespace.core.computer_resources",
                "source:ai.branespace.core.tools",
                "source:ai.branespace.core.spatial_semantics",
                "source:ai.branespace.core.domain_records",
                "source:ai.branespace.core.relevance",
                "plugin:ai.branespace.context.compaction:enabled",
                "plugin:ai.branespace.core.conversations:enabled",
                "plugin:ai.branespace.core.agentic_engine:enabled",
                "plugin:ai.branespace.memory.local_vector:enabled",
                "plugin:ai.branespace.scheduler.local:enabled",
                f"plugin:{computer}:enabled",
                "plugin:ai.branespace.relevance.local_vector:enabled",
                "plugin:ai.branespace.provider.openai:enabled",
                "plugin:ai.branespace.provider.ollama:enabled",
            ),
        )

    def test_prepare_provider_reconciles_lifecycle_and_connection_without_importing(self) -> None:
        with (
            patch(f"{COMMANDS}._preflight_provider_preparation") as preflight,
            patch(f"{COMMANDS}._ensure_plugin_enabled", return_value=True) as enable,
            patch(f"{COMMANDS}._ensure_plugin_activated", return_value=True) as activate,
            patch(f"{COMMANDS}._should_reuse_default", return_value=False),
            patch(
                f"{COMMANDS}.onboard_connection",
                return_value=SimpleNamespace(connection_id="conn_ollama"),
            ) as onboard,
        ):
            result = prepare_onboarding_provider(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                provider_key="ollama",
                settings={"base_url": "http://127.0.0.1:11434"},
                secret_values={},
                runtime_loaded_plugin_ids=(),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        preflight.assert_called_once()
        enable.assert_called_once()
        activate.assert_called_once()
        onboard.assert_called_once()
        self.assertEqual(result.state, "prepared")
        self.assertTrue(result.restart_required)
        self.assertEqual(
            result.completed_steps,
            (
                "plugin:ai.branespace.provider.ollama:enabled",
                "plugin:ai.branespace.provider.ollama:activated",
                "connection:conn_ollama",
            ),
        )

    def test_prepare_provider_requires_restart_when_activation_is_durable_but_not_loaded(
        self,
    ) -> None:
        with (
            patch(f"{COMMANDS}._preflight_provider_preparation"),
            patch(f"{COMMANDS}._ensure_plugin_enabled", return_value=False),
            patch(f"{COMMANDS}._ensure_plugin_activated", return_value=False),
            patch(f"{COMMANDS}._should_reuse_default", return_value=True),
            patch(f"{COMMANDS}.onboard_connection") as onboard,
        ):
            result = prepare_onboarding_provider(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                provider_key="ollama",
                settings={},
                secret_values={},
                runtime_loaded_plugin_ids=(),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertTrue(result.restart_required)
        self.assertIn(
            "connection:ai.branespace.provider.ollama.connection.runtime:reused",
            result.completed_steps,
        )
        onboard.assert_not_called()

    def test_prepare_runtime_failure_does_not_store_a_connection(self) -> None:
        with (
            patch(f"{COMMANDS}._preflight_provider_preparation"),
            patch(f"{COMMANDS}.require_current_onboarding_runtime"),
            patch(f"{COMMANDS}._ensure_plugin_enabled", return_value=False),
            patch(f"{COMMANDS}._ensure_plugin_activated", return_value=False),
            patch(
                f"{COMMANDS}.expand_mounted_onboarding_runtime",
                side_effect=OnboardingRuntimeExpansionError("runtime rejected"),
            ),
            patch(f"{COMMANDS}.onboard_connection") as onboard,
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            prepare_onboarding_provider(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                provider_key="openai",
                settings={},
                secret_values={"api_key": "test-only-secret"},
                runtime_loaded_plugin_ids=(),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                mounted_runtime=SimpleNamespace(),
            )

        onboard.assert_not_called()
        self.assertNotIn("connection:", " ".join(raised.exception.completed_steps))
        self.assertEqual(raised.exception.failure_code, "runtime_expansion_unavailable")

    def test_apply_runtime_failure_does_not_store_connections_or_presets(self) -> None:
        with (
            patch(f"{COMMANDS}._preflight_apply"),
            patch(f"{COMMANDS}.require_current_onboarding_runtime"),
            patch(f"{COMMANDS}._reconcile_source_only_plugin", return_value=False),
            patch(f"{COMMANDS}._ensure_plugin_enabled", return_value=False),
            patch(f"{COMMANDS}._ensure_plugin_activated", return_value=False),
            patch(
                f"{COMMANDS}.expand_mounted_onboarding_runtime",
                side_effect=OnboardingRuntimeExpansionError("runtime rejected"),
            ),
            patch(f"{COMMANDS}.onboard_connection") as onboard,
            patch(f"{COMMANDS}._ensure_inference_preset") as inference_preset,
            patch(f"{COMMANDS}._ensure_embedding_preset") as embedding_preset,
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            apply_onboarding(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                inference_provider_key="openai",
                inference_model_id="gpt-5.5",
                inference_settings={},
                inference_secret_values={"api_key": "test-only-secret"},
                embedding_provider_key="ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                embedding_settings={},
                embedding_secret_values={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                mounted_runtime=SimpleNamespace(),
            )

        onboard.assert_not_called()
        inference_preset.assert_not_called()
        embedding_preset.assert_not_called()
        self.assertNotIn("connection:", " ".join(raised.exception.completed_steps))
        self.assertEqual(raised.exception.failure_code, "runtime_expansion_unavailable")

    def test_prepare_provider_rejects_missing_secret_before_lifecycle_mutation(self) -> None:
        with (
            patch(f"{COMMANDS}._require_plugin_sources"),
            patch(
                f"{COMMANDS}.resolve_global_default_connection",
                return_value=SimpleNamespace(available=False),
            ),
            patch(f"{COMMANDS}._ensure_plugin_enabled") as enable,
            patch(f"{COMMANDS}._ensure_plugin_activated") as activate,
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            prepare_onboarding_provider(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                provider_key="openai",
                settings={},
                secret_values={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertIn("requires secret input", str(raised.exception))
        self.assertEqual(raised.exception.failure_code, "provider_credentials_required")
        enable.assert_not_called()
        activate.assert_not_called()

    def test_unknown_late_effect_preserves_steps_and_is_never_replayed(self) -> None:
        embedding = patch(
            f"{COMMANDS}._ensure_embedding_preset",
            side_effect=ModelEmbeddingTargetPresetCommandOutcomeUnknown("unknown"),
        )
        with (
            patch(f"{COMMANDS}._preflight_apply"),
            patch(f"{COMMANDS}._reconcile_source_only_plugin", return_value=False),
            patch(f"{COMMANDS}._ensure_plugin_enabled", return_value=False),
            patch(f"{COMMANDS}._ensure_plugin_activated", return_value=False),
            patch(f"{COMMANDS}._should_reuse_default", return_value=False),
            patch(
                f"{COMMANDS}.onboard_connection",
                side_effect=(
                    SimpleNamespace(connection_id="conn_openai"),
                    SimpleNamespace(connection_id="conn_ollama"),
                ),
            ),
            patch(f"{COMMANDS}._ensure_inference_preset", return_value="preset_test"),
            embedding as ensure_embedding,
            self.assertRaises(OnboardingCommandOutcomeUnknown) as raised,
        ):
            apply_onboarding(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                inference_provider_key="openai",
                inference_model_id="gpt-5.5",
                inference_settings={},
                inference_secret_values={"api_key": "test-only-secret"},
                embedding_provider_key="ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                embedding_settings={},
                embedding_secret_values={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertEqual(ensure_embedding.call_count, 1)
        self.assertIn("inference_preset:preset_test", raised.exception.completed_steps)
        self.assertNotIn("embed_preset", " ".join(raised.exception.completed_steps))

    def test_partial_local_failure_keeps_prior_completed_steps(self) -> None:
        with (
            patch(f"{COMMANDS}._preflight_apply"),
            patch(f"{COMMANDS}._reconcile_source_only_plugin", return_value=False),
            patch(f"{COMMANDS}._ensure_plugin_enabled", return_value=False),
            patch(
                f"{COMMANDS}._ensure_plugin_activated",
                side_effect=(
                    False,
                    OnboardingCommandError(
                        "activation failed",
                        failure_code="activation_runtime_artifact_drift",
                    ),
                ),
            ),
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            apply_onboarding(
                storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                home=None,
                plugin_source_roots=(),
                inference_provider_key="openai",
                inference_model_id="gpt-5.5",
                inference_settings={},
                inference_secret_values={"api_key": "test-only-secret"},
                embedding_provider_key="ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                embedding_settings={},
                embedding_secret_values={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertEqual(
            raised.exception.completed_steps,
            (
                "source:ai.branespace.core.context_assembly",
                "source:ai.branespace.core.artifacts",
                "source:ai.branespace.core.models",
                "source:ai.branespace.core.agent_runtime",
                "source:ai.branespace.core.memory",
                "source:ai.branespace.core.computer_resources",
                "source:ai.branespace.core.tools",
                "source:ai.branespace.core.spatial_semantics",
                "source:ai.branespace.core.domain_records",
                "source:ai.branespace.core.relevance",
                "plugin:ai.branespace.context.compaction:enabled",
                "plugin:ai.branespace.core.conversations:enabled",
                "plugin:ai.branespace.core.agentic_engine:enabled",
                "plugin:ai.branespace.memory.local_vector:enabled",
                "plugin:ai.branespace.scheduler.local:enabled",
                f"plugin:{resolve_local_computer_platform().plugin_id}:enabled",
                "plugin:ai.branespace.relevance.local_vector:enabled",
                "plugin:ai.branespace.provider.openai:enabled",
                "plugin:ai.branespace.provider.ollama:enabled",
                "plugin:ai.branespace.context.compaction:activated",
            ),
        )
        self.assertEqual(
            raised.exception.failure_code,
            "activation_runtime_artifact_drift",
        )


def plugin_entry(*, enabled: bool, lifecycle_version: str) -> SimpleNamespace:
    return SimpleNamespace(
        source_version="0.1.7",
        source_manifest_digest="sha256:" + "a" * 64,
        lifecycle_version=lifecycle_version,
        lifecycle_state="enabled" if enabled else "installed",
        installed=True,
        enabled=enabled,
    )


if __name__ == "__main__":
    unittest.main()
