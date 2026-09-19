from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.extensions.domain_records import (
    MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES,
    domain_record_declaration_digest,
)
from branespace.kernel.domain.extensions.plugin_views import (
    MAX_ACTIVATED_PLUGIN_VIEW_TYPES,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleState,
)
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_DECLARATION_CATALOG_CAPACITY_EXCEEDED,
    ACTIVATION_DECLARATION_IDENTITY_DRIFT,
    PluginActivationService,
    activation_statuses_from_events,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD,
)
from tests.support.extensions.plugin_activation import (
    NullTransactionManager,
    RecordingEventAppender,
    activate_domain_record_manifest,
    declaration_catalog_capacity_exceeded_for_candidate,
    event,
    lifecycle_record,
    plugin_domain_record_catalog_manifest,
    plugin_domain_record_manifest,
    plugin_view_manifest,
    runtime_artifact_phase,
)


class PluginActivationTests(unittest.TestCase):
    def test_activation_persists_and_fences_versioned_declaration_identity(self) -> None:
        original = plugin_view_manifest(version="0.1.0", operations=("query",))
        original_lifecycle = lifecycle_record(
            original.id,
            state=PluginLifecycleState.ENABLED,
            version=original.version,
        )
        original_candidate = ActivationManifestCandidate(
            plugin_id=original.id,
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=original,
        )
        original_events = RecordingEventAppender()
        original_result = PluginActivationService(
            events=original_events,
            transactions=NullTransactionManager(),
        ).activate(
            plugin_id=original.id,
            read_lifecycle_records=lambda: (original_lifecycle,),
            activation_candidates=(original_candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (),
            actor_id="user",
            runtime_artifact_phase_result=runtime_artifact_phase(original),
            runtime_artifact_phase_validator=lambda _phase: True,
        )

        self.assertTrue(original_result.activated)
        self.assertEqual(
            original_events.events[0].payload["view_type_declaration_digests"][0]["view_type_id"],
            "example.manager.v1",
        )

        changed = plugin_view_manifest(
            version="0.2.0",
            operations=("query", "read"),
        )
        changed_lifecycle = lifecycle_record(
            changed.id,
            state=PluginLifecycleState.ENABLED,
            version=changed.version,
        )
        changed_events = RecordingEventAppender()
        changed_result = PluginActivationService(
            events=changed_events,
            transactions=NullTransactionManager(),
        ).activate(
            plugin_id=changed.id,
            read_lifecycle_records=lambda: (changed_lifecycle,),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id=changed.id,
                    manifest_path="/fixture/plugins/fixture/plugin.json",
                    manifest=changed,
                ),
            ),
            source_conflicts=(),
            read_existing_activation_events=lambda: tuple(original_events.events),
            actor_id="user",
            runtime_artifact_phase_result=runtime_artifact_phase(changed),
            runtime_artifact_phase_validator=lambda _phase: True,
        )

        self.assertFalse(changed_result.activated)
        self.assertEqual(
            changed_result.failure_code,
            ACTIVATION_DECLARATION_IDENTITY_DRIFT,
        )
        self.assertEqual(changed_events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

    def test_activation_rejects_same_plugin_record_type_schema_reinterpretation(self) -> None:
        original = plugin_domain_record_manifest(
            "ai.branespace.fixture.records",
            version="0.1.0",
            schema_max_length=100,
        )
        original_result, original_events = activate_domain_record_manifest(original)

        self.assertTrue(original_result.activated)
        original_success = original_events.events[0]
        original_digest = original_success.payload[DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD][0][
            "declaration_digest"
        ]

        changed = plugin_domain_record_manifest(
            original.id,
            version="0.2.0",
            schema_max_length=101,
        )
        self.assertNotEqual(
            original_digest,
            domain_record_declaration_digest(changed.id, changed.domain_record_types[0]),
        )

        changed_result, changed_events = activate_domain_record_manifest(
            changed,
            existing_events=(original_success,),
        )

        self.assertFalse(changed_result.activated)
        self.assertEqual(
            changed_result.failure_code,
            ACTIVATION_DECLARATION_IDENTITY_DRIFT,
        )
        self.assertEqual(changed_events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

    def test_activation_rejects_global_record_type_claim_by_different_plugin(self) -> None:
        original = plugin_domain_record_manifest(
            "ai.branespace.fixture.records_first",
            version="0.1.0",
            schema_max_length=100,
        )
        original_result, original_events = activate_domain_record_manifest(original)
        self.assertTrue(original_result.activated)

        claimant = plugin_domain_record_manifest(
            "ai.branespace.fixture.records_second",
            version="0.1.0",
            schema_max_length=100,
        )
        claimant_result, claimant_events = activate_domain_record_manifest(
            claimant,
            existing_events=tuple(original_events.events),
        )

        self.assertFalse(claimant_result.activated)
        self.assertEqual(
            claimant_result.failure_code,
            ACTIVATION_DECLARATION_IDENTITY_DRIFT,
        )
        self.assertEqual(claimant_events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

    def test_failed_declaration_drift_does_not_poison_successful_history(self) -> None:
        original = plugin_domain_record_manifest(
            "ai.branespace.fixture.records",
            version="0.1.0",
            schema_max_length=100,
        )
        original_result, original_events = activate_domain_record_manifest(original)
        self.assertTrue(original_result.activated)
        original_success = original_events.events[0]

        drifted = plugin_domain_record_manifest(
            original.id,
            version="0.2.0",
            schema_max_length=101,
        )
        drifted_result, drifted_events = activate_domain_record_manifest(
            drifted,
            existing_events=(original_success,),
        )
        self.assertFalse(drifted_result.activated)
        self.assertEqual(
            drifted_result.failure_code,
            ACTIVATION_DECLARATION_IDENTITY_DRIFT,
        )
        failed_drift = event(
            sequence=2,
            event_type=drifted_events.events[0].event_type,
            payload=dict(drifted_events.events[0].payload),
            actor_id=drifted_events.events[0].actor_id,
            source=drifted_events.events[0].source,
        )

        recovered = plugin_domain_record_manifest(
            original.id,
            version="0.3.0",
            schema_max_length=100,
        )
        recovered_result, recovered_events = activate_domain_record_manifest(
            recovered,
            existing_events=(original_success, failed_drift),
        )

        self.assertTrue(recovered_result.activated)
        self.assertIsNone(recovered_result.failure_code)
        self.assertEqual(
            recovered_events.events[0].payload[DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD],
            original_success.payload[DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD],
        )

    def test_malformed_or_ambiguous_successful_declaration_history_fails_closed(self) -> None:
        manifest = plugin_domain_record_manifest(
            "ai.branespace.fixture.records",
            version="0.1.0",
            schema_max_length=100,
        )
        original_result, original_events = activate_domain_record_manifest(manifest)
        self.assertTrue(original_result.activated)
        original_success = original_events.events[0]
        original_entry = original_success.payload[DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD][0]

        malformed_success = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                **dict(original_success.payload),
                DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD: {
                    "record_type_id": original_entry["record_type_id"],
                    "declaration_digest": original_entry["declaration_digest"],
                },
            },
        )
        ambiguous_success = event(
            sequence=2,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                **dict(original_success.payload),
                DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD: [
                    {
                        "record_type_id": original_entry["record_type_id"],
                        "declaration_digest": "sha256:" + ("f" * 64),
                    }
                ],
            },
        )

        for name, history in (
            ("malformed", (malformed_success,)),
            ("ambiguous", (original_success, ambiguous_success)),
        ):
            with self.subTest(history=name):
                result, appended = activate_domain_record_manifest(
                    manifest,
                    existing_events=history,
                )

                self.assertFalse(result.activated)
                self.assertEqual(
                    result.failure_code,
                    ACTIVATION_DECLARATION_IDENTITY_DRIFT,
                )
                self.assertEqual(
                    appended.events[0].event_type,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )

    def test_activation_rejects_record_catalog_capacity_without_staling_prior_success(
        self,
    ) -> None:
        incumbent = plugin_domain_record_catalog_manifest(
            "ai.branespace.fixture.catalog_incumbent",
            version="0.1.0",
            identity_stem="example.incumbent",
            record_type_count=32,
        )
        claimant = plugin_domain_record_catalog_manifest(
            "ai.branespace.fixture.catalog_claimant",
            version="0.1.0",
            identity_stem="example.claimant",
            record_type_count=1,
        )
        incumbent_result, incumbent_events = activate_domain_record_manifest(incumbent)
        self.assertTrue(incumbent_result.activated)
        incumbent_success = incumbent_events.events[0]
        self.assertEqual(
            len(incumbent_success.payload[DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD]),
            32,
        )

        incumbent_lifecycle = lifecycle_record(
            incumbent.id,
            state=PluginLifecycleState.ENABLED,
            version=incumbent.version,
        )
        claimant_lifecycle = lifecycle_record(
            claimant.id,
            state=PluginLifecycleState.ENABLED,
            version=claimant.version,
        )
        incumbent_candidate = ActivationManifestCandidate(
            plugin_id=incumbent.id,
            manifest_path=incumbent_lifecycle.manifest_path,
            manifest=incumbent,
        )
        claimant_candidate = ActivationManifestCandidate(
            plugin_id=claimant.id,
            manifest_path=claimant_lifecycle.manifest_path,
            manifest=claimant,
        )
        lifecycle_records = (incumbent_lifecycle, claimant_lifecycle)
        candidates = (incumbent_candidate, claimant_candidate)
        rejected_events = RecordingEventAppender()
        rejected_result = PluginActivationService(
            events=rejected_events,
            transactions=NullTransactionManager(),
        ).activate(
            plugin_id=claimant.id,
            read_lifecycle_records=lambda: lifecycle_records,
            activation_candidates=candidates,
            source_conflicts=(),
            read_existing_activation_events=lambda: (incumbent_success,),
            actor_id="user",
        )

        self.assertFalse(rejected_result.activated)
        self.assertEqual(
            rejected_result.failure_code,
            ACTIVATION_DECLARATION_CATALOG_CAPACITY_EXCEEDED,
        )
        self.assertEqual(
            rejected_events.events[0].event_type,
            PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        )

        capacity_failure = event(
            sequence=2,
            event_type=rejected_events.events[0].event_type,
            payload=dict(rejected_events.events[0].payload),
            actor_id=rejected_events.events[0].actor_id,
            source=rejected_events.events[0].source,
        )
        history = (incumbent_success, capacity_failure)
        statuses = activation_statuses_from_events(history)
        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=incumbent_lifecycle,
                manifest_path=incumbent_candidate.manifest_path,
                manifest=incumbent,
                statuses=statuses,
            )
        )

        current_events = RecordingEventAppender()
        current_result = PluginActivationService(
            events=current_events,
            transactions=NullTransactionManager(),
        ).activate(
            plugin_id=incumbent.id,
            read_lifecycle_records=lambda: lifecycle_records,
            activation_candidates=candidates,
            source_conflicts=(),
            read_existing_activation_events=lambda: history,
            actor_id="user",
        )

        self.assertTrue(current_result.activated)
        self.assertTrue(current_result.already_activated)
        self.assertFalse(current_result.event_appended)
        self.assertEqual(current_events.events, [])

    def test_declaration_catalog_capacity_helper_enforces_record_catalog_byte_bound(
        self,
    ) -> None:
        within_bound = plugin_domain_record_catalog_manifest(
            "ai.branespace.fixture.catalog_bytes",
            version="0.1.0",
            identity_stem="example.bytebound",
            record_type_count=32,
        )
        over_bound = plugin_domain_record_catalog_manifest(
            within_bound.id,
            version=within_bound.version,
            identity_stem="example.bytebound",
            record_type_count=32,
            schema_padding="x" * (MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES // 32 + 1_024),
        )

        self.assertFalse(declaration_catalog_capacity_exceeded_for_candidate(within_bound))
        self.assertTrue(declaration_catalog_capacity_exceeded_for_candidate(over_bound))

    def test_declaration_catalog_capacity_helper_enforces_aggregate_view_count(self) -> None:
        base = plugin_view_manifest(version="0.1.0", operations=("query",))
        base_view = base.view_types[0]
        views_at_limit = tuple(
            replace(base_view, view_type_id=f"example.manager{index}.v1")
            for index in range(MAX_ACTIVATED_PLUGIN_VIEW_TYPES)
        )
        at_limit = replace(base, view_types=views_at_limit)
        over_limit = replace(
            base,
            view_types=views_at_limit
            + (
                replace(
                    base_view,
                    view_type_id=f"example.manager{MAX_ACTIVATED_PLUGIN_VIEW_TYPES}.v1",
                ),
            ),
        )

        self.assertFalse(declaration_catalog_capacity_exceeded_for_candidate(at_limit))
        self.assertTrue(declaration_catalog_capacity_exceeded_for_candidate(over_limit))


if __name__ == "__main__":
    unittest.main()
