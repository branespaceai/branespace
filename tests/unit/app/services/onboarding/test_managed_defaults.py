from __future__ import annotations

import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SequentialRunCompositionOptionsState,
)
from branespace.app.services.onboarding import (
    OnboardingCommandError,
    compile_onboarding_plan,
)
from branespace.app.services.onboarding import managed_profiles as onboarding_commands
from branespace.app.services.onboarding.standard_sequential_preset_identity import (
    standard_sequential_preset_id,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

COMMANDS = "branespace.app.services.onboarding.managed_profiles"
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


@contextmanager
def _current_sequential_preset(preset: SimpleNamespace):
    default = SimpleNamespace(preset_id=preset.preset_id, preset_revision=preset.revision)
    with (
        patch(
            f"{COMMANDS}.query_sequential_run_composition_options",
            return_value=_ready_options("2"),
        ),
        patch(f"{COMMANDS}.resolve_standard_agent_tool_selections", return_value=EMPTY_TOOLS),
        patch(f"{COMMANDS}.get_sequential_agent_run_composition_preset", return_value=preset),
        patch(
            f"{COMMANDS}.list_sequential_agent_run_composition_presets",
            return_value=SimpleNamespace(default=default),
        ),
    ):
        yield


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

    def test_standard_sequential_preset_identity_is_derived_from_inference_identity(self) -> None:
        self.assertEqual(MANAGED_PRESET_ID, "preset_9beb5fbf6e6a5735958c9696014ceb5f")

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
            _current_sequential_preset(current),
            patch(
                f"{COMMANDS}._resolve_managed_v4_computer_selection_from_lineage",
                return_value=computer_selection_id,
            ) as resolve_legacy_selection,
            patch(
                f"{COMMANDS}.replace_sequential_agent_run_composition_preset_family_v5",
                return_value=SimpleNamespace(preset=updated),
            ) as replace_v5,
            patch(f"{COMMANDS}.create_sequential_agent_run_composition_preset_v5") as create,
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


if __name__ == "__main__":
    unittest.main()
