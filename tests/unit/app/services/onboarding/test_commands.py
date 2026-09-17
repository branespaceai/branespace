from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.composition_option_values import (
    SequentialRunCompositionOptionsState,
)
from branespace.app.services.model_embedding_target_presets import (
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
from branespace.app.services.onboarding.standard_memory_settings import (
    inspect_standard_memory_settings_currentness,
)
from branespace.app.services.onboarding.standard_sequential_preset_identity import (
    standard_sequential_preset_id,
)
from branespace.app.services.plugin_management.settings import (
    PluginSettingsNotFoundError,
    PluginSettingsQueryError,
)
from branespace.app.services.plugin_runtime import OnboardingRuntimeExpansionError
from branespace.app.services.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetQueryNotFound,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

COMMANDS = "branespace.app.services.onboarding.commands"
STANDARD_MEMORY_SETTINGS = "branespace.app.services.onboarding.standard_memory_settings"


class OnboardingCommandTests(unittest.TestCase):
    def test_standard_memory_settings_currentness_reports_missing_snapshot(self) -> None:
        with (
            patch(
                f"{STANDARD_MEMORY_SETTINGS}.get_plugin_settings",
                side_effect=PluginSettingsNotFoundError("missing"),
            ),
            patch(
                f"{STANDARD_MEMORY_SETTINGS}.resolve_activated_plugin_settings_schema"
            ) as resolve_schema,
        ):
            currentness = inspect_standard_memory_settings_currentness(
                home=None,
                plugin_source_roots=(Path("plugins"),),
            )

        self.assertEqual(currentness.state, "missing")
        self.assertIsNone(currentness.snapshot)
        resolve_schema.assert_not_called()

    def test_standard_memory_settings_currentness_surfaces_query_failure(self) -> None:
        failure = PluginSettingsQueryError("unavailable")
        with (
            patch(
                f"{STANDARD_MEMORY_SETTINGS}.get_plugin_settings",
                side_effect=failure,
            ),
            self.assertRaises(PluginSettingsQueryError) as raised,
        ):
            inspect_standard_memory_settings_currentness(
                home=None,
                plugin_source_roots=(Path("plugins"),),
            )

        self.assertIs(raised.exception, failure)

    def test_standard_memory_settings_currentness_is_release_bound(self) -> None:
        schema = SimpleNamespace(
            plugin_id="ai.branespace.memory.local_vector",
            plugin_version="0.2.3",
            manifest_digest="sha256:" + "a" * 64,
        )
        for snapshot_version, snapshot_digest, expected_state in (
            ("0.2.3", "sha256:" + "a" * 64, "current"),
            ("0.2.1", "sha256:" + "a" * 64, "stale"),
            ("0.2.3", "sha256:" + "b" * 64, "stale"),
        ):
            with self.subTest(
                snapshot_version=snapshot_version,
                snapshot_digest=snapshot_digest,
            ):
                snapshot = SimpleNamespace(
                    plugin_id="ai.branespace.memory.local_vector",
                    plugin_version=snapshot_version,
                    manifest_digest=snapshot_digest,
                )
                with (
                    patch(
                        f"{STANDARD_MEMORY_SETTINGS}.get_plugin_settings",
                        return_value=SimpleNamespace(snapshot=snapshot),
                    ),
                    patch(
                        f"{STANDARD_MEMORY_SETTINGS}.resolve_activated_plugin_settings_schema",
                        return_value=schema,
                    ),
                ):
                    currentness = inspect_standard_memory_settings_currentness(
                        home=None,
                        plugin_source_roots=(Path("plugins"),),
                    )

                self.assertEqual(currentness.state, expected_state)
                self.assertIs(currentness.snapshot, snapshot)

    def test_standard_sequential_preset_identity_is_derived_from_inference_identity(
        self,
    ) -> None:
        self.assertEqual(
            standard_sequential_preset_id(f"preset_{'d' * 32}"),
            "preset_9beb5fbf6e6a5735958c9696014ceb5f",
        )

    def test_plan_keeps_inference_and_embedding_providers_independent(self) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={"organization_id": "org_test"},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={"base_url": "http://127.0.0.1:11434"},
            embedding_secret_values={},
        )

        self.assertEqual(plan.schema_version, 1)
        self.assertEqual(
            plan.required_plugin_ids[:13],
            (
                "ai.branespace.core.conversations",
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
                "ai.branespace.provider.computer.local_macos",
                "ai.branespace.relevance.local_vector",
            ),
        )
        self.assertEqual(
            plan.inference_preset.model_provider_id,
            "ai.branespace.provider.openai.default",
        )
        self.assertEqual(
            plan.embedding_preset.embedding_provider_id,
            "ai.branespace.provider.ollama.embedding",
        )
        self.assertEqual(len(plan.connections), 2)
        self.assertEqual(plan.connections[0].provided_secret_names, ("api_key",))
        self.assertNotIn("test-only-secret", repr(plan))

    def test_plan_merges_two_roles_that_share_one_connection(self) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={"organization_id": "org_test"},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="openai",
            embedding_model_id="text-embedding-3-small",
            embedding_settings={"organization_id": "org_test"},
            embedding_secret_values={"api_key": "test-only-secret"},
        )

        self.assertEqual(len(plan.connections), 1)
        self.assertEqual(plan.connections[0].provider_keys, ("openai",))
        self.assertEqual(plan.connections[0].settings, {"organization_id": "org_test"})

    def test_enable_reconciles_a_changed_source_release_before_activation(self) -> None:
        before = plugin_entry(enabled=True, lifecycle_version="0.1.6")
        after_install = plugin_entry(enabled=False, lifecycle_version="0.1.7")
        with (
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
        self.assertEqual(reconcile_source.call_count, 8)
        self.assertEqual(ensure_enabled.call_count, 7)
        self.assertEqual(ensure_activated.call_count, 7)
        self.assertEqual(
            lifecycle_calls,
            [
                ("source", "ai.branespace.core.models"),
                ("source", "ai.branespace.core.agent_runtime"),
                ("source", "ai.branespace.core.memory"),
                ("source", "ai.branespace.core.computer_resources"),
                ("source", "ai.branespace.core.tools"),
                ("source", "ai.branespace.core.spatial_semantics"),
                ("source", "ai.branespace.core.domain_records"),
                ("source", "ai.branespace.core.relevance"),
                ("enable", "ai.branespace.core.conversations"),
                ("enable", "ai.branespace.core.agentic_engine"),
                ("enable", "ai.branespace.memory.local_vector"),
                ("enable", "ai.branespace.provider.computer.local_macos"),
                ("enable", "ai.branespace.relevance.local_vector"),
                ("enable", "ai.branespace.provider.openai"),
                ("enable", "ai.branespace.provider.ollama"),
                ("activate", "ai.branespace.core.conversations"),
                ("activate", "ai.branespace.core.agentic_engine"),
                ("activate", "ai.branespace.memory.local_vector"),
                ("activate", "ai.branespace.provider.computer.local_macos"),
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
            result.completed_steps[:16],
            (
                "plugin:ai.branespace.core.models:disabled",
                "source:ai.branespace.core.models",
                "source:ai.branespace.core.agent_runtime",
                "source:ai.branespace.core.memory",
                "source:ai.branespace.core.computer_resources",
                "source:ai.branespace.core.tools",
                "source:ai.branespace.core.spatial_semantics",
                "source:ai.branespace.core.domain_records",
                "source:ai.branespace.core.relevance",
                "plugin:ai.branespace.core.conversations:enabled",
                "plugin:ai.branespace.core.agentic_engine:enabled",
                "plugin:ai.branespace.memory.local_vector:enabled",
                "plugin:ai.branespace.provider.computer.local_macos:enabled",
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
                home=None,
                plugin_source_roots=(),
                provider_key="openai",
                settings={},
                secret_values={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertIn("requires secret input", str(raised.exception))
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
                "source:ai.branespace.core.models",
                "source:ai.branespace.core.agent_runtime",
                "source:ai.branespace.core.memory",
                "source:ai.branespace.core.computer_resources",
                "source:ai.branespace.core.tools",
                "source:ai.branespace.core.spatial_semantics",
                "source:ai.branespace.core.domain_records",
                "source:ai.branespace.core.relevance",
                "plugin:ai.branespace.core.conversations:enabled",
                "plugin:ai.branespace.core.agentic_engine:enabled",
                "plugin:ai.branespace.memory.local_vector:enabled",
                "plugin:ai.branespace.provider.computer.local_macos:enabled",
                "plugin:ai.branespace.relevance.local_vector:enabled",
                "plugin:ai.branespace.provider.openai:enabled",
                "plugin:ai.branespace.provider.ollama:enabled",
                "plugin:ai.branespace.core.conversations:activated",
            ),
        )
        self.assertEqual(
            raised.exception.failure_code,
            "activation_runtime_artifact_drift",
        )

    def test_standard_memory_settings_follow_selected_inference_and_embedding(
        self,
    ) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        runtime_snapshot = object()
        mounted_runtime = SimpleNamespace(loading_result=runtime_snapshot)
        with (
            patch(
                f"{COMMANDS}.inspect_standard_memory_settings_currentness",
                return_value=SimpleNamespace(state="missing", snapshot=None),
            ),
            patch(
                f"{COMMANDS}.replace_plugin_settings",
                return_value=SimpleNamespace(revision="settings_revision"),
            ) as replace,
        ):
            revision = onboarding_commands._ensure_standard_memory_settings(
                home=None,
                roots=(),
                plan=plan,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=mounted_runtime,
            )

        self.assertEqual(revision, "settings_revision")
        self.assertEqual(
            replace.call_args.kwargs["settings"],
            {
                "retention_target": {
                    "provider_id": "ai.branespace.provider.openai.default",
                    "model_id": "gpt-5.5",
                },
                "embedding_target": {
                    "provider_id": "ai.branespace.provider.ollama.embedding",
                    "model_id": "pplx-embed-context-v1-4B",
                },
            },
        )
        self.assertIs(replace.call_args.kwargs["runtime_snapshot"], runtime_snapshot)

    def test_standard_memory_settings_reuse_requires_current_release_identity(
        self,
    ) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        desired = {
            "retention_target": {
                "provider_id": "ai.branespace.provider.openai.default",
                "model_id": "gpt-5.5",
            },
            "embedding_target": {
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "model_id": "pplx-embed-context-v1-4B",
            },
        }
        current = SimpleNamespace(revision="settings_revision", settings=desired)
        with (
            patch(
                f"{COMMANDS}.inspect_standard_memory_settings_currentness",
                return_value=SimpleNamespace(state="current", snapshot=current),
            ),
            patch(f"{COMMANDS}.replace_plugin_settings") as replace,
        ):
            revision = onboarding_commands._ensure_standard_memory_settings(
                home=None,
                roots=(),
                plan=plan,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(loading_result=object()),
            )

        self.assertEqual(revision, "settings_revision")
        replace.assert_not_called()

    def test_standard_memory_settings_cas_rebinds_identical_stale_release(
        self,
    ) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        desired = {
            "retention_target": {
                "provider_id": "ai.branespace.provider.openai.default",
                "model_id": "gpt-5.5",
            },
            "embedding_target": {
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "model_id": "pplx-embed-context-v1-4B",
            },
        }
        stale = SimpleNamespace(revision="stale_revision", settings=desired)
        runtime_snapshot = object()
        with (
            patch(
                f"{COMMANDS}.inspect_standard_memory_settings_currentness",
                return_value=SimpleNamespace(state="stale", snapshot=stale),
            ),
            patch(
                f"{COMMANDS}.replace_plugin_settings",
                return_value=SimpleNamespace(revision="current_revision"),
            ) as replace,
        ):
            revision = onboarding_commands._ensure_standard_memory_settings(
                home=None,
                roots=(Path("plugins"),),
                plan=plan,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(loading_result=runtime_snapshot),
            )

        self.assertEqual(revision, "current_revision")
        replace.assert_called_once_with(
            home=None,
            plugin_source_roots=(Path("plugins"),),
            plugin_id="ai.branespace.memory.local_vector",
            settings=desired,
            expected_revision="stale_revision",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
            runtime_snapshot=runtime_snapshot,
        )

    def test_standard_sequential_profile_uses_managed_identity_not_custom_shape(
        self,
    ) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        computer_selection_id = ComputerSelectionId("sha256:" + "1" * 64)
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id="ai.branespace.provider.openai.default",
                    model_id="gpt-5.5",
                ),
            ),
            memory_bound_options=(
                SimpleNamespace(
                    memory_plugin_id="ai.branespace.memory.local_vector",
                    memory_recall_provider_id=("ai.branespace.memory.local_vector.recall"),
                    memory_observe_provider_id=("ai.branespace.memory.local_vector.observe"),
                    memory_scope_id="default",
                ),
            ),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=computer_selection_id,
                    resource_reference="11111111-1111-4111-8111-111111111111",
                ),
            ),
        )
        inference_preset_id = f"preset_{'d' * 32}"
        managed_preset_id = standard_sequential_preset_id(inference_preset_id)
        preset = SimpleNamespace(
            preset_id=managed_preset_id,
            revision="sequential_revision",
        )
        custom = SimpleNamespace(
            preset_id=f"preset_{'e' * 32}",
            revision=f"rev_{'e' * 32}",
            status="active",
            family="agent.run.composition_preset.sequential_trusted_host.v2",
            agent_provider_id=(
                "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
            ),
            agent_provider_plugin_id="ai.branespace.core.agentic_engine",
            model_provider_id="ai.branespace.provider.openai.default",
            model_provider_plugin_id="ai.branespace.provider.openai",
            model_id="gpt-5.5",
            memory_mode="bound",
            memory_plugin_id="ai.branespace.memory.local_vector",
            memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
            memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
            memory_scope_id="default",
            computer_resource_reference="11111111-1111-4111-8111-111111111111",
            image_generation_provider_id=("ai.branespace.provider.openai.image_generation"),
            image_generation_provider_plugin_id="ai.branespace.provider.openai",
            image_generation_model_id="gpt-5.5",
            web_search_provider_id="ai.branespace.provider.openai.web_search",
            web_search_provider_plugin_id="ai.branespace.provider.openai",
            web_search_model_id="gpt-5.5",
        )
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ) as query,
            patch(
                f"{COMMANDS}.get_sequential_agent_run_composition_preset",
                side_effect=SequentialAgentRunCompositionPresetQueryNotFound("missing"),
            ),
            patch(
                f"{COMMANDS}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    presets=(custom,),
                    default=SimpleNamespace(
                        preset_id=custom.preset_id,
                        preset_revision=custom.revision,
                    ),
                ),
            ) as list_presets,
            patch(
                f"{COMMANDS}.resolve_standard_agent_tool_selections",
                return_value={
                    "image_generation_provider_id": (
                        "ai.branespace.provider.openai.image_generation"
                    ),
                    "image_generation_provider_plugin_id": ("ai.branespace.provider.openai"),
                    "image_generation_model_id": "gpt-5.5",
                    "web_search_provider_id": "ai.branespace.provider.openai.web_search",
                    "web_search_provider_plugin_id": "ai.branespace.provider.openai",
                    "web_search_model_id": "gpt-5.5",
                },
            ) as resolve_tools,
            patch(
                f"{COMMANDS}.create_sequential_agent_run_composition_preset_v5",
                return_value=SimpleNamespace(preset=preset),
            ) as create,
            patch(f"{COMMANDS}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            preset_id = onboarding_commands._ensure_standard_sequential_preset(
                home=None,
                roots=(),
                plan=plan,
                inference_preset_id=inference_preset_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(),
            )

        self.assertEqual(preset_id, managed_preset_id)
        self.assertEqual(
            query.call_args.kwargs["agent_provider_id"],
            "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host",
        )
        self.assertEqual(create.call_args.kwargs["memory_mode"], "bound")
        resolve_tools.assert_called_once_with(
            home=None,
            plugin_source_roots=(),
            mounted_runtime=unittest.mock.ANY,
            model_provider_plugin_id="ai.branespace.provider.openai",
            model_id="gpt-5.5",
        )
        self.assertEqual(
            create.call_args.kwargs["image_generation_provider_id"],
            "ai.branespace.provider.openai.image_generation",
        )
        self.assertEqual(
            create.call_args.kwargs["image_generation_model_id"],
            "gpt-5.5",
        )
        self.assertEqual(
            create.call_args.kwargs["web_search_provider_id"],
            "ai.branespace.provider.openai.web_search",
        )
        self.assertEqual(
            create.call_args.kwargs["computer_selection_id"],
            computer_selection_id,
        )
        self.assertEqual(create.call_args.kwargs["preset_id_factory"](), managed_preset_id)
        list_presets.assert_called_once_with(home=None, limit=1)
        set_default.assert_called_once_with(
            home=None,
            preset_id=managed_preset_id,
            expected_revision="sequential_revision",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
        )

    def test_standard_sequential_profile_rejects_ambiguous_computer_options(self) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id="ai.branespace.provider.openai.default",
                    model_id="gpt-5.5",
                ),
            ),
            memory_bound_options=(
                SimpleNamespace(
                    memory_plugin_id="ai.branespace.memory.local_vector",
                    memory_recall_provider_id=("ai.branespace.memory.local_vector.recall"),
                    memory_observe_provider_id=("ai.branespace.memory.local_vector.observe"),
                    memory_scope_id="default",
                ),
            ),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=ComputerSelectionId("sha256:" + "1" * 64),
                    resource_reference="11111111-1111-4111-8111-111111111111",
                ),
                SimpleNamespace(
                    computer_selection_id=ComputerSelectionId("sha256:" + "2" * 64),
                    resource_reference="22222222-2222-4222-8222-222222222222",
                ),
            ),
        )

        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ),
            patch(f"{COMMANDS}.resolve_standard_agent_tool_selections") as resolve_tools,
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            onboarding_commands._ensure_standard_sequential_preset(
                home=None,
                roots=(),
                plan=plan,
                inference_preset_id=f"preset_{'d' * 32}",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(),
            )

        self.assertEqual(raised.exception.failure_code, "runtime_composition_unavailable")
        resolve_tools.assert_not_called()

    def test_standard_sequential_profile_replaces_only_its_managed_identity(
        self,
    ) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        inference_preset_id = f"preset_{'d' * 32}"
        managed_preset_id = standard_sequential_preset_id(inference_preset_id)
        computer_selection_id = ComputerSelectionId("sha256:" + "2" * 64)
        current = SimpleNamespace(
            preset_id=managed_preset_id,
            display_name="My local research agent",
            agent_provider_id=(
                "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
            ),
            agent_provider_plugin_id="ai.branespace.core.agentic_engine",
            model_provider_id="ai.branespace.provider.openai.default",
            model_provider_plugin_id="ai.branespace.provider.openai",
            model_id="legacy-model",
            memory_mode="bound",
            memory_plugin_id="ai.branespace.memory.local_vector",
            memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
            memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
            memory_scope_id="default",
            computer_resource_reference="11111111-1111-4111-8111-111111111111",
            image_generation_provider_id=None,
            image_generation_provider_plugin_id=None,
            image_generation_model_id=None,
            web_search_provider_id="legacy.search",
            web_search_provider_plugin_id="legacy.plugin",
            web_search_model_id="legacy-model",
            family="agent.run.composition_preset.sequential_trusted_host.v4",
            revision=f"rev_{'a' * 32}",
            status="active",
        )
        updated = SimpleNamespace(
            **{
                **vars(current),
                "computer_selection_id": computer_selection_id.value,
                "family": "agent.run.composition_preset.sequential_trusted_host.v5",
                "revision": f"rev_{'b' * 32}",
            }
        )
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id="ai.branespace.provider.openai.default",
                    model_id="gpt-5.5",
                ),
            ),
            memory_bound_options=(
                SimpleNamespace(
                    memory_plugin_id="ai.branespace.memory.local_vector",
                    memory_recall_provider_id=("ai.branespace.memory.local_vector.recall"),
                    memory_observe_provider_id=("ai.branespace.memory.local_vector.observe"),
                    memory_scope_id="default",
                ),
            ),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=computer_selection_id,
                    resource_reference="22222222-2222-4222-8222-222222222222",
                ),
            ),
        )
        empty_tools = {
            "image_generation_provider_id": None,
            "image_generation_provider_plugin_id": None,
            "image_generation_model_id": None,
            "web_search_provider_id": None,
            "web_search_provider_plugin_id": None,
            "web_search_model_id": None,
        }

        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ),
            patch(
                f"{COMMANDS}.resolve_standard_agent_tool_selections",
                return_value=empty_tools,
            ),
            patch(
                f"{COMMANDS}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{COMMANDS}._resolve_managed_v4_computer_selection_from_lineage",
                return_value=computer_selection_id,
            ) as resolve_legacy_selection,
            patch(
                f"{COMMANDS}.replace_sequential_agent_run_composition_preset_family_v5",
                return_value=SimpleNamespace(preset=updated),
            ) as replace_v5,
            patch(f"{COMMANDS}.create_sequential_agent_run_composition_preset_v5") as create,
            patch(
                f"{COMMANDS}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    default=SimpleNamespace(
                        preset_id=current.preset_id,
                        preset_revision=current.revision,
                    )
                ),
            ),
            patch(f"{COMMANDS}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            preset_id = onboarding_commands._ensure_standard_sequential_preset(
                home=None,
                roots=(),
                plan=plan,
                inference_preset_id=inference_preset_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(),
            )

        self.assertEqual(preset_id, managed_preset_id)
        create.assert_not_called()
        self.assertEqual(
            replace_v5.call_args.kwargs["expected_revision"],
            current.revision,
        )
        self.assertEqual(
            replace_v5.call_args.kwargs["computer_selection_id"],
            computer_selection_id,
        )
        self.assertEqual(
            replace_v5.call_args.kwargs["display_name"],
            current.display_name,
        )
        self.assertEqual(
            replace_v5.call_args.kwargs["model_id"],
            current.model_id,
        )
        self.assertEqual(
            replace_v5.call_args.kwargs["web_search_provider_id"],
            current.web_search_provider_id,
        )
        resolve_legacy_selection.assert_called_once_with(
            home=None,
            preset_id=current.preset_id,
            preset_revision=current.revision,
            computer_resource_reference=current.computer_resource_reference,
        )
        set_default.assert_not_called()

    def test_standard_sequential_profile_leaves_unproven_v4_unchanged(self) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        inference_preset_id = f"preset_{'d' * 32}"
        managed_preset_id = standard_sequential_preset_id(inference_preset_id)
        current = SimpleNamespace(
            preset_id=managed_preset_id,
            display_name="Agent — gpt-5.5",
            agent_provider_id=(
                "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
            ),
            agent_provider_plugin_id="ai.branespace.core.agentic_engine",
            model_provider_id="ai.branespace.provider.openai.default",
            model_provider_plugin_id="ai.branespace.provider.openai",
            model_id="gpt-5.5",
            memory_mode="bound",
            memory_plugin_id="ai.branespace.memory.local_vector",
            memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
            memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
            memory_scope_id="default",
            computer_resource_reference="11111111-1111-4111-8111-111111111111",
            image_generation_provider_id=None,
            image_generation_provider_plugin_id=None,
            image_generation_model_id=None,
            web_search_provider_id=None,
            web_search_provider_plugin_id=None,
            web_search_model_id=None,
            family="agent.run.composition_preset.sequential_trusted_host.v4",
            revision=f"rev_{'a' * 32}",
            status="active",
        )
        computer_selection_id = ComputerSelectionId("sha256:" + "2" * 64)
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id="ai.branespace.provider.openai.default",
                    model_id="gpt-5.5",
                ),
            ),
            memory_bound_options=(
                SimpleNamespace(
                    memory_plugin_id="ai.branespace.memory.local_vector",
                    memory_recall_provider_id=("ai.branespace.memory.local_vector.recall"),
                    memory_observe_provider_id=("ai.branespace.memory.local_vector.observe"),
                    memory_scope_id="default",
                ),
            ),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=computer_selection_id,
                    resource_reference="22222222-2222-4222-8222-222222222222",
                ),
            ),
        )

        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ),
            patch(
                f"{COMMANDS}.resolve_standard_agent_tool_selections",
                return_value={
                    "image_generation_provider_id": None,
                    "image_generation_provider_plugin_id": None,
                    "image_generation_model_id": None,
                    "web_search_provider_id": None,
                    "web_search_provider_plugin_id": None,
                    "web_search_model_id": None,
                },
            ),
            patch(
                f"{COMMANDS}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{COMMANDS}._resolve_managed_v4_computer_selection_from_lineage",
                return_value=None,
            ) as resolve_legacy_selection,
            patch(
                f"{COMMANDS}.replace_sequential_agent_run_composition_preset_family_v5"
            ) as replace_v5,
            patch(
                f"{COMMANDS}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    default=SimpleNamespace(
                        preset_id=current.preset_id,
                        preset_revision=current.revision,
                    )
                ),
            ),
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            onboarding_commands._ensure_standard_sequential_preset(
                home=None,
                roots=(),
                plan=plan,
                inference_preset_id=inference_preset_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(),
            )

        self.assertEqual(
            raised.exception.failure_code,
            "managed_sequential_preset_unavailable",
        )
        resolve_legacy_selection.assert_called_once_with(
            home=None,
            preset_id=current.preset_id,
            preset_revision=current.revision,
            computer_resource_reference=current.computer_resource_reference,
        )
        replace_v5.assert_not_called()

    def test_standard_sequential_profile_preserves_existing_v5_identity(self) -> None:
        plan = compile_onboarding_plan(
            inference_provider_key="openai",
            inference_model_id="gpt-5.5",
            inference_settings={},
            inference_secret_values={"api_key": "test-only-secret"},
            embedding_provider_key="ollama",
            embedding_model_id="pplx-embed-context-v1-4B",
            embedding_settings={},
            embedding_secret_values={},
        )
        inference_preset_id = f"preset_{'d' * 32}"
        managed_preset_id = standard_sequential_preset_id(inference_preset_id)
        current = SimpleNamespace(
            preset_id=managed_preset_id,
            display_name="My local research agent",
            family="agent.run.composition_preset.sequential_trusted_host.v5",
            computer_selection_id="sha256:" + "1" * 64,
            revision=f"rev_{'a' * 32}",
            status="active",
        )
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id="ai.branespace.provider.openai.default",
                    model_id="gpt-5.5",
                ),
            ),
            memory_bound_options=(
                SimpleNamespace(
                    memory_plugin_id="ai.branespace.memory.local_vector",
                    memory_recall_provider_id=("ai.branespace.memory.local_vector.recall"),
                    memory_observe_provider_id=("ai.branespace.memory.local_vector.observe"),
                    memory_scope_id="default",
                ),
            ),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=ComputerSelectionId("sha256:" + "2" * 64),
                    resource_reference="22222222-2222-4222-8222-222222222222",
                ),
            ),
        )

        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ),
            patch(
                f"{COMMANDS}.resolve_standard_agent_tool_selections",
                return_value={
                    "image_generation_provider_id": None,
                    "image_generation_provider_plugin_id": None,
                    "image_generation_model_id": None,
                    "web_search_provider_id": None,
                    "web_search_provider_plugin_id": None,
                    "web_search_model_id": None,
                },
            ),
            patch(
                f"{COMMANDS}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(f"{COMMANDS}.replace_sequential_agent_run_composition_preset_v5") as replace_v5,
            patch(
                f"{COMMANDS}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    default=SimpleNamespace(
                        preset_id=current.preset_id,
                        preset_revision=current.revision,
                    )
                ),
            ),
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            onboarding_commands._ensure_standard_sequential_preset(
                home=None,
                roots=(),
                plan=plan,
                inference_preset_id=inference_preset_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(),
            )

        self.assertEqual(
            raised.exception.failure_code,
            "managed_sequential_preset_unavailable",
        )
        replace_v5.assert_not_called()

        current = SimpleNamespace(
            preset_id=managed_preset_id,
            display_name="My local research agent",
            agent_provider_id=(
                "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
            ),
            agent_provider_plugin_id="ai.branespace.core.agentic_engine",
            model_provider_id="ai.branespace.provider.openai.default",
            model_provider_plugin_id="ai.branespace.provider.openai",
            model_id="gpt-5.5",
            memory_mode="bound",
            memory_plugin_id="ai.branespace.memory.local_vector",
            memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
            memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
            memory_scope_id="default",
            computer_selection_id="sha256:" + "2" * 64,
            image_generation_provider_id=None,
            image_generation_provider_plugin_id=None,
            image_generation_model_id=None,
            web_search_provider_id=None,
            web_search_provider_plugin_id=None,
            web_search_model_id=None,
            family="agent.run.composition_preset.sequential_trusted_host.v5",
            revision=f"rev_{'b' * 32}",
            status="active",
        )
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ),
            patch(
                f"{COMMANDS}.resolve_standard_agent_tool_selections",
                return_value={
                    "image_generation_provider_id": None,
                    "image_generation_provider_plugin_id": None,
                    "image_generation_model_id": None,
                    "web_search_provider_id": None,
                    "web_search_provider_plugin_id": None,
                    "web_search_model_id": None,
                },
            ),
            patch(
                f"{COMMANDS}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(f"{COMMANDS}.replace_sequential_agent_run_composition_preset_v5") as replace_v5,
            patch(
                f"{COMMANDS}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    default=SimpleNamespace(
                        preset_id=current.preset_id,
                        preset_revision=current.revision,
                    )
                ),
            ),
        ):
            preset_id = onboarding_commands._ensure_standard_sequential_preset(
                home=None,
                roots=(),
                plan=plan,
                inference_preset_id=inference_preset_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                mounted_runtime=SimpleNamespace(),
            )

        self.assertEqual(preset_id, managed_preset_id)
        replace_v5.assert_not_called()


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
