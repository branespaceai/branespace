from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch, sentinel

from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetCommandOutcomeUnknown,
)
from branespace.app.services.onboarding import (
    OnboardingCommandOutcomeUnknown,
    apply_onboarding,
    prepare_onboarding_provider,
)
from branespace.app.services.onboarding import commands as onboarding_commands
from branespace.app.services.onboarding.storage import OnboardingStorage
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

COMMANDS = "branespace.app.services.onboarding.commands"


def _command_inputs():
    return dict(
        storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
        home=None,
        plugin_source_roots=(),
    )


def _apply_inputs():
    return dict(
        **_command_inputs(),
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


def _enable_openai_plugin(before, after_install, *, release_replaced, already_installed):
    with (
        patch(f"{COMMANDS}._require_plugin_sources"),
        patch(
            f"{COMMANDS}._current_plugin",
            side_effect=(before, after_install),
        ),
        patch(
            f"{COMMANDS}.install_plugin",
            return_value=SimpleNamespace(
                release_replaced=release_replaced,
                already_installed=already_installed,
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
    return changed, install, enable


class OnboardingCommandTests(unittest.TestCase):
    def test_enable_reconciles_a_changed_source_release_before_activation(self) -> None:
        before = plugin_entry(enabled=True, lifecycle_version="0.1.6")
        after_install = plugin_entry(enabled=False, lifecycle_version="0.1.7")
        changed, install, enable = _enable_openai_plugin(
            before, after_install, release_replaced=True, already_installed=False
        )

        self.assertTrue(changed)
        install.assert_called_once()
        enable.assert_called_once()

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
                **_command_inputs(),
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
                **_command_inputs(),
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
            apply_onboarding(**_apply_inputs())

        self.assertEqual(ensure_embedding.call_count, 1)
        self.assertIn("inference_preset:preset_test", raised.exception.completed_steps)
        self.assertNotIn("embed_preset", " ".join(raised.exception.completed_steps))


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
