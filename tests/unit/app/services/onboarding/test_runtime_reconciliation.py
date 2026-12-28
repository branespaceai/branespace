from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandError,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    reconcile_standard_sequential_preset_resource_state,
)
from tests.unit.app.services.onboarding.runtime_reconciliation_fixtures import (
    MODULE,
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

    def test_historical_managed_defaults_are_not_silently_upgraded(self) -> None:
        for family in (
            "agent.run.composition_preset.sequential_trusted_host.v1",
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
