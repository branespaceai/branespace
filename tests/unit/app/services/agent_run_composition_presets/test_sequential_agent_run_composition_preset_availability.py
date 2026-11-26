from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import TestCase
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SequentialRunCompositionOptionsState,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
    SequentialMemoryChildAuthorityUnavailable,
)
from branespace.app.services.agents.sequential_presets.availability import (
    COMPUTER_SELECTION_UPDATE_REQUIRED_REASON,
    COMPUTER_UNAVAILABLE_REASON,
    MEMORY_UNAVAILABLE_REASON,
    OPTIONS_INDETERMINATE_REASON,
    PRESET_RETAINED_REASON,
    WEB_SEARCH_UNAVAILABLE_REASON,
    inspect_sequential_agent_run_composition_preset_availability,
)
from branespace.app.services.agents.sequential_presets.dtos import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
    SequentialAgentRunCompositionPresetResultV5,
)
from branespace.app.services.agents.sequential_presets.storage import SequentialProfileStorage
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider


class SequentialAgentRunCompositionPresetAvailabilityTests(TestCase):
    def setUp(self):
        self.storage = SequentialProfileStorage(
            Mock(spec_set=ConversationStorageProvider), _legacy_local_reads_allowed=True
        )
        self.enterContext(
            patch(
                "branespace.app.services.agents.sequential_presets.availability.select_sequential_profile_storage",
                return_value=self.storage,
            )
        )

    def test_retained_family_is_inspectable_but_unavailable_for_live_selection(self) -> None:
        preset = _preset()
        retained = replace(
            preset,
            family="agent.run.composition_preset.sequential_trusted_host.v2",
            execution_profile="agent.run.sequential.conversation_tools_trusted_host.v3",
        )

        availability = inspect_sequential_agent_run_composition_preset_availability(
            retained,
            home=Path("/tmp/branespace-test"),
            plugin_source_roots=(),
            mounted_runtime=SimpleNamespace(),
        )

        self.assertEqual(availability.state, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE)
        self.assertEqual(availability.reason, PRESET_RETAINED_REASON)

    def test_v4_family_is_visible_with_a_computer_selection_repair_reason(self) -> None:
        preset = replace(
            _preset(),
            family="agent.run.composition_preset.sequential_trusted_host.v4",
            execution_profile="agent.run.sequential.conversation_tools_trusted_host.v4",
        )

        availability = inspect_sequential_agent_run_composition_preset_availability(
            preset,
            home=Path("/tmp/branespace-test"),
            plugin_source_roots=(),
            mounted_runtime=SimpleNamespace(),
        )

        self.assertEqual(availability.state, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE)
        self.assertEqual(
            availability.reason,
            COMPUTER_SELECTION_UPDATE_REQUIRED_REASON,
        )

    def test_revalidates_the_exact_saved_model_outside_recommended_options(self) -> None:
        preset = _preset()
        registry = _CapabilityRegistry(
            {
                "agent.run": (
                    _descriptor(preset.agent_provider_id, preset.agent_provider_plugin_id),
                ),
                "model.infer": (
                    _descriptor(preset.model_provider_id, preset.model_provider_plugin_id),
                ),
            }
        )
        runtime = SimpleNamespace(loading_result=SimpleNamespace(active_capabilities=registry))
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id=preset.model_provider_id,
                    model_id=preset.model_id,
                    supports_image_input=True,
                ),
            ),
            memory_bound_options=(),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=SimpleNamespace(value=preset.computer_selection_id)
                ),
            ),
        )

        with patch(
            "branespace.app.services.agents.sequential_presets.availability.query_sequential_run_composition_options",
            return_value=SimpleNamespace(
                state=SequentialRunCompositionOptionsState.READY,
                options=options,
            ),
        ) as query:
            availability = inspect_sequential_agent_run_composition_preset_availability(
                preset,
                home=Path("/tmp/branespace-test"),
                plugin_source_roots=(Path("/tmp/plugins"),),
                mounted_runtime=runtime,
            )

        self.assertEqual(
            availability.state,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
        )
        query.assert_called_once_with(
            home=Path("/tmp/branespace-test"),
            storage_context=self.storage,
            plugin_source_roots=(Path("/tmp/plugins"),),
            mounted_runtime=runtime,
            agent_provider_id=preset.agent_provider_id,
            memory_scope_candidates=(),
            exact_model_provider_id=preset.model_provider_id,
            exact_model_id=preset.model_id,
            exact_model_only=True,
        )
        self.assertIs(availability.supports_image_input, True)

    def test_bound_tool_becomes_unavailable_after_credential_disappears(self) -> None:
        preset = _preset(web_search=True)
        registry = _CapabilityRegistry(
            {
                "agent.run": (
                    _descriptor(preset.agent_provider_id, preset.agent_provider_plugin_id),
                ),
                "model.infer": (
                    _descriptor(preset.model_provider_id, preset.model_provider_plugin_id),
                ),
            }
        )
        runtime = SimpleNamespace(loading_result=SimpleNamespace(active_capabilities=registry))
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id=preset.model_provider_id,
                    model_id=preset.model_id,
                    supports_image_input=None,
                ),
            ),
            memory_bound_options=(),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=SimpleNamespace(value=preset.computer_selection_id)
                ),
            ),
        )
        vault = _TogglePresenceVault(present=True)

        def resolve_tool(**kwargs):
            self.assertIs(kwargs["vault"], vault)
            return (
                SimpleNamespace()
                if vault.has_secret(SecretRef.parse("os:connection-brave-api-key"))
                else None
            )

        with (
            patch(
                "branespace.app.services.agents.sequential_presets.availability.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ),
            patch(
                "branespace.app.services.agents.sequential_presets.availability.resolve_agent_tool_provider_option",
                side_effect=resolve_tool,
            ),
        ):
            configured = inspect_sequential_agent_run_composition_preset_availability(
                preset,
                home=Path("/tmp/branespace-test"),
                plugin_source_roots=(Path("/tmp/plugins"),),
                mounted_runtime=runtime,
                vault=vault,
            )
            vault.present = False
            missing = inspect_sequential_agent_run_composition_preset_availability(
                preset,
                home=Path("/tmp/branespace-test"),
                plugin_source_roots=(Path("/tmp/plugins"),),
                mounted_runtime=runtime,
                vault=vault,
            )

        self.assertEqual(configured.state, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE)
        self.assertEqual(missing.state, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE)
        self.assertEqual(missing.reason, WEB_SEARCH_UNAVAILABLE_REASON)

    def test_duplicate_current_computer_selection_fails_closed(self) -> None:
        preset = _preset()
        registry = _CapabilityRegistry(
            {
                "agent.run": (
                    _descriptor(preset.agent_provider_id, preset.agent_provider_plugin_id),
                ),
                "model.infer": (
                    _descriptor(preset.model_provider_id, preset.model_provider_plugin_id),
                ),
            }
        )
        runtime = SimpleNamespace(loading_result=SimpleNamespace(active_capabilities=registry))
        computer = SimpleNamespace(
            computer_selection_id=SimpleNamespace(value=preset.computer_selection_id)
        )
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id=preset.model_provider_id,
                    model_id=preset.model_id,
                ),
            ),
            memory_bound_options=(),
            computer_options=(computer, computer),
        )

        with patch(
            "branespace.app.services.agents.sequential_presets."
            "availability.query_sequential_run_composition_options",
            return_value=SimpleNamespace(
                state=SequentialRunCompositionOptionsState.READY,
                options=options,
            ),
        ):
            availability = inspect_sequential_agent_run_composition_preset_availability(
                preset,
                home=Path("/tmp/branespace-test"),
                plugin_source_roots=(),
                mounted_runtime=runtime,
            )

        self.assertEqual(
            availability.state,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
        )
        self.assertEqual(availability.reason, OPTIONS_INDETERMINATE_REASON)

    def test_missing_current_computer_selection_is_unavailable(self) -> None:
        preset = _preset()
        registry = _CapabilityRegistry(
            {
                "agent.run": (
                    _descriptor(preset.agent_provider_id, preset.agent_provider_plugin_id),
                ),
                "model.infer": (
                    _descriptor(preset.model_provider_id, preset.model_provider_plugin_id),
                ),
            }
        )
        runtime = SimpleNamespace(loading_result=SimpleNamespace(active_capabilities=registry))
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id=preset.model_provider_id,
                    model_id=preset.model_id,
                ),
            ),
            memory_bound_options=(),
            computer_options=(),
        )

        with patch(
            "branespace.app.services.agents.sequential_presets."
            "availability.query_sequential_run_composition_options",
            return_value=SimpleNamespace(
                state=SequentialRunCompositionOptionsState.READY,
                options=options,
            ),
        ):
            availability = inspect_sequential_agent_run_composition_preset_availability(
                preset,
                home=Path("/tmp/branespace-test"),
                plugin_source_roots=(),
                mounted_runtime=runtime,
            )

        self.assertEqual(availability.state, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE)
        self.assertEqual(availability.reason, COMPUTER_UNAVAILABLE_REASON)

    def test_bound_memory_with_unavailable_exact_child_authority_is_unavailable(self) -> None:
        preset = _preset(memory_bound=True)
        registry = _CapabilityRegistry(
            {
                "agent.run": (
                    _descriptor(preset.agent_provider_id, preset.agent_provider_plugin_id),
                ),
                "model.infer": (
                    _descriptor(preset.model_provider_id, preset.model_provider_plugin_id),
                ),
                "memory.recall": (
                    _descriptor(
                        preset.memory_recall_provider_id,
                        preset.memory_plugin_id,
                    ),
                ),
                "memory.observe": (
                    _descriptor(
                        preset.memory_observe_provider_id,
                        preset.memory_plugin_id,
                    ),
                ),
            }
        )
        runtime_snapshot = SimpleNamespace(active_capabilities=registry)
        runtime = SimpleNamespace(loading_result=runtime_snapshot)
        options = SimpleNamespace(
            model_options=(
                SimpleNamespace(
                    model_provider_id=preset.model_provider_id,
                    model_id=preset.model_id,
                ),
            ),
            memory_bound_options=(
                SimpleNamespace(
                    memory_plugin_id=preset.memory_plugin_id,
                    memory_recall_provider_id=preset.memory_recall_provider_id,
                    memory_observe_provider_id=preset.memory_observe_provider_id,
                    memory_scope_id=preset.memory_scope_id,
                ),
            ),
            computer_options=(
                SimpleNamespace(
                    computer_selection_id=SimpleNamespace(value=preset.computer_selection_id)
                ),
            ),
        )

        with (
            patch(
                "branespace.app.services.agents.sequential_presets.availability.query_sequential_run_composition_options",
                return_value=SimpleNamespace(
                    state=SequentialRunCompositionOptionsState.READY,
                    options=options,
                ),
            ),
            patch(
                "branespace.app.services.agents.sequential_presets.availability.prepare_sequential_memory_child_authority",
                side_effect=SequentialMemoryChildAuthorityUnavailable(
                    "sequential bound-Memory child authority is unavailable."
                ),
            ) as prepare,
        ):
            availability = inspect_sequential_agent_run_composition_preset_availability(
                preset,
                home=Path("/tmp/branespace-test"),
                plugin_source_roots=(Path("/tmp/plugins"),),
                mounted_runtime=runtime,
            )

        self.assertEqual(
            availability.state,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
        )
        self.assertEqual(availability.reason, MEMORY_UNAVAILABLE_REASON)
        prepare.assert_called_once_with(
            app_home=Path("/tmp/branespace-test").resolve(),
            source_roots=(Path("/tmp/plugins"),),
            runtime_snapshot=runtime_snapshot,
            memory_plugin_id=preset.memory_plugin_id,
            memory_recall_provider_id=preset.memory_recall_provider_id,
            memory_observe_provider_id=preset.memory_observe_provider_id,
            memory_scope_id=preset.memory_scope_id,
        )


class _CapabilityRegistry:
    def __init__(self, descriptors: dict[str, tuple[SimpleNamespace, ...]]) -> None:
        self._descriptors = descriptors

    def descriptors_for(self, capability_name: str) -> tuple[SimpleNamespace, ...]:
        return self._descriptors.get(capability_name, ())


def _descriptor(provider_id: str, plugin_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        provider_id=provider_id,
        provider_plugin_id=plugin_id,
    )


def _preset(
    *,
    web_search: bool = False,
    memory_bound: bool = False,
) -> SequentialAgentRunCompositionPresetResultV5:
    return SequentialAgentRunCompositionPresetResultV5(
        family="agent.run.composition_preset.sequential_trusted_host.v5",
        execution_profile="agent.run.sequential.conversation_tools_trusted_host.v4",
        preset_id=f"preset_{'a' * 32}",
        display_name="Standard agent — gpt-5.6-terra",
        agent_provider_id=("ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"),
        agent_provider_plugin_id="ai.branespace.core.agentic_engine",
        model_provider_id="ai.branespace.provider.openai.default",
        model_provider_plugin_id="ai.branespace.provider.openai",
        model_id="gpt-5.6-terra",
        memory_mode="bound" if memory_bound else "disabled",
        memory_plugin_id=("ai.branespace.memory.local_vector" if memory_bound else None),
        memory_recall_provider_id=(
            "ai.branespace.memory.local_vector.recall" if memory_bound else None
        ),
        memory_observe_provider_id=(
            "ai.branespace.memory.local_vector.observe" if memory_bound else None
        ),
        memory_scope_id="default" if memory_bound else None,
        computer_selection_id="sha256:" + ("c" * 64),
        revision=f"rev_{'b' * 32}",
        status="active",
        created_at="2026-08-27T10:00:00.000Z",
        updated_at="2026-08-27T10:00:00.000Z",
        deleted_at=None,
        image_generation_provider_id=None,
        image_generation_provider_plugin_id=None,
        image_generation_model_id=None,
        web_search_provider_id=("example.search.brave.web" if web_search else None),
        web_search_provider_plugin_id=("example.search.brave" if web_search else None),
        web_search_model_id=("brave-llm-context-v1" if web_search else None),
    )


class _TogglePresenceVault:
    def __init__(self, *, present: bool) -> None:
        self.present = present

    def has_secret(self, secret_ref: SecretRef) -> bool:
        del secret_ref
        return self.present

    def read_secret(self, secret_ref: SecretRef) -> Any:
        raise AssertionError(f"secret value must not be read: {secret_ref}")
