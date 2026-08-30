from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.onboarding.agent_tool_selection import (
    StandardAgentToolSelectionAmbiguous,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    _is_standard_default,
    reconcile_standard_sequential_preset_resource_state,
)
from branespace.app.services.onboarding.standard_sequential_preset_identity import (
    standard_sequential_preset_id,
)
from branespace.app.services.plugin_management.settings import (
    PluginSettingsCommandError,
    PluginSettingsQueryError,
)
from branespace.app.services.plugin_management.settings.commands import (
    PluginSettingsContractResolutionError,
)

MODULE = "branespace.app.services.onboarding.runtime_reconciliation"


class StandardSequentialPresetRuntimeReconciliationTests(TestCase):
    def test_exact_shape_custom_default_is_not_mutated(self) -> None:
        inference = _inference()
        custom = _sequential(
            preset_id=f"preset_{'e' * 32}",
            computer_resource_reference=_uuid("2"),
        )
        runtime = _runtime(resource_reference=custom.computer_resource_reference)

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(custom)),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(f"{MODULE}.get_sequential_agent_run_composition_preset") as get,
            patch(f"{MODULE}.resolve_standard_agent_tool_selections") as resolve,
            patch(f"{MODULE}.list_mounted_computer_resources") as list_resources,
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v4") as replace,
            patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "not_managed")
        get.assert_not_called()
        resolve.assert_not_called()
        list_resources.assert_not_called()
        replace.assert_not_called()
        set_default.assert_not_called()

    def test_custom_same_plugin_tool_route_is_not_standard(self) -> None:
        inference = _inference()
        selected = _empty_tool_selections()
        selected.update(
            {
                "web_search_provider_id": "ai.branespace.provider.openai.web_search",
                "web_search_provider_plugin_id": inference.model_provider_plugin_id,
                "web_search_model_id": inference.model_id,
            }
        )
        custom = _sequential(
            computer_resource_reference=_uuid("2"),
            web_search_provider_id="example.openai.custom-web-search",
            web_search_provider_plugin_id=inference.model_provider_plugin_id,
            web_search_model_id=inference.model_id,
        )

        self.assertFalse(
            _is_standard_default(
                sequential=custom,
                inference=inference,
                tool_selections=selected,
            )
        )

    def test_inference_default_revision_mismatch_is_not_reconciled(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        runtime = _runtime(resource_reference=current.computer_resource_reference)
        stale_default = SimpleNamespace(
            preset_id=inference.preset_id,
            preset_revision=f"rev_{'f' * 32}",
        )

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=stale_default),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(current)),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(f"{MODULE}.get_sequential_agent_run_composition_preset") as get,
            patch(f"{MODULE}.resolve_standard_agent_tool_selections") as resolve,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        get.assert_not_called()
        resolve.assert_not_called()

    def test_sequential_default_revision_mismatch_is_not_reconciled(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        runtime = _runtime(resource_reference=current.computer_resource_reference)
        stale_default = SimpleNamespace(
            preset_id=current.preset_id,
            preset_revision=f"rev_{'f' * 32}",
        )

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=stale_default),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(f"{MODULE}.resolve_standard_agent_tool_selections") as resolve,
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v3"
            ) as replace_family,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        resolve.assert_not_called()
        replace_family.assert_not_called()

    def test_matching_managed_v4_default_is_idempotent(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        runtime = _runtime(resource_reference=current.computer_resource_reference)

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(current)),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{MODULE}.list_mounted_computer_resources",
                return_value=_resources(current.computer_resource_reference),
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            _managed_memory_current(),
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v4") as replace,
            patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "current")
        replace.assert_not_called()
        set_default.assert_not_called()

    def test_stale_matching_memory_settings_are_rebound_to_active_release(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        roots = (Path("plugins"),)
        snapshot = _memory_snapshot(settings=_memory_settings())
        currentness = SimpleNamespace(state="stale", snapshot=snapshot)

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=current,
            currentness=currentness,
        ) as dependencies:
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
                plugin_source_roots=roots,
            )

        self.assertEqual(state, "changed")
        dependencies.replace_settings.assert_called_once_with(
            home=None,
            plugin_source_roots=roots,
            plugin_id="ai.branespace.memory.local_vector",
            settings=_memory_settings(),
            expected_revision=snapshot.revision,
            command_origin="local.cli",
            runtime_snapshot=dependencies.runtime.loading_result,
        )
        dependencies.replace_preset.assert_not_called()
        dependencies.set_default.assert_not_called()

    def test_missing_memory_settings_block_without_mutation(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        currentness = SimpleNamespace(state="missing", snapshot=None)

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=current,
            currentness=currentness,
        ) as dependencies:
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        dependencies.replace_settings.assert_not_called()
        dependencies.replace_preset.assert_not_called()
        dependencies.set_default.assert_not_called()

    def test_custom_memory_settings_block_without_mutation(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        custom_settings = _memory_settings()
        custom_settings["embedding_target"] = {
            "provider_id": "example.embedding",
            "model_id": "custom-model",
        }
        currentness = SimpleNamespace(
            state="stale",
            snapshot=_memory_snapshot(settings=custom_settings),
        )

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=current,
            currentness=currentness,
        ) as dependencies:
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        dependencies.replace_settings.assert_not_called()
        dependencies.replace_preset.assert_not_called()
        dependencies.set_default.assert_not_called()

    def test_memory_schema_failure_blocks_without_mutation(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=current,
            currentness=None,
            inspect_side_effect=PluginSettingsContractResolutionError("unavailable"),
        ) as dependencies:
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        dependencies.replace_settings.assert_not_called()
        dependencies.replace_preset.assert_not_called()
        dependencies.set_default.assert_not_called()

    def test_memory_settings_query_failure_blocks_without_mutation(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=current,
            currentness=None,
            inspect_side_effect=PluginSettingsQueryError("unavailable"),
        ) as dependencies:
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        dependencies.replace_settings.assert_not_called()
        dependencies.replace_preset.assert_not_called()
        dependencies.set_default.assert_not_called()

    def test_memory_settings_cas_failure_blocks_preset_mutation(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        currentness = SimpleNamespace(
            state="stale",
            snapshot=_memory_snapshot(settings=_memory_settings()),
        )

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=current,
            currentness=currentness,
            replace_settings_side_effect=PluginSettingsCommandError("conflict"),
        ) as dependencies:
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        dependencies.replace_settings.assert_called_once()
        dependencies.replace_preset.assert_not_called()
        dependencies.set_default.assert_not_called()

    def test_embedding_default_revision_mismatch_blocks_memory_inspection(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        embedding = _embedding()
        stale_default = SimpleNamespace(
            preset_id=embedding.preset_id,
            preset_revision=f"rev_{'f' * 32}",
        )

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=current,
            currentness=SimpleNamespace(
                state="current",
                snapshot=_memory_snapshot(settings=_memory_settings()),
            ),
            embedding=embedding,
            embedding_default=stale_default,
        ) as dependencies:
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        dependencies.inspect_currentness.assert_not_called()
        dependencies.replace_settings.assert_not_called()
        dependencies.replace_preset.assert_not_called()

    def test_matching_managed_v2_default_transitions_through_v3_to_v4(self) -> None:
        inference = _inference()
        current = _sequential(
            computer_resource_reference=_uuid("2"),
            family="agent.run.composition_preset.sequential_trusted_host.v2",
        )
        intermediate = _sequential(
            computer_resource_reference=current.computer_resource_reference,
            family="agent.run.composition_preset.sequential_trusted_host.v3",
            revision=f"rev_{'c' * 32}",
        )
        upgraded = _sequential(
            computer_resource_reference=current.computer_resource_reference,
            revision=f"rev_{'d' * 32}",
        )
        runtime = _runtime(resource_reference=current.computer_resource_reference)

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(current)),
            ),
            patch(f"{MODULE}.get_agent_run_composition_preset", return_value=inference),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{MODULE}.list_mounted_computer_resources",
                return_value=_resources(current.computer_resource_reference),
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v3",
                return_value=SimpleNamespace(preset=intermediate),
            ) as replace_family_v3,
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v4",
                return_value=SimpleNamespace(preset=upgraded),
            ) as replace_family_v4,
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v4") as replace,
            patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset"),
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "changed")
        self.assertEqual(replace_family_v3.call_args.kwargs["preset_id"], current.preset_id)
        self.assertEqual(replace_family_v3.call_args.kwargs["expected_revision"], current.revision)
        self.assertEqual(
            replace_family_v4.call_args.kwargs["expected_revision"],
            intermediate.revision,
        )
        replace.assert_not_called()

    def test_matching_managed_v1_default_is_blocked_without_mutation(self) -> None:
        inference = _inference()
        current = _sequential(
            computer_resource_reference=_uuid("2"),
            family="agent.run.composition_preset.sequential_trusted_host.v1",
        )
        runtime = _runtime(resource_reference=current.computer_resource_reference)

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(current)),
            ),
            patch(f"{MODULE}.get_agent_run_composition_preset", return_value=inference),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v3"
            ) as replace_family,
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v4") as replace,
            patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        replace_family.assert_not_called()
        replace.assert_not_called()
        set_default.assert_not_called()

    def test_newly_ready_tool_is_added_to_managed_default(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        selections = _empty_tool_selections()
        selections.update(
            {
                "web_search_provider_id": "ai.branespace.search.brave.web_search",
                "web_search_provider_plugin_id": "ai.branespace.search.brave",
                "web_search_model_id": "brave-llm-context-v1",
            }
        )
        rebound = _sequential(
            computer_resource_reference=current.computer_resource_reference,
            revision=f"rev_{'c' * 32}",
            **selections,
        )
        runtime = _runtime(resource_reference=current.computer_resource_reference)
        vault = object()

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(current)),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{MODULE}.list_mounted_computer_resources",
                return_value=_resources(current.computer_resource_reference),
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=selections,
            ) as resolve,
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_v4",
                return_value=SimpleNamespace(preset=rebound),
            ) as replace,
            patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
                vault=vault,
            )

        self.assertEqual(state, "changed")
        self.assertEqual(
            replace.call_args.kwargs["web_search_provider_id"],
            "ai.branespace.search.brave.web_search",
        )
        self.assertIs(resolve.call_args.kwargs["vault"], vault)
        set_default.assert_called_once_with(
            home=None,
            preset_id=rebound.preset_id,
            expected_revision=rebound.revision,
            command_origin="local.cli",
        )

    def test_bound_tool_is_not_removed_when_it_is_not_ready(self) -> None:
        inference = _inference()
        current = _sequential(
            computer_resource_reference=_uuid("2"),
            web_search_provider_id="ai.branespace.search.brave.web_search",
            web_search_provider_plugin_id="ai.branespace.search.brave",
            web_search_model_id="brave-llm-context-v1",
        )
        runtime = _runtime(resource_reference=current.computer_resource_reference)

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(current)),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            patch(f"{MODULE}.list_mounted_computer_resources") as list_resources,
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v4") as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        list_resources.assert_not_called()
        replace.assert_not_called()

    def test_ambiguous_tool_routes_do_not_mutate_the_managed_default(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("2"))
        runtime = _runtime(resource_reference=current.computer_resource_reference)

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(current)),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=current,
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                side_effect=StandardAgentToolSelectionAmbiguous,
            ),
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v4") as replace,
            patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        replace.assert_not_called()
        set_default.assert_not_called()

    def test_rebinds_managed_default_to_ready_generation_resource(self) -> None:
        inference = _inference()
        stale = _sequential(computer_resource_reference=_uuid("1"))
        rebound = _sequential(
            computer_resource_reference=_uuid("2"),
            revision=f"rev_{'c' * 32}",
        )
        runtime = _runtime(resource_reference=rebound.computer_resource_reference)

        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(stale)),
            ),
            patch(
                f"{MODULE}.get_agent_run_composition_preset",
                return_value=inference,
            ),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=stale,
            ),
            patch(
                f"{MODULE}.list_mounted_computer_resources",
                return_value=_resources(rebound.computer_resource_reference),
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_v4",
                return_value=SimpleNamespace(preset=rebound),
            ) as replace,
            patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset") as set_default,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "changed")
        self.assertEqual(
            replace.call_args.kwargs["computer_resource_reference"],
            rebound.computer_resource_reference,
        )
        set_default.assert_called_once_with(
            home=None,
            preset_id=rebound.preset_id,
            expected_revision=rebound.revision,
            command_origin="local.cli",
        )


def _inference() -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=f"preset_{'d' * 32}",
        model_provider_id="ai.branespace.provider.openai.default",
        model_provider_plugin_id="ai.branespace.provider.openai",
        model_id="gpt-5.6-terra",
        revision=f"rev_{'d' * 32}",
    )


def _embedding() -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=f"embedding_{'a' * 32}",
        embedding_provider_id="ai.branespace.provider.openai.default",
        embedding_provider_plugin_id="ai.branespace.provider.openai",
        embedding_model_id="text-embedding-3-small",
        revision=f"rev_{'a' * 32}",
        status="active",
    )


def _sequential(
    *,
    computer_resource_reference: str,
    preset_id: str | None = None,
    revision: str = f"rev_{'b' * 32}",
    family: str = "agent.run.composition_preset.sequential_trusted_host.v4",
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=preset_id or standard_sequential_preset_id(_inference().preset_id),
        display_name="Standard agent — gpt-5.6-terra",
        agent_provider_id=("ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"),
        agent_provider_plugin_id="ai.branespace.core.agentic_engine",
        model_provider_id="ai.branespace.provider.openai.default",
        model_provider_plugin_id="ai.branespace.provider.openai",
        model_id="gpt-5.6-terra",
        memory_mode="bound",
        memory_plugin_id="ai.branespace.memory.local_vector",
        memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
        memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
        memory_scope_id="default",
        computer_resource_reference=computer_resource_reference,
        family=family,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
        revision=revision,
        status="active",
    )


def _default(preset: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=preset.preset_id,
        preset_revision=preset.revision,
    )


def _runtime(*, resource_reference: str) -> SimpleNamespace:
    provider = SimpleNamespace(
        provider_id="ai.branespace.provider.computer.local_macos.current_user",
        provider_plugin_id="ai.branespace.provider.computer.local_macos",
    )
    registry = SimpleNamespace(
        descriptors_for=lambda capability_name: (
            (provider,) if capability_name == "computer.execute" else ()
        )
    )
    return SimpleNamespace(
        loading_result=SimpleNamespace(active_capabilities=registry),
        computer_resources=SimpleNamespace(resource_reference=resource_reference),
    )


def _resources(resource_reference: str) -> tuple[SimpleNamespace, ...]:
    return (
        SimpleNamespace(
            execution_ready=True,
            descriptor=SimpleNamespace(resource_reference=resource_reference),
        ),
    )


def _empty_tool_selections() -> dict[str, str | None]:
    return {
        "image_generation_provider_id": None,
        "image_generation_provider_plugin_id": None,
        "image_generation_model_id": None,
        "web_search_provider_id": None,
        "web_search_provider_plugin_id": None,
        "web_search_model_id": None,
    }


def _memory_settings() -> dict[str, object]:
    return {
        "retention_target": {
            "provider_id": "ai.branespace.provider.openai.default",
            "model_id": "gpt-5.6-terra",
        },
        "embedding_target": {
            "provider_id": "ai.branespace.provider.openai.default",
            "model_id": "text-embedding-3-small",
        },
    }


def _memory_snapshot(*, settings: dict[str, object]) -> SimpleNamespace:
    return SimpleNamespace(
        revision=f"settings_{'a' * 32}",
        settings=settings,
    )


@contextmanager
def _managed_memory_current() -> Iterator[None]:
    embedding = _embedding()
    currentness = SimpleNamespace(
        state="current",
        snapshot=_memory_snapshot(settings=_memory_settings()),
    )
    with (
        patch(
            f"{MODULE}.list_model_embedding_target_presets",
            return_value=SimpleNamespace(default=_default(embedding)),
        ),
        patch(
            f"{MODULE}.get_model_embedding_target_preset",
            return_value=embedding,
        ),
        patch(
            f"{MODULE}.inspect_standard_memory_settings_currentness",
            return_value=currentness,
        ),
    ):
        yield


@contextmanager
def _managed_reconciliation_dependencies(
    *,
    inference: SimpleNamespace,
    sequential: SimpleNamespace,
    currentness: SimpleNamespace | None,
    embedding: SimpleNamespace | None = None,
    embedding_default: SimpleNamespace | None = None,
    inspect_side_effect: Exception | None = None,
    replace_settings_side_effect: Exception | None = None,
) -> Iterator[SimpleNamespace]:
    selected_embedding = embedding or _embedding()
    runtime = _runtime(resource_reference=sequential.computer_resource_reference)
    with (
        patch(
            f"{MODULE}.list_agent_run_composition_presets",
            return_value=SimpleNamespace(default=_default(inference)),
        ),
        patch(
            f"{MODULE}.list_sequential_agent_run_composition_presets",
            return_value=SimpleNamespace(default=_default(sequential)),
        ),
        patch(f"{MODULE}.get_agent_run_composition_preset", return_value=inference),
        patch(
            f"{MODULE}.get_sequential_agent_run_composition_preset",
            return_value=sequential,
        ),
        patch(
            f"{MODULE}.resolve_standard_agent_tool_selections",
            return_value=_empty_tool_selections(),
        ),
        patch(
            f"{MODULE}.list_mounted_computer_resources",
            return_value=_resources(sequential.computer_resource_reference),
        ),
        patch(
            f"{MODULE}.list_model_embedding_target_presets",
            return_value=SimpleNamespace(default=embedding_default or _default(selected_embedding)),
        ),
        patch(
            f"{MODULE}.get_model_embedding_target_preset",
            return_value=selected_embedding,
        ),
        patch(
            f"{MODULE}.inspect_standard_memory_settings_currentness",
            return_value=currentness,
            side_effect=inspect_side_effect,
        ) as inspect_currentness,
        patch(
            f"{MODULE}.replace_plugin_settings",
            return_value=SimpleNamespace(revision=f"settings_{'b' * 32}"),
            side_effect=replace_settings_side_effect,
        ) as replace_settings,
        patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v4") as replace_preset,
        patch(f"{MODULE}.set_default_sequential_agent_run_composition_preset") as set_default,
    ):
        yield SimpleNamespace(
            runtime=runtime,
            inspect_currentness=inspect_currentness,
            replace_settings=replace_settings,
            replace_preset=replace_preset,
            set_default=set_default,
        )


def _uuid(character: str) -> str:
    return f"{character * 8}-{character * 4}-4{character * 3}-8{character * 3}-{character * 12}"
