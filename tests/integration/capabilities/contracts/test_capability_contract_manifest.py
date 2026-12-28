from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
    plugin_is_currently_activated,
)
from tests.support.capabilities.capability_contract_fixture import (
    valid_manifest_data,
    valid_reference,
)


class CapabilityContractManifestTests(unittest.TestCase):
    def test_requirement_must_name_a_required_capability(self) -> None:
        data = valid_manifest_data()
        data["capabilities"]["contract_requirements"] = [
            {"name": "fixture.other", "accepts": [valid_reference()]}
        ]

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "must also appear in capabilities.requires",
        ):
            PluginManifest.from_source_mapping(data)

    def test_duplicate_reference_identity_is_rejected_even_with_changed_digest(self) -> None:
        data = valid_manifest_data()
        second = valid_reference()
        second["contract_digest"] = "sha256:" + "b" * 64
        data["capabilities"]["provides"][0]["contract_references"] = [
            valid_reference(),
            second,
        ]

        with self.assertRaisesRegex(PluginManifestValidationError, "must not contain duplicates"):
            PluginManifest.from_source_mapping(data)

    def test_unresolved_reference_does_not_block_activation_manifest_validation(self) -> None:
        data = valid_manifest_data()
        data["capabilities"]["provides"][0]["contract_references"] = [valid_reference()]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            path = root / "fixture.run" / "plugin.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(data), encoding="utf-8")

            discovery = discover_source_plugins([root])
            candidates = discover_activation_manifest_candidates(discovery)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        self.assertIsNotNone(candidates[0].manifest)
        self.assertIsNone(candidates[0].validation_error)

    def test_changed_reference_stales_activation_and_new_success_restores_it(self) -> None:
        before = PluginManifest.from_mapping(valid_manifest_data())
        changed_data = valid_manifest_data()
        changed_data["capabilities"]["provides"][0]["contract_references"] = [valid_reference()]
        after = PluginManifest.from_mapping(changed_data)
        lifecycle = PluginLifecycleRecord(
            plugin_id="fixture.run",
            name="Fixture Run",
            version="0.1.0",
            state=PluginLifecycleState.ENABLED,
            source_root="/plugins",
            manifest_path="/plugins/fixture.run/plugin.json",
            installed_at="2026-07-11T00:00:00.000Z",
            updated_at="2026-07-11T00:00:00.000Z",
        )
        old_success = activation_success_event(sequence=1, manifest=before)
        old_statuses = activation_statuses_from_events([old_success])

        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/plugins/fixture.run/plugin.json",
                manifest=before,
                statuses=old_statuses,
            )
        )
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/plugins/fixture.run/plugin.json",
                manifest=after,
                statuses=old_statuses,
            )
        )

        new_statuses = activation_statuses_from_events(
            [old_success, activation_success_event(sequence=2, manifest=after)]
        )

        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/plugins/fixture.run/plugin.json",
                manifest=after,
                statuses=new_statuses,
            )
        )


def activation_success_event(*, sequence: int, manifest: PluginManifest) -> Event:
    return Event(
        sequence=sequence,
        id=f"event-{sequence}",
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id="user",
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "version": manifest.version,
            "manifest_path": "/plugins/fixture.run/plugin.json",
            "manifest_digest": manifest_contract_digest(manifest),
        },
        created_at="2026-07-11T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
