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
    _embedding,
    _empty_tool_selections,
    _inference,
    _managed_reconciliation_dependencies,
    _memory_settings,
    _memory_snapshot,
    _sequential,
    _uuid,
)


class StandardSequentialPresetRuntimeReconciliationTests(TestCase):
    def setUp(self):
        self.storage = SimpleNamespace(provider=object(), _legacy_local_reads_allowed=True)
        self.enterContext(patch(f"{MODULE}._revision_in_use", return_value=False))

    def _reconcile(self, dependencies: SimpleNamespace, **kwargs: object) -> str:
        return reconcile_standard_sequential_preset_resource_state(
            storage_context=self.storage,
            home=None,
            mounted_runtime=dependencies.runtime,
            **kwargs,
        )

    def test_adding_tools_to_the_standard_agent_makes_it_user_managed(self) -> None:
        current = _sequential(computer_resource_reference=_uuid("2"))
        with (
            _managed_reconciliation_dependencies(
                sequential=current,
                get_sequential_side_effect=SequentialAgentRunCompositionPresetQueryNotFound,
            ) as deps,
            patch(f"{MODULE}.FunctionToolPresetService") as tool_profiles,
        ):
            self.assertEqual(self._reconcile(deps), "not_managed")
        tool_profiles.assert_called_once_with(home=None, storage_provider=self.storage.provider)
        tool_profiles.return_value.get.assert_called_once_with(current.preset_id)
        deps.resolve_tools.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_exact_shape_custom_default_is_not_mutated(self) -> None:
        custom = _sequential(preset_id=f"preset_{'e' * 32}", computer_resource_reference=_uuid("2"))
        with _managed_reconciliation_dependencies(sequential=custom) as deps:
            self.assertEqual(self._reconcile(deps), "not_managed")
        deps.get_sequential.assert_not_called()
        deps.resolve_tools.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_custom_same_plugin_tool_route_is_not_standard(self) -> None:
        inference = _inference()
        selected = {
            **_empty_tool_selections(),
            "web_search_provider_id": "ai.branespace.provider.openai.web_search",
            "web_search_provider_plugin_id": inference.model_provider_plugin_id,
            "web_search_model_id": inference.model_id,
        }
        custom = _sequential(
            computer_resource_reference=_uuid("2"),
            web_search_provider_id="example.openai.custom-web-search",
            web_search_provider_plugin_id=inference.model_provider_plugin_id,
            web_search_model_id=inference.model_id,
        )
        self.assertFalse(
            _is_standard_default(sequential=custom, inference=inference, tool_selections=selected)
        )

    def test_inference_default_revision_mismatch_is_not_reconciled(self) -> None:
        inference = _inference()
        stale = SimpleNamespace(preset_id=inference.preset_id, preset_revision=f"rev_{'f' * 32}")
        with _managed_reconciliation_dependencies(
            inference=inference, inference_default=stale
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.get_sequential.assert_not_called()
        deps.resolve_tools.assert_not_called()

    def test_sequential_default_revision_mismatch_is_not_reconciled(self) -> None:
        current = _sequential(computer_resource_reference=_uuid("2"))
        stale = SimpleNamespace(preset_id=current.preset_id, preset_revision=f"rev_{'f' * 32}")
        with _managed_reconciliation_dependencies(
            sequential=current, sequential_default=stale
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.resolve_tools.assert_not_called()
        deps.replace_family.assert_not_called()

    def test_matching_managed_v5_default_is_idempotent(self) -> None:
        with _managed_reconciliation_dependencies() as deps:
            self.assertEqual(self._reconcile(deps), "current")
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_stale_matching_memory_settings_are_rebound_to_active_release(self) -> None:
        roots = (Path("plugins"),)
        snapshot = _memory_snapshot(settings=_memory_settings())
        with _managed_reconciliation_dependencies(
            currentness=SimpleNamespace(state="stale", snapshot=snapshot)
        ) as deps:
            self.assertEqual(self._reconcile(deps, plugin_source_roots=roots), "changed")
        deps.replace_settings.assert_called_once_with(
            home=None,
            storage_provider=self.storage.provider,
            plugin_source_roots=roots,
            plugin_id="ai.branespace.memory.local_vector",
            settings=_memory_settings(),
            expected_revision=snapshot.revision,
            command_origin="local.cli",
            runtime_snapshot=deps.runtime.loading_result,
        )
        deps.replace_preset.assert_not_called()

    def test_missing_memory_settings_block_without_mutation(self) -> None:
        with _managed_reconciliation_dependencies(
            currentness=SimpleNamespace(state="missing", snapshot=None)
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_custom_memory_settings_block_without_mutation(self) -> None:
        custom_settings = {
            **_memory_settings(),
            "embedding_target": {"provider_id": "example.embedding", "model_id": "custom-model"},
        }
        with _managed_reconciliation_dependencies(
            currentness=SimpleNamespace(
                state="stale", snapshot=_memory_snapshot(settings=custom_settings)
            )
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_memory_schema_failure_blocks_without_mutation(self) -> None:
        with _managed_reconciliation_dependencies(
            currentness=None,
            inspect_side_effect=PluginSettingsContractResolutionError("unavailable"),
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_memory_settings_query_failure_blocks_without_mutation(self) -> None:
        with _managed_reconciliation_dependencies(
            currentness=None, inspect_side_effect=PluginSettingsQueryError("unavailable")
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_memory_settings_cas_failure_blocks_preset_mutation(self) -> None:
        with _managed_reconciliation_dependencies(
            currentness=SimpleNamespace(
                state="stale", snapshot=_memory_snapshot(settings=_memory_settings())
            ),
            replace_settings_side_effect=PluginSettingsCommandError("conflict"),
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.replace_settings.assert_called_once()
        deps.replace_preset.assert_not_called()

    def test_embedding_default_revision_mismatch_blocks_memory_inspection(self) -> None:
        embedding = _embedding()
        stale = SimpleNamespace(preset_id=embedding.preset_id, preset_revision=f"rev_{'f' * 32}")
        with _managed_reconciliation_dependencies(
            embedding=embedding, embedding_default=stale
        ) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.inspect_currentness.assert_not_called()
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_historical_managed_v2_and_v3_defaults_are_not_silently_upgraded(self) -> None:
        for family in (
            "agent.run.composition_preset.sequential_trusted_host.v2",
            "agent.run.composition_preset.sequential_trusted_host.v3",
        ):
            with (
                self.subTest(family=family),
                _managed_reconciliation_dependencies(
                    sequential=_sequential(computer_resource_reference=_uuid("2"), family=family)
                ) as deps,
            ):
                self.assertEqual(self._reconcile(deps), "blocked")
                deps.resolve_tools.assert_not_called()
                deps.replace_family.assert_not_called()

    def test_matching_managed_v1_default_is_blocked_without_mutation(self) -> None:
        current = _sequential(
            computer_resource_reference=_uuid("2"),
            family="agent.run.composition_preset.sequential_trusted_host.v1",
        )
        with _managed_reconciliation_dependencies(sequential=current) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.replace_family.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_newly_ready_tool_is_added_to_managed_default(self) -> None:
        current = _sequential(computer_resource_reference=_uuid("2"))
        selections = {
            **_empty_tool_selections(),
            "web_search_provider_id": "ai.branespace.search.brave.web_search",
            "web_search_provider_plugin_id": "ai.branespace.search.brave",
            "web_search_model_id": "brave-llm-context-v1",
        }
        vault = object()
        with _managed_reconciliation_dependencies(
            sequential=current,
            tool_selections=selections,
        ) as deps:
            self.assertEqual(self._reconcile(deps, vault=vault), "changed")
        deps.replace_preset.assert_called_once()
        self.assertEqual(
            deps.replace_preset.call_args.kwargs["web_search_provider_id"],
            "ai.branespace.search.brave.web_search",
        )
        self.assertIs(deps.resolve_tools.call_args.kwargs["vault"], vault)

    def test_bound_tool_is_not_removed_when_it_is_not_ready(self) -> None:
        current = _sequential(
            computer_resource_reference=_uuid("2"),
            web_search_provider_id="ai.branespace.search.brave.web_search",
            web_search_provider_plugin_id="ai.branespace.search.brave",
            web_search_model_id="brave-llm-context-v1",
        )
        with _managed_reconciliation_dependencies(sequential=current) as deps:
            self.assertEqual(self._reconcile(deps), "blocked")
        deps.replace_preset.assert_not_called()

    def test_new_live_resource_reference_does_not_rewrite_managed_v5_default(self) -> None:
        current = _sequential(computer_resource_reference=_uuid("1"))
        with _managed_reconciliation_dependencies(
            sequential=current, resource_reference=_uuid("2")
        ) as deps:
            self.assertEqual(self._reconcile(deps), "current")
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_exact_legacy_managed_name_is_modernized_once(self) -> None:
        legacy = _sequential(
            computer_resource_reference=_uuid("1"),
            display_name="Standard agent — gpt-5.6-terra",
        )
        renamed = _sequential(computer_resource_reference=_uuid("1"), revision=f"rev_{'c' * 32}")
        with _managed_reconciliation_dependencies(
            sequential=legacy,
            resource_reference=_uuid("2"),
        ) as deps:
            self.assertEqual(self._reconcile(deps), "changed")
        deps.replace_preset.assert_called_once()
        self.assertEqual(
            deps.replace_preset.call_args.kwargs["display_name"], "Agent — gpt-5.6-terra"
        )

        with _managed_reconciliation_dependencies(sequential=renamed) as deps:
            self.assertEqual(self._reconcile(deps), "current")
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()

    def test_nonterminal_v5_revision_blocks_automatic_change_before_any_mutation(self) -> None:
        legacy_name = _sequential(
            computer_resource_reference=_uuid("1"),
            display_name="Standard agent — gpt-5.6-terra",
        )
        with (
            _managed_reconciliation_dependencies(
                sequential=legacy_name,
                currentness=SimpleNamespace(
                    state="stale", snapshot=_memory_snapshot(settings=_memory_settings())
                ),
            ) as deps,
            patch(f"{MODULE}._revision_in_use", return_value=True) as has_nonterminal,
        ):
            self.assertEqual(self._reconcile(deps), "blocked")

        has_nonterminal.assert_called_once()
        self.assertIs(has_nonterminal.call_args.args[0], self.storage.provider)
        self.assertEqual(has_nonterminal.call_args.kwargs["preset_id"], legacy_name.preset_id)
        self.assertEqual(has_nonterminal.call_args.kwargs["preset_revision"], legacy_name.revision)
        deps.inspect_currentness.assert_not_called()
        deps.replace_settings.assert_not_called()
        deps.replace_preset.assert_not_called()
