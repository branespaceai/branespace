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
    reconcile_sequential_preset_computer_selections,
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
from branespace.app.services.plugin_runtime.computer.computer_mount_state import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetQueryNotFound,
)
from branespace.app.services.sequential_agent_run_composition_presets.legacy_computer_selection import (
    LegacyV4ComputerSelectionLineageUnavailable,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)

MODULE = "branespace.app.services.onboarding.runtime_reconciliation"


class StandardSequentialPresetRuntimeReconciliationTests(TestCase):
    def test_adding_tools_to_the_standard_agent_makes_it_user_managed(self):
        inference, current = _inference(), _sequential(computer_resource_reference=_uuid("2"))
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
                side_effect=SequentialAgentRunCompositionPresetQueryNotFound,
            ),
            patch(f"{MODULE}.FunctionToolPresetService") as tool_profiles,
            patch(f"{MODULE}.resolve_standard_agent_tool_selections") as resolve,
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace,
        ):
            self.assertEqual(
                reconcile_standard_sequential_preset_resource_state(
                    home=None,
                    mounted_runtime=_runtime(resource_reference=_uuid("2")),
                ),
                "not_managed",
            )
        tool_profiles.return_value.get.assert_called_once_with(current.preset_id)
        resolve.assert_not_called()
        replace.assert_not_called()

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
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "not_managed")
        get.assert_not_called()
        resolve.assert_not_called()
        replace.assert_not_called()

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
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5"
            ) as replace_family,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        resolve.assert_not_called()
        replace_family.assert_not_called()

    def test_matching_managed_v5_default_is_idempotent(self) -> None:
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
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            _managed_memory_current(),
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "current")
        replace.assert_not_called()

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

    def test_historical_managed_v2_and_v3_defaults_are_not_silently_upgraded(self) -> None:
        inference = _inference()
        for family in (
            "agent.run.composition_preset.sequential_trusted_host.v2",
            "agent.run.composition_preset.sequential_trusted_host.v3",
        ):
            with self.subTest(family=family):
                current = _sequential(
                    computer_resource_reference=_uuid("2"),
                    family=family,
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
                    patch(f"{MODULE}.resolve_standard_agent_tool_selections") as resolve,
                    patch(
                        f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5"
                    ) as replace,
                ):
                    state = reconcile_standard_sequential_preset_resource_state(
                        home=None,
                        mounted_runtime=runtime,
                    )

                self.assertEqual(state, "blocked")
                resolve.assert_not_called()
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
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5"
            ) as replace_family,
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        replace_family.assert_not_called()
        replace.assert_not_called()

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
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=selections,
            ) as resolve,
            patch(
                f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
                return_value=False,
            ),
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_v5",
                return_value=SimpleNamespace(preset=rebound),
            ) as replace,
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
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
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
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        replace.assert_not_called()

    def test_new_live_resource_reference_does_not_rewrite_managed_v5_default(self) -> None:
        inference = _inference()
        current = _sequential(computer_resource_reference=_uuid("1"))
        runtime = _runtime(resource_reference=_uuid("2"))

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
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_v5",
            ) as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "current")
        replace.assert_not_called()

    def test_exact_legacy_managed_name_is_modernized_once(self) -> None:
        inference = _inference()
        legacy = _sequential(
            computer_resource_reference=_uuid("1"),
            display_name="Standard agent — gpt-5.6-terra",
        )
        renamed = _sequential(
            computer_resource_reference=_uuid("1"),
            revision=f"rev_{'c' * 32}",
        )
        runtime = _runtime(resource_reference=_uuid("2"))
        with (
            patch(
                f"{MODULE}.list_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(inference)),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(default=_default(legacy)),
            ),
            patch(f"{MODULE}.get_agent_run_composition_preset", return_value=inference),
            patch(
                f"{MODULE}.get_sequential_agent_run_composition_preset",
                return_value=legacy,
            ),
            patch(
                f"{MODULE}.resolve_standard_agent_tool_selections",
                return_value=_empty_tool_selections(),
            ),
            patch(
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
                return_value=False,
            ),
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_v5",
                return_value=SimpleNamespace(preset=renamed),
            ) as replace,
        ):
            first_state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(first_state, "changed")
        self.assertEqual(replace.call_args.kwargs["display_name"], "Agent — gpt-5.6-terra")

        with _managed_reconciliation_dependencies(
            inference=inference,
            sequential=renamed,
            currentness=SimpleNamespace(
                state="current",
                snapshot=_memory_snapshot(settings=_memory_settings()),
            ),
        ) as dependencies:
            second_state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(second_state, "current")
        dependencies.replace_preset.assert_not_called()

    def test_nonterminal_v5_revision_blocks_automatic_change_before_any_mutation(
        self,
    ) -> None:
        inference = _inference()
        legacy_name = _sequential(
            computer_resource_reference=_uuid("1"),
            display_name="Standard agent — gpt-5.6-terra",
        )
        with (
            _managed_reconciliation_dependencies(
                inference=inference,
                sequential=legacy_name,
                currentness=SimpleNamespace(
                    state="stale",
                    snapshot=_memory_snapshot(settings=_memory_settings()),
                ),
            ) as dependencies,
            patch(
                f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
                return_value=True,
            ) as has_nonterminal,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        has_nonterminal.assert_called_once()
        self.assertIsInstance(has_nonterminal.call_args.kwargs["path"], Path)
        self.assertEqual(
            has_nonterminal.call_args.kwargs["preset_id"],
            legacy_name.preset_id,
        )
        self.assertEqual(
            has_nonterminal.call_args.kwargs["preset_revision"],
            legacy_name.revision,
        )
        dependencies.inspect_currentness.assert_not_called()
        dependencies.replace_settings.assert_not_called()
        dependencies.replace_preset.assert_not_called()


class SequentialPresetComputerSelectionMigrationTests(TestCase):
    def test_live_reference_migrates_once_and_second_restart_is_idempotent(self) -> None:
        legacy = _sequential(
            computer_resource_reference=_uuid("1"),
            family="agent.run.composition_preset.sequential_trusted_host.v4",
        )
        current = SimpleNamespace(
            **{
                **vars(legacy),
                "family": "agent.run.composition_preset.sequential_trusted_host.v5",
                "computer_selection_id": "sha256:" + "1" * 64,
            }
        )
        selection_id = ComputerSelectionId(current.computer_selection_id)
        catalog = SimpleNamespace(
            resolve_current_selection_id_for_resource_reference=(lambda **_kwargs: selection_id),
            resolve_current_resource_reference_for_selection=(lambda **_kwargs: _uuid("2")),
        )
        runtime = SimpleNamespace(computer_resources=catalog)
        pages = (
            SimpleNamespace(presets=(legacy,), next_after_preset_id=None),
            SimpleNamespace(presets=(current,), next_after_preset_id=None),
        )

        with (
            patch(
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                side_effect=pages,
            ),
            patch(
                f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
                return_value=False,
            ),
            patch(f"{MODULE}.resolve_legacy_v4_computer_selection_from_managed_lineage") as lineage,
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5",
                return_value=SimpleNamespace(changed=True),
            ) as replace,
        ):
            first_changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=runtime,
            )
            second_changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=runtime,
            )

        self.assertTrue(first_changed)
        self.assertFalse(second_changed)
        lineage.assert_not_called()
        replace.assert_called_once()
        self.assertEqual(replace.call_args.kwargs["preset_id"], legacy.preset_id)
        self.assertEqual(replace.call_args.kwargs["expected_revision"], legacy.revision)
        self.assertEqual(replace.call_args.kwargs["display_name"], legacy.display_name)
        self.assertIs(replace.call_args.kwargs["computer_selection_id"], selection_id)

    def test_stale_reference_uses_exact_managed_lineage_then_current_selection(self) -> None:
        legacy = _sequential(
            computer_resource_reference=_uuid("1"),
            family="agent.run.composition_preset.sequential_trusted_host.v4",
        )
        selection_id = ComputerSelectionId("sha256:" + "2" * 64)
        catalog = SimpleNamespace(
            resolve_current_selection_id_for_resource_reference=(
                lambda **_kwargs: _raise_mounted_unavailable()
            ),
            resolve_current_resource_reference_for_selection=(lambda **_kwargs: _uuid("2")),
        )

        with (
            patch(
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    presets=(legacy,),
                    next_after_preset_id=None,
                ),
            ),
            patch(
                f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
                return_value=False,
            ),
            patch(
                f"{MODULE}.resolve_legacy_v4_computer_selection_from_managed_lineage",
                return_value=selection_id,
            ) as lineage,
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5",
                return_value=SimpleNamespace(changed=True),
            ) as replace,
        ):
            changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=SimpleNamespace(computer_resources=catalog),
            )

        self.assertTrue(changed)
        lineage.assert_called_once_with(
            home=None,
            preset_id=legacy.preset_id,
            preset_revision=legacy.revision,
            computer_resource_reference=legacy.computer_resource_reference,
        )
        self.assertIs(replace.call_args.kwargs["computer_selection_id"], selection_id)

    def test_nonterminal_revision_is_skipped_before_any_lineage_resolution(self) -> None:
        legacy = _sequential(
            computer_resource_reference=_uuid("1"),
            family="agent.run.composition_preset.sequential_trusted_host.v4",
        )
        catalog = SimpleNamespace()
        with (
            patch(
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    presets=(legacy,),
                    next_after_preset_id=None,
                ),
            ),
            patch(
                f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
                return_value=True,
            ),
            patch(f"{MODULE}.resolve_legacy_v4_computer_selection_from_managed_lineage") as lineage,
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5") as replace,
        ):
            changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=SimpleNamespace(computer_resources=catalog),
            )

        self.assertFalse(changed)
        lineage.assert_not_called()
        replace.assert_not_called()

    def test_unprovable_profile_does_not_block_an_independently_provable_profile(self) -> None:
        unprovable = _sequential(
            preset_id=f"preset_{'a' * 32}",
            computer_resource_reference=_uuid("1"),
            family="agent.run.composition_preset.sequential_trusted_host.v4",
        )
        provable = _sequential(
            preset_id=f"preset_{'b' * 32}",
            computer_resource_reference=_uuid("2"),
            family="agent.run.composition_preset.sequential_trusted_host.v4",
        )
        selection_id = ComputerSelectionId("sha256:" + "3" * 64)

        def resolve_live(*, resource_reference: str, **_kwargs: object) -> ComputerSelectionId:
            if resource_reference == unprovable.computer_resource_reference:
                _raise_mounted_unavailable()
            return selection_id

        catalog = SimpleNamespace(
            resolve_current_selection_id_for_resource_reference=resolve_live,
        )
        with (
            patch(
                f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                f"{MODULE}.list_sequential_agent_run_composition_presets",
                return_value=SimpleNamespace(
                    presets=(unprovable, provable),
                    next_after_preset_id=None,
                ),
            ),
            patch(
                f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
                return_value=False,
            ),
            patch(
                f"{MODULE}.resolve_legacy_v4_computer_selection_from_managed_lineage",
                side_effect=LegacyV4ComputerSelectionLineageUnavailable,
            ),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5",
                return_value=SimpleNamespace(changed=True),
            ) as replace,
        ):
            changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=SimpleNamespace(computer_resources=catalog),
            )

        self.assertTrue(changed)
        replace.assert_called_once()
        self.assertEqual(replace.call_args.kwargs["preset_id"], provable.preset_id)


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
    computer_selection_id: str = "sha256:" + "a" * 64,
    display_name: str = "Agent — gpt-5.6-terra",
    preset_id: str | None = None,
    revision: str = f"rev_{'b' * 32}",
    family: str = "agent.run.composition_preset.sequential_trusted_host.v5",
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        preset_id=preset_id or standard_sequential_preset_id(_inference().preset_id),
        display_name=display_name,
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
        computer_selection_id=computer_selection_id,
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
        computer_resources=SimpleNamespace(
            resource_reference=resource_reference,
            resolve_current_resource_reference_for_selection=(lambda **_kwargs: resource_reference),
        ),
    )


def _raise_mounted_unavailable() -> None:
    raise MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)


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
        patch(
            f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
            return_value=(),
        ),
        patch(
            f"{MODULE}.has_nonterminal_agent_turn_for_sequential_preset_revision",
            return_value=False,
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
            f"{MODULE}.durable_quarantined_computer_resource_lock_ids",
            return_value=(),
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
        patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace_preset,
    ):
        yield SimpleNamespace(
            runtime=runtime,
            inspect_currentness=inspect_currentness,
            replace_settings=replace_settings,
            replace_preset=replace_preset,
        )


def _uuid(character: str) -> str:
    return f"{character * 8}-{character * 4}-4{character * 3}-8{character * 3}-{character * 12}"
