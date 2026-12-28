from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationResult,
    PluginActivationService,
    activation_statuses_from_events,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED,
    ActivationManifestCandidate,
)
from tests.support.extensions.plugin_activation import (
    NullTransactionManager,
    RecordingEventAppender,
    lifecycle_record,
    plugin_manifest,
    valid_settings_action,
)

_PLUGIN_ID = "ai.branespace.fixture"
_MANIFEST_PATH = "/fixture/plugins/fixture/plugin.json"


def _activation_inputs(
    manifest: PluginManifest, *, state: PluginLifecycleState = PluginLifecycleState.ENABLED
) -> tuple[PluginLifecycleRecord, ActivationManifestCandidate]:
    lifecycle = lifecycle_record(_PLUGIN_ID, state=state)
    candidate = ActivationManifestCandidate(
        plugin_id=_PLUGIN_ID, manifest_path=_MANIFEST_PATH, manifest=manifest
    )
    return lifecycle, candidate


def _activate(
    lifecycle: PluginLifecycleRecord,
    candidate: ActivationManifestCandidate,
    *,
    existing: Event | None = None,
) -> tuple[PluginActivationResult, RecordingEventAppender]:
    events = RecordingEventAppender()
    service = PluginActivationService(events=events, transactions=NullTransactionManager())
    result = service.activate(
        plugin_id=_PLUGIN_ID,
        read_lifecycle_records=lambda: (lifecycle,),
        activation_candidates=(candidate,),
        source_conflicts=(),
        read_existing_activation_events=lambda: () if existing is None else (existing,),
        actor_id="user",
    )
    return result, events


class PluginActivationTests(unittest.TestCase):
    def test_settings_action_is_inert_and_descriptor_tampering_stales_activation(self) -> None:
        manifest = plugin_manifest(_PLUGIN_ID, settings_actions=(valid_settings_action(),))
        lifecycle, candidate = _activation_inputs(manifest)

        result, events = _activate(lifecycle, candidate)

        self.assertTrue(result.activated)
        self.assertEqual(len(events.events), 1)
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE)
        self.assertEqual(
            set(events.events[0].payload),
            {
                "plugin_id",
                "name",
                "version",
                "manifest_path",
                "manifest_digest",
                "provider_runtime_artifacts",
            },
        )
        statuses = activation_statuses_from_events(events.events)
        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path=candidate.manifest_path,
                manifest=manifest,
                statuses=statuses,
            )
        )

        changed_action = {
            **valid_settings_action(),
            "description": "Changed after activation.",
        }
        changed_manifest = plugin_manifest(_PLUGIN_ID, settings_actions=(changed_action,))
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path=candidate.manifest_path,
                manifest=changed_manifest,
                statuses=statuses,
            )
        )

    def test_private_sql_plugin_is_rejected_without_a_migration_escape_hatch(
        self,
    ) -> None:
        manifest = plugin_manifest(_PLUGIN_ID, migrations=("migrations/001_init.sql",))
        lifecycle, candidate = _activation_inputs(manifest)

        result, events = _activate(lifecycle, candidate)

        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED)
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)


if __name__ == "__main__":
    unittest.main()
