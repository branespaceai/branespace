"""Legacy computer selection migration remains separate from managed profiles."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from branespace.app.services.agents.sequential_presets.legacy_computer_selection import (
    LegacyV4ComputerSelectionLineageUnavailable,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    reconcile_sequential_preset_computer_selections,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from tests.unit.app.services.onboarding.runtime_reconciliation_fixtures import (
    MODULE,
    _raise_mounted_unavailable,
    _sequential,
    _uuid,
)


def _legacy_preset(reference_digit: str, *, preset_id: str | None = None):
    return _sequential(
        preset_id=preset_id,
        computer_resource_reference=_uuid(reference_digit),
        family="agent.run.composition_preset.sequential_trusted_host.v4",
    )


@contextmanager
def _migration_inputs(*presets, revision_in_use=False):
    with (
        patch(f"{MODULE}.durable_quarantined_computer_resource_lock_ids", return_value=()),
        patch(f"{MODULE}.list_sequential_agent_run_composition_presets") as listing,
        patch(f"{MODULE}._revision_in_use", return_value=revision_in_use),
        patch(f"{MODULE}.resolve_legacy_v4_computer_selection_from_managed_lineage") as lineage,
        patch(f"{MODULE}.replace_sequential_agent_run_composition_preset_family_v5") as replace,
    ):
        if presets:
            listing.return_value = SimpleNamespace(presets=presets, next_after_preset_id=None)
        yield listing, lineage, replace


class SequentialPresetComputerSelectionMigrationTests(TestCase):
    def setUp(self):
        self.storage = SimpleNamespace(
            provider=Mock(), _legacy_local_reads_allowed=True, close=Mock()
        )
        self.enterContext(
            patch(f"{MODULE}.select_sequential_profile_storage", return_value=self.storage)
        )

    def test_live_reference_migrates_once_and_second_restart_is_idempotent(self) -> None:
        legacy = _legacy_preset("1")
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

        with _migration_inputs() as (listing, lineage, replace):
            listing.side_effect = pages
            replace.return_value = SimpleNamespace(changed=True)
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
        legacy = _legacy_preset("1")
        selection_id = ComputerSelectionId("sha256:" + "2" * 64)
        catalog = SimpleNamespace(
            resolve_current_selection_id_for_resource_reference=(
                lambda **_kwargs: _raise_mounted_unavailable()
            ),
            resolve_current_resource_reference_for_selection=(lambda **_kwargs: _uuid("2")),
        )

        with _migration_inputs(legacy) as (_, lineage, replace):
            lineage.return_value = selection_id
            replace.return_value = SimpleNamespace(changed=True)
            changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=SimpleNamespace(computer_resources=catalog),
            )

        self.assertTrue(changed)
        lineage.assert_called_once_with(
            storage_provider=self.storage.provider,
            preset_id=legacy.preset_id,
            preset_revision=legacy.revision,
            computer_resource_reference=legacy.computer_resource_reference,
        )
        self.assertIs(replace.call_args.kwargs["computer_selection_id"], selection_id)

    def test_nonterminal_revision_is_skipped_before_any_lineage_resolution(self) -> None:
        legacy = _legacy_preset("1")
        catalog = SimpleNamespace()
        with _migration_inputs(legacy, revision_in_use=True) as (_, lineage, replace):
            changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=SimpleNamespace(computer_resources=catalog),
            )

        self.assertFalse(changed)
        lineage.assert_not_called()
        replace.assert_not_called()

    def test_unprovable_profile_does_not_block_an_independently_provable_profile(self) -> None:
        unprovable = _legacy_preset("1", preset_id=f"preset_{'a' * 32}")
        provable = _legacy_preset("2", preset_id=f"preset_{'b' * 32}")
        selection_id = ComputerSelectionId("sha256:" + "3" * 64)

        def resolve_live(*, resource_reference: str, **_kwargs: object) -> ComputerSelectionId:
            if resource_reference == unprovable.computer_resource_reference:
                _raise_mounted_unavailable()
            return selection_id

        catalog = SimpleNamespace(
            resolve_current_selection_id_for_resource_reference=resolve_live,
        )
        with _migration_inputs(unprovable, provable) as (_, lineage, replace):
            lineage.side_effect = LegacyV4ComputerSelectionLineageUnavailable
            replace.return_value = SimpleNamespace(changed=True)
            changed = reconcile_sequential_preset_computer_selections(
                home=None,
                mounted_runtime=SimpleNamespace(computer_resources=catalog),
            )

        self.assertTrue(changed)
        replace.assert_called_once()
        self.assertEqual(replace.call_args.kwargs["preset_id"], provable.preset_id)
