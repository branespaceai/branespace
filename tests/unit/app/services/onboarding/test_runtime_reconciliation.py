from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetQueryNotFound,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandError,
    PluginSettingsQueryError,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsContractResolutionError,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    _is_standard_default,
    reconcile_standard_sequential_preset_resource_state,
)
from tests.unit.app.services.onboarding.runtime_reconciliation_fixtures import (
    MODULE,
    _default,
    _embedding,
    _empty_tool_selections,
    _inference,
    _managed_memory_current,
    _managed_reconciliation_dependencies,
    _memory_settings,
    _memory_snapshot,
    _runtime,
    _sequential,
    _uuid,
)


class StandardSequentialPresetRuntimeReconciliationTests(TestCase):
    def setUp(self):
        self.storage = SimpleNamespace(provider=object(), _legacy_local_reads_allowed=True)
        self.enterContext(patch(f"{MODULE}._revision_in_use", return_value=False))

    def test_adding_tools_to_the_standard_agent_makes_it_user_managed(self):
        inference, current = _inference(), _sequential(computer_resource_reference=_uuid("2"))
        storage = SimpleNamespace(provider=object(), _legacy_local_reads_allowed=True)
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
                    storage_context=storage,
                ),
                "not_managed",
            )
        tool_profiles.assert_called_once_with(home=None, storage_provider=storage.provider)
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
                home=None,
                mounted_runtime=dependencies.runtime,
                plugin_source_roots=roots,
            )

        self.assertEqual(state, "changed")
        dependencies.replace_settings.assert_called_once_with(
            home=None,
            storage_provider=self.storage.provider,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                        storage_context=self.storage,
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
                storage_context=self.storage,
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
                f"{MODULE}._revision_in_use",
                return_value=False,
            ),
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_v5",
                return_value=SimpleNamespace(preset=rebound),
            ) as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                storage_context=self.storage,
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
                storage_context=self.storage,
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "blocked")
        replace.assert_not_called()

    def test_omitted_optional_routes_keep_an_unbound_managed_default_current(self) -> None:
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
                return_value=_empty_tool_selections(),
            ),
            patch(f"{MODULE}.durable_quarantined_computer_resource_lock_ids", return_value=()),
            _managed_memory_current(),
            patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_v5") as replace,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                storage_context=self.storage,
                home=None,
                mounted_runtime=runtime,
            )

        self.assertEqual(state, "current")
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
                storage_context=self.storage,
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
                f"{MODULE}._revision_in_use",
                return_value=False,
            ),
            _managed_memory_current(),
            patch(
                f"{MODULE}.replace_sequential_agent_run_composition_preset_v5",
                return_value=SimpleNamespace(preset=renamed),
            ) as replace,
        ):
            first_state = reconcile_standard_sequential_preset_resource_state(
                storage_context=self.storage,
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
                storage_context=self.storage,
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
                f"{MODULE}._revision_in_use",
                return_value=True,
            ) as has_nonterminal,
        ):
            state = reconcile_standard_sequential_preset_resource_state(
                storage_context=self.storage,
                home=None,
                mounted_runtime=dependencies.runtime,
            )

        self.assertEqual(state, "blocked")
        has_nonterminal.assert_called_once()
        self.assertIs(has_nonterminal.call_args.args[0], self.storage.provider)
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
