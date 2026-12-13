from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SequentialRunCompositionOptionsState,
)
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetQueryNotFound,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsNotFoundError,
    PluginSettingsQueryError,
)
from branespace.app.services.onboarding import (
    OnboardingCommandError,
    compile_onboarding_plan,
)
from branespace.app.services.onboarding import managed_profiles as onboarding_commands
from branespace.app.services.onboarding.standard_memory_settings import (
    inspect_standard_memory_settings_currentness,
)
from branespace.app.services.onboarding.standard_sequential_preset_identity import (
    standard_sequential_preset_id,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

COMMANDS = "branespace.app.services.onboarding.managed_profiles"
STANDARD_MEMORY_SETTINGS = "branespace.app.services.onboarding.standard_memory_settings"
INFERENCE_PRESET_ID = f"preset_{'d' * 32}"
MANAGED_PRESET_ID = standard_sequential_preset_id(INFERENCE_PRESET_ID)
AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
DESIRED_MEMORY_SETTINGS = {
    "retention_target": {
        "provider_id": "ai.branespace.provider.openai.default",
        "model_id": "gpt-5.5",
    },
    "embedding_target": {
        "provider_id": "ai.branespace.provider.ollama.embedding",
        "model_id": "pplx-embed-context-v1-4B",
    },
}
EMPTY_TOOLS: dict[str, str | None] = {
    "image_generation_provider_id": None,
    "image_generation_provider_plugin_id": None,
    "image_generation_model_id": None,
    "web_search_provider_id": None,
    "web_search_provider_plugin_id": None,
    "web_search_model_id": None,
}


def _plan():
    return compile_onboarding_plan(
        inference_provider_key="openai",
        inference_model_id="gpt-5.5",
        inference_settings={},
        inference_secret_values={"api_key": "test-only-secret"},
        embedding_provider_key="ollama",
        embedding_model_id="pplx-embed-context-v1-4B",
        embedding_settings={},
        embedding_secret_values={},
    )


def _computer_option(digit: str) -> SimpleNamespace:
    return SimpleNamespace(
        computer_selection_id=ComputerSelectionId("sha256:" + digit * 64),
        resource_reference=f"{digit * 8}-{digit * 4}-4{digit * 3}-8{digit * 3}-{digit * 12}",
    )


def _ready_options(*computer_digits: str) -> SimpleNamespace:
    digits = computer_digits or ("2",)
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
                memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
                memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
                memory_scope_id="default",
            ),
        ),
        computer_options=tuple(_computer_option(d) for d in digits),
    )
    return SimpleNamespace(state=SequentialRunCompositionOptionsState.READY, options=options)


def _sequential_preset(**overrides: object) -> SimpleNamespace:
    fields: dict[str, object] = {
        "preset_id": MANAGED_PRESET_ID,
        "display_name": "My local research agent",
        "agent_provider_id": AGENT_PROVIDER_ID,
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": "gpt-5.5",
        "memory_mode": "bound",
        "memory_plugin_id": "ai.branespace.memory.local_vector",
        "memory_recall_provider_id": "ai.branespace.memory.local_vector.recall",
        "memory_observe_provider_id": "ai.branespace.memory.local_vector.observe",
        "memory_scope_id": "default",
        "image_generation_provider_id": None,
        "image_generation_provider_plugin_id": None,
        "image_generation_model_id": None,
        "web_search_provider_id": None,
        "web_search_provider_plugin_id": None,
        "web_search_model_id": None,
        "family": "agent.run.composition_preset.sequential_trusted_host.v4",
        "revision": f"rev_{'a' * 32}",
        "status": "active",
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


class OnboardingManagedDefaultTests(unittest.TestCase):
    def setUp(self):
        self.provider = MagicMock()
        session = self.provider.session.return_value.__enter__.return_value
        session.agent_profile_presets.get.return_value = None

    def _ensure_memory(
        self, *, roots: tuple[Path, ...] = (), runtime_snapshot: object = None
    ) -> str:
        return onboarding_commands._ensure_standard_memory_settings(
            storage_context=SimpleNamespace(provider=self.provider),
            home=None,
            roots=roots,
            plan=_plan(),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
            mounted_runtime=SimpleNamespace(loading_result=runtime_snapshot or object()),
        )

    def _ensure_sequential(self) -> str:
        return onboarding_commands._ensure_standard_sequential_preset(
            storage_provider=self.provider,
            home=None,
            roots=(),
            plan=_plan(),
            inference_preset_id=INFERENCE_PRESET_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
            mounted_runtime=SimpleNamespace(),
        )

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
                storage_provider=object(), home=None, plugin_source_roots=(Path("plugins"),)
            )
        self.assertEqual(currentness.state, "missing")
        self.assertIsNone(currentness.snapshot)
        resolve_schema.assert_not_called()

    def test_standard_memory_settings_currentness_surfaces_query_failure(self) -> None:
        failure = PluginSettingsQueryError("unavailable")
        with (
            patch(f"{STANDARD_MEMORY_SETTINGS}.get_plugin_settings", side_effect=failure),
            self.assertRaises(PluginSettingsQueryError) as raised,
        ):
            inspect_standard_memory_settings_currentness(
                storage_provider=object(), home=None, plugin_source_roots=(Path("plugins"),)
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
            with self.subTest(snapshot_version=snapshot_version, snapshot_digest=snapshot_digest):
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
                        storage_provider=object(), home=None, plugin_source_roots=(Path("plugins"),)
                    )
                self.assertEqual(currentness.state, expected_state)
                self.assertIs(currentness.snapshot, snapshot)

    def test_standard_sequential_preset_identity_is_derived_from_inference_identity(self) -> None:
        self.assertEqual(MANAGED_PRESET_ID, "preset_9beb5fbf6e6a5735958c9696014ceb5f")

    def test_standard_memory_settings_follow_selected_inference_and_embedding(self) -> None:
        runtime_snapshot = object()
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
            revision = self._ensure_memory(runtime_snapshot=runtime_snapshot)
        self.assertEqual(revision, "settings_revision")
        self.assertEqual(replace.call_args.kwargs["settings"], DESIRED_MEMORY_SETTINGS)
        self.assertIs(replace.call_args.kwargs["runtime_snapshot"], runtime_snapshot)

    def test_standard_memory_settings_reuse_requires_current_release_identity(self) -> None:
        current = SimpleNamespace(revision="settings_revision", settings=DESIRED_MEMORY_SETTINGS)
        with (
            patch(
                f"{COMMANDS}.inspect_standard_memory_settings_currentness",
                return_value=SimpleNamespace(state="current", snapshot=current),
            ),
            patch(f"{COMMANDS}.replace_plugin_settings") as replace,
        ):
            revision = self._ensure_memory()
        self.assertEqual(revision, "settings_revision")
        replace.assert_not_called()

    def test_standard_memory_settings_cas_rebinds_identical_stale_release(self) -> None:
        stale = SimpleNamespace(revision="stale_revision", settings=DESIRED_MEMORY_SETTINGS)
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
            revision = self._ensure_memory(
                roots=(Path("plugins"),), runtime_snapshot=runtime_snapshot
            )
        self.assertEqual(revision, "current_revision")
        replace.assert_called_once_with(
            home=None,
            storage_provider=self.provider,
            plugin_source_roots=(Path("plugins"),),
            plugin_id="ai.branespace.memory.local_vector",
            settings=DESIRED_MEMORY_SETTINGS,
            expected_revision="stale_revision",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
            runtime_snapshot=runtime_snapshot,
        )

    def test_standard_sequential_profile_uses_managed_identity_not_custom_shape(self) -> None:
        computer_selection_id = ComputerSelectionId("sha256:" + "1" * 64)
        preset = SimpleNamespace(preset_id=MANAGED_PRESET_ID, revision="sequential_revision")
        custom = _sequential_preset(
            preset_id=f"preset_{'e' * 32}",
            revision=f"rev_{'e' * 32}",
            family="agent.run.composition_preset.sequential_trusted_host.v2",
            computer_resource_reference="11111111-1111-4111-8111-111111111111",
            image_generation_provider_id="ai.branespace.provider.openai.image_generation",
            image_generation_provider_plugin_id="ai.branespace.provider.openai",
            image_generation_model_id="gpt-5.5",
            web_search_provider_id="ai.branespace.provider.openai.web_search",
            web_search_provider_plugin_id="ai.branespace.provider.openai",
            web_search_model_id="gpt-5.5",
        )
        openai_tools = {
            "image_generation_provider_id": "ai.branespace.provider.openai.image_generation",
            "image_generation_provider_plugin_id": "ai.branespace.provider.openai",
            "image_generation_model_id": "gpt-5.5",
            "web_search_provider_id": "ai.branespace.provider.openai.web_search",
            "web_search_provider_plugin_id": "ai.branespace.provider.openai",
            "web_search_model_id": "gpt-5.5",
        }
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=_ready_options("1"),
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
                        preset_id=custom.preset_id, preset_revision=custom.revision
                    ),
                ),
            ) as list_presets,
            patch(
                f"{COMMANDS}.resolve_standard_agent_tool_selections", return_value=openai_tools
            ) as resolve_tools,
            patch(
                f"{COMMANDS}.create_sequential_agent_run_composition_preset_v5",
                return_value=SimpleNamespace(preset=preset),
            ) as create,
            patch(f"{COMMANDS}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            preset_id = self._ensure_sequential()

        self.assertEqual(preset_id, MANAGED_PRESET_ID)
        self.assertEqual(query.call_args.kwargs["agent_provider_id"], AGENT_PROVIDER_ID)
        self.assertEqual(create.call_args.kwargs["memory_mode"], "bound")
        resolve_tools.assert_called_once_with(
            home=None,
            plugin_source_roots=(),
            mounted_runtime=ANY,
            model_provider_plugin_id="ai.branespace.provider.openai",
            model_id="gpt-5.5",
        )
        self.assertEqual(
            create.call_args.kwargs["image_generation_provider_id"],
            "ai.branespace.provider.openai.image_generation",
        )
        self.assertEqual(create.call_args.kwargs["image_generation_model_id"], "gpt-5.5")
        self.assertEqual(
            create.call_args.kwargs["web_search_provider_id"],
            "ai.branespace.provider.openai.web_search",
        )
        self.assertEqual(create.call_args.kwargs["computer_selection_id"], computer_selection_id)
        self.assertEqual(create.call_args.kwargs["preset_id_factory"](), MANAGED_PRESET_ID)
        list_presets.assert_called_once_with(home=None, storage_provider=self.provider, limit=1)
        set_default.assert_called_once_with(
            home=None,
            storage_provider=self.provider,
            preset_id=MANAGED_PRESET_ID,
            expected_revision="sequential_revision",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="local.node.operator",
        )

    def test_standard_sequential_profile_rejects_ambiguous_computer_options(self) -> None:
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=_ready_options("1", "2"),
            ),
            patch(f"{COMMANDS}.resolve_standard_agent_tool_selections") as resolve_tools,
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            self._ensure_sequential()
        self.assertEqual(raised.exception.failure_code, "runtime_composition_unavailable")
        resolve_tools.assert_not_called()

    def test_standard_sequential_profile_replaces_only_its_managed_identity(self) -> None:
        computer_selection_id = ComputerSelectionId("sha256:" + "2" * 64)
        current = _sequential_preset(
            model_id="legacy-model",
            computer_resource_reference="11111111-1111-4111-8111-111111111111",
            web_search_provider_id="legacy.search",
            web_search_provider_plugin_id="legacy.plugin",
            web_search_model_id="legacy-model",
        )
        updated = SimpleNamespace(
            **{
                **vars(current),
                "computer_selection_id": computer_selection_id.value,
                "family": "agent.run.composition_preset.sequential_trusted_host.v5",
                "revision": f"rev_{'b' * 32}",
            }
        )
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=_ready_options("2"),
            ),
            patch(f"{COMMANDS}.resolve_standard_agent_tool_selections", return_value=EMPTY_TOOLS),
            patch(f"{COMMANDS}.get_sequential_agent_run_composition_preset", return_value=current),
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
                        preset_id=current.preset_id, preset_revision=current.revision
                    )
                ),
            ),
            patch(f"{COMMANDS}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            preset_id = self._ensure_sequential()

        self.assertEqual(preset_id, MANAGED_PRESET_ID)
        create.assert_not_called()
        self.assertEqual(replace_v5.call_args.kwargs["expected_revision"], current.revision)
        self.assertEqual(
            replace_v5.call_args.kwargs["computer_selection_id"], computer_selection_id
        )
        self.assertEqual(replace_v5.call_args.kwargs["display_name"], current.display_name)
        self.assertEqual(replace_v5.call_args.kwargs["model_id"], current.model_id)
        self.assertEqual(
            replace_v5.call_args.kwargs["web_search_provider_id"], current.web_search_provider_id
        )
        resolve_legacy_selection.assert_called_once_with(
            storage_provider=self.provider,
            preset_id=current.preset_id,
            preset_revision=current.revision,
            computer_resource_reference=current.computer_resource_reference,
        )
        set_default.assert_not_called()

    def test_standard_sequential_profile_leaves_unproven_v4_unchanged(self) -> None:
        current = _sequential_preset(
            display_name="Agent — gpt-5.5",
            computer_resource_reference="11111111-1111-4111-8111-111111111111",
        )
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=_ready_options("2"),
            ),
            patch(f"{COMMANDS}.resolve_standard_agent_tool_selections", return_value=EMPTY_TOOLS),
            patch(f"{COMMANDS}.get_sequential_agent_run_composition_preset", return_value=current),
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
                        preset_id=current.preset_id, preset_revision=current.revision
                    )
                ),
            ),
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            self._ensure_sequential()

        self.assertEqual(raised.exception.failure_code, "managed_sequential_preset_unavailable")
        resolve_legacy_selection.assert_called_once_with(
            storage_provider=self.provider,
            preset_id=current.preset_id,
            preset_revision=current.revision,
            computer_resource_reference=current.computer_resource_reference,
        )
        replace_v5.assert_not_called()

    def test_standard_sequential_profile_preserves_existing_v5_identity(self) -> None:
        mismatched = SimpleNamespace(
            preset_id=MANAGED_PRESET_ID,
            display_name="My local research agent",
            family="agent.run.composition_preset.sequential_trusted_host.v5",
            computer_selection_id="sha256:" + "1" * 64,
            revision=f"rev_{'a' * 32}",
            status="active",
        )
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=_ready_options("2"),
            ),
            patch(f"{COMMANDS}.resolve_standard_agent_tool_selections", return_value=EMPTY_TOOLS),
            patch(
                f"{COMMANDS}.get_sequential_agent_run_composition_preset", return_value=mismatched
            ),
            patch(f"{COMMANDS}.replace_sequential_agent_run_composition_preset_v5") as replace_v5,
            patch(
                f"{COMMANDS}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    default=SimpleNamespace(
                        preset_id=mismatched.preset_id, preset_revision=mismatched.revision
                    )
                ),
            ),
            self.assertRaises(OnboardingCommandError) as raised,
        ):
            self._ensure_sequential()
        self.assertEqual(raised.exception.failure_code, "managed_sequential_preset_unavailable")
        replace_v5.assert_not_called()

        matching = _sequential_preset(
            compaction_provider_id="ai.branespace.context.compaction.default",
            compaction_provider_plugin_id="ai.branespace.context.compaction",
            computer_selection_id="sha256:" + "2" * 64,
            family="agent.run.composition_preset.sequential_trusted_host.v5",
            revision=f"rev_{'b' * 32}",
        )
        with (
            patch(
                f"{COMMANDS}.query_sequential_run_composition_options",
                return_value=_ready_options("2"),
            ),
            patch(f"{COMMANDS}.resolve_standard_agent_tool_selections", return_value=EMPTY_TOOLS),
            patch(f"{COMMANDS}.get_sequential_agent_run_composition_preset", return_value=matching),
            patch(f"{COMMANDS}.replace_sequential_agent_run_composition_preset_v5") as replace_v5,
            patch(
                f"{COMMANDS}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    default=SimpleNamespace(
                        preset_id=matching.preset_id, preset_revision=matching.revision
                    )
                ),
            ),
        ):
            preset_id = self._ensure_sequential()
        self.assertEqual(preset_id, MANAGED_PRESET_ID)
        replace_v5.assert_not_called()


if __name__ == "__main__":
    unittest.main()
