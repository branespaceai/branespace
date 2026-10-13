"""Core host selection never falls back to another platform's computer."""

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, sentinel

from branespace.app.runtime.computer.platforms import (
    LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS,
    resolve_local_computer_platform,
)
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeExpansionError,
    _standard_foundation_contributions_are_exact,
    load_ephemeral_onboarding_runtime,
)
from branespace.app.services.onboarding import (
    OnboardingCommandError,
    apply_onboarding,
    compile_onboarding_plan,
    inspect_onboarding,
)
from branespace.app.services.onboarding.provider_catalog import (
    LOCAL_COMPUTER_PLUGIN_ID,
    LOCAL_COMPUTER_PROVIDER_ID,
    onboarding_foundations,
)
from branespace.app.services.onboarding.queries import _onboarding_readiness
from branespace.app.services.onboarding.storage import OnboardingStorage
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.unit.app.services.plugin_runtime.test_onboarding_expansion import (
    OPENAI_PLUGIN_ID,
    runtime_with_loaded_plugin,
)

PLATFORMS = "branespace.app.runtime.computer.platforms.sys"
EXPANSION = "branespace.app.services.extensions.runtime.mounted.onboarding_expansion"
COMMANDS = "branespace.app.services.onboarding.commands"
QUERIES = "branespace.app.services.onboarding.queries"
READINESS = "branespace.app.services.onboarding.plugin_readiness"
SELECTIONS = dict(
    inference_provider_key="ollama",
    inference_model_id="fixture-local-chat",
    inference_settings={},
    inference_secret_values={},
    embedding_provider_key="ollama",
    embedding_model_id="fixture-local-embedding",
    embedding_settings={},
    embedding_secret_values={},
)


class OnboardingHostPlatformTests(TestCase):
    def test_plan_selects_exact_core_host_and_preserves_historical_macos_identity(self):
        for host, family, label in (
            ("darwin", "macos", "macOS"),
            ("win32", "windows", "Windows"),
            ("linux", "linux", "Linux"),
        ):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                platform = resolve_local_computer_platform()
                plan = compile_onboarding_plan(**SELECTIONS)
                self.assertEqual(platform.platform_family, family)
                self.assertIn(label, platform.label)
                self.assertEqual(
                    set(plan.required_plugin_ids) & LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS,
                    {platform.plugin_id},
                )
                self.assertEqual(platform.provider_id, platform.plugin_id + ".current_user")
                self.assertEqual(
                    LOCAL_COMPUTER_PLUGIN_ID, "ai.branespace.provider.computer.local_macos"
                )
                self.assertEqual(
                    LOCAL_COMPUTER_PROVIDER_ID, LOCAL_COMPUTER_PLUGIN_ID + ".current_user"
                )

    def test_missing_exact_platform_source_rejects_apply_before_any_lifecycle_write(self):
        for host in ("win32", "linux"):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                required = compile_onboarding_plan(**SELECTIONS).required_plugin_ids
                expected = resolve_local_computer_platform().plugin_id
                inventory = SimpleNamespace(
                    lifecycle_error=None,
                    activation_error=None,
                    entries=tuple(
                        SimpleNamespace(plugin_id=plugin_id, source_discovered=True)
                        for plugin_id in (*required, LOCAL_COMPUTER_PLUGIN_ID)
                        if plugin_id != expected
                    ),
                )
                with (
                    patch(f"{READINESS}.list_plugins", return_value=inventory),
                    patch(f"{COMMANDS}.install_plugin") as install,
                    patch(f"{COMMANDS}.enable_plugin") as enable,
                    patch(f"{COMMANDS}.activate_plugin") as activate,
                    patch(f"{COMMANDS}.onboard_connection") as connect,
                    self.assertRaises(OnboardingCommandError) as caught,
                ):
                    apply_onboarding(
                        storage_context=OnboardingStorage(
                            sentinel.storage, _full_apply_allowed=True
                        ),
                        home=None,
                        plugin_source_roots=(),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        **SELECTIONS,
                    )
                self.assertEqual(caught.exception.failure_code, "plugin_source_unavailable")
                self.assertEqual(caught.exception.repair_plugin_ids, (expected,))
                for effect in (install, enable, activate, connect):
                    effect.assert_not_called()

    def test_missing_platform_source_has_exact_readiness_blocker(self):
        for host in ("win32", "linux"):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                state, blockers, restart = _onboarding_readiness(
                    configured=True,
                    plugin_entries={},
                    lifecycle_available=True,
                    activation_available=True,
                    default_inference=None,
                    default_embedding=None,
                    memory_settings_state="current",
                    has_default_sequential=False,
                    foundations=onboarding_foundations(),
                    platform_supported=True,
                )
                selected = resolve_local_computer_platform().plugin_id
                self.assertEqual(state, "repair_required")
                self.assertFalse(restart)
                self.assertTrue(
                    any(
                        b.plugin_id == selected and b.code == "source_not_discovered"
                        for b in blockers
                    )
                )
                self.assertFalse(any(b.plugin_id == LOCAL_COMPUTER_PLUGIN_ID for b in blockers))

    def test_unknown_host_inspection_is_explicit_and_apply_is_effect_free(self):
        with (
            patch(PLATFORMS, SimpleNamespace(platform="unknown-host")),
            patch(
                f"{QUERIES}.list_plugins",
                return_value=SimpleNamespace(
                    entries=(), lifecycle_error=None, activation_error=None
                ),
            ),
            patch(f"{QUERIES}.list_connections", return_value=SimpleNamespace(connections=())),
            patch(
                f"{QUERIES}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=None),
            ),
            patch(
                f"{QUERIES}.list_model_embedding_target_presets",
                return_value=SimpleNamespace(default=None),
            ),
            patch(
                f"{QUERIES}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=None),
            ),
            patch(
                f"{QUERIES}.resolve_global_default_connection",
                return_value=SimpleNamespace(available=False),
            ),
            patch(
                f"{QUERIES}.inspect_standard_memory_settings_currentness",
                return_value=SimpleNamespace(state="missing"),
            ),
        ):
            status = inspect_onboarding(
                home=None,
                plugin_source_roots=(),
                executable_lookup=lambda _: None,
                storage_provider=sentinel.storage,
            )
            self.assertEqual(status.readiness_state, "repair_required")
            self.assertEqual(status.readiness_blockers[0].code, "host_platform_unsupported")
            self.assertFalse(
                any(f.plugin_id in LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS for f in status.foundations)
            )
            with (
                patch(f"{COMMANDS}._preflight_apply") as preflight,
                self.assertRaises(OnboardingCommandError) as caught,
            ):
                apply_onboarding(
                    storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                    home=None,
                    plugin_source_roots=(),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    **SELECTIONS,
                )
            self.assertEqual(caught.exception.failure_code, "host_platform_unsupported")
            preflight.assert_not_called()

    def test_ephemeral_candidate_imports_only_selected_platform_computer(self):
        for host in ("darwin", "win32", "linux"):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                with patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    return_value=runtime_with_loaded_plugin(OPENAI_PLUGIN_ID),
                ) as load:
                    load_ephemeral_onboarding_runtime(
                        storage_provider=sentinel.storage,
                        home=None,
                        plugin_source_roots=(),
                        required_plugin_ids=(OPENAI_PLUGIN_ID,),
                    )
                included = load.call_args.kwargs["included_plugin_ids"]
                self.assertEqual(
                    included & LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS,
                    {resolve_local_computer_platform().plugin_id},
                )

    def test_wrong_platform_addition_is_rejected_before_runtime_import(self):
        with (
            patch(PLATFORMS, SimpleNamespace(platform="linux")),
            patch(f"{EXPANSION}.load_plugin_runtime_providers") as load,
        ):
            with self.assertRaises(OnboardingRuntimeExpansionError):
                load_ephemeral_onboarding_runtime(
                    storage_provider=sentinel.storage,
                    home=Path("unused"),
                    plugin_source_roots=(),
                    required_plugin_ids=(LOCAL_COMPUTER_PLUGIN_ID,),
                )
            load.assert_not_called()

    def test_selected_computer_facet_must_have_exact_provider_identity(self):
        with patch(PLATFORMS, SimpleNamespace(platform="linux")):
            computer = resolve_local_computer_platform()
            facet = SimpleNamespace(
                provider_plugin_id=computer.plugin_id, provider_id=computer.provider_id
            )
            runtime = SimpleNamespace(
                computer_provider_runtime_facets=(facet,), memory_active_generation_pin_resolvers=()
            )
            self.assertTrue(
                _standard_foundation_contributions_are_exact(
                    runtime, loaded_plugin_ids=frozenset((computer.plugin_id,))
                )
            )
            facet.provider_id = LOCAL_COMPUTER_PROVIDER_ID
            self.assertFalse(
                _standard_foundation_contributions_are_exact(
                    runtime, loaded_plugin_ids=frozenset((computer.plugin_id,))
                )
            )
