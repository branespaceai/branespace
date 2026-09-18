from __future__ import annotations

import unittest
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from inspect import signature
from typing import Any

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
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_DECLARATION_CATALOG_CAPACITY_EXCEEDED,
    ACTIVATION_DECLARATION_IDENTITY_DRIFT,
    ACTIVATION_MIGRATION_PHASE_FAILED,
    ACTIVATION_MIGRATION_PHASE_REQUIRED,
    PluginActivationResult,
    PluginActivationService,
    PluginMigrationPhaseResult,
    PluginRuntimeArtifactPhaseResult,
    activation_declaration_catalog_capacity_exceeded,
    activation_statuses_from_events,
    manifest_contract_digest,
    manifest_contract_payload,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD,
)


class PluginActivationTests(unittest.TestCase):
    def test_manifest_contract_digest_is_stable_for_equivalent_manifest_data(self) -> None:
        first = plugin_manifest("ai.branespace.fixture", provides=("fixture.echo",))
        second = plugin_manifest("ai.branespace.fixture", provides=("fixture.echo",))

        digest = manifest_contract_digest(first)

        self.assertEqual(digest, manifest_contract_digest(second))
        self.assertTrue(digest.startswith("sha256:"))

    def test_manifest_contract_digest_includes_non_empty_metadata_facet_schemas(
        self,
    ) -> None:
        without_schema = plugin_manifest("ai.branespace.fixture")
        with_schema = plugin_manifest(
            "ai.branespace.fixture",
            metadata_facet_schemas=(valid_metadata_facet_schema(),),
        )
        equivalent_with_schema = plugin_manifest(
            "ai.branespace.fixture",
            metadata_facet_schemas=(valid_metadata_facet_schema(),),
        )
        changed_with_schema = plugin_manifest(
            "ai.branespace.fixture",
            metadata_facet_schemas=(
                {
                    **valid_metadata_facet_schema(),
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "description": "Changed schema content.",
                    },
                },
            ),
        )

        self.assertNotIn("metadata_facet_schemas", manifest_contract_payload(without_schema))
        self.assertEqual(
            manifest_contract_payload(with_schema)["metadata_facet_schemas"],
            [
                {
                    "name": "model.infer.provider_metadata",
                    "schema_id": "model.infer.provider_metadata.v1",
                    "subject_type": "provider",
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                    },
                },
            ],
        )
        self.assertNotEqual(
            manifest_contract_digest(without_schema),
            manifest_contract_digest(with_schema),
        )
        self.assertEqual(
            manifest_contract_digest(with_schema),
            manifest_contract_digest(equivalent_with_schema),
        )
        self.assertNotEqual(
            manifest_contract_digest(with_schema),
            manifest_contract_digest(changed_with_schema),
        )

    def test_manifest_contract_digest_includes_non_empty_connection_types(self) -> None:
        without_connection_type = plugin_manifest("ai.branespace.fixture")
        with_connection_type = plugin_manifest(
            "ai.branespace.fixture",
            connection_types=(valid_connection_type(),),
        )
        equivalent_with_connection_type = plugin_manifest(
            "ai.branespace.fixture",
            connection_types=(valid_connection_type(),),
        )
        changed_with_connection_type = plugin_manifest(
            "ai.branespace.fixture",
            connection_types=(
                {
                    **valid_connection_type(),
                    "display_name": "OpenAI Account",
                },
            ),
        )

        self.assertNotIn("connection_types", manifest_contract_payload(without_connection_type))
        self.assertEqual(
            manifest_contract_payload(with_connection_type)["connection_types"],
            [
                {
                    "id": "ai.branespace.provider.openai.connection.account",
                    "display_name": "OpenAI",
                    "aliases": ["openai"],
                    "settings_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"organization_id": {"type": "string"}},
                        "required": [],
                    },
                    "secret_requirements": {
                        "api_key": {
                            "kind": "api_key",
                            "required": True,
                            "display_name": "API key",
                        }
                    },
                    "advertised_roles": ["model.infer"],
                    "default_recommended": True,
                },
            ],
        )
        self.assertNotEqual(
            manifest_contract_digest(without_connection_type),
            manifest_contract_digest(with_connection_type),
        )
        self.assertEqual(
            manifest_contract_digest(with_connection_type),
            manifest_contract_digest(equivalent_with_connection_type),
        )
        self.assertNotEqual(
            manifest_contract_digest(with_connection_type),
            manifest_contract_digest(changed_with_connection_type),
        )

    def test_activation_status_fold_uses_latest_phase_event_per_plugin(self) -> None:
        success = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": "sha256:old",
            },
        )
        failure = event(
            sequence=2,
            event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": "sha256:old",
                "failure_code": "activation_manifest_invalid",
                "failure_detail": "entrypoints must not be empty.",
            },
        )

        statuses = activation_statuses_from_events((success, failure))

        status = statuses["ai.branespace.fixture"]
        self.assertFalse(status.activated)
        self.assertEqual(status.failure_code, "activation_manifest_invalid")
        self.assertEqual(status.event_id, failure.id)

    def test_current_activation_requires_matching_lifecycle_version_and_manifest_digest(
        self,
    ) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        success = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": manifest_contract_digest(manifest),
            },
        )

        statuses = activation_statuses_from_events((success,))

        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/fixture/plugins/fixture/plugin.json",
                manifest=manifest,
                statuses=statuses,
            )
        )
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/fixture/plugins/changed/plugin.json",
                manifest=manifest,
                statuses=statuses,
            )
        )

    def test_activate_enabled_eligible_plugin_appends_success_event(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (),
            actor_id="user",
        )

        self.assertTrue(result.activated)
        self.assertFalse(result.already_activated)
        self.assertTrue(result.event_appended)
        self.assertEqual(result.failure_code, None)
        self.assertEqual(len(events.events), 1)
        event_record = events.events[0]
        self.assertEqual(event_record.event_type, PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE)
        self.assertEqual(event_record.payload["plugin_id"], "ai.branespace.fixture")
        self.assertEqual(
            event_record.payload["manifest_digest"], manifest_contract_digest(manifest)
        )

    def test_settings_action_is_inert_and_descriptor_tampering_stales_activation(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture",
            settings_actions=(valid_settings_action(),),
        )
        lifecycle = lifecycle_record(
            "ai.branespace.fixture",
            state=PluginLifecycleState.ENABLED,
        )
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (),
            actor_id="user",
        )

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
        changed_manifest = plugin_manifest(
            "ai.branespace.fixture",
            settings_actions=(changed_action,),
        )
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path=candidate.manifest_path,
                manifest=changed_manifest,
                statuses=statuses,
            )
        )

    def test_activate_same_manifest_is_idempotent_without_duplicate_event(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        existing = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": manifest_contract_digest(manifest),
            },
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (existing,),
            actor_id="user",
        )

        self.assertTrue(result.activated)
        self.assertTrue(result.already_activated)
        self.assertFalse(result.event_appended)
        self.assertEqual(events.events, [])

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

    def test_current_migration_plugin_requires_revalidated_phase_before_idempotent_return(
        self,
    ) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture",
            migrations=("migrations/001_init.sql",),
        )
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        existing = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": manifest_contract_digest(manifest),
            },
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (existing,),
            actor_id="user",
        )

        self.assertFalse(result.activated)
        self.assertFalse(result.already_activated)
        self.assertTrue(result.event_appended)
        self.assertEqual(result.failure_code, ACTIVATION_MIGRATION_PHASE_REQUIRED)
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

    def test_current_migration_plugin_returns_idempotent_only_after_successful_revalidation(
        self,
    ) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture",
            migrations=("migrations/001_init.sql",),
        )
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        existing = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": manifest_contract_digest(manifest),
            },
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (existing,),
            migration_phase_result=PluginMigrationPhaseResult.succeeded(
                plugin_id="ai.branespace.fixture",
                manifest_digest=manifest_contract_digest(manifest),
            ),
            actor_id="user",
        )

        self.assertTrue(result.activated)
        self.assertTrue(result.already_activated)
        self.assertFalse(result.event_appended)
        self.assertEqual(events.events, [])

    def test_activate_reads_existing_success_events_inside_transaction_before_append(
        self,
    ) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        operations: list[str] = []
        transactions = RecordingTransactionManager(operations)
        events = TransactionObservingEventAppender(transactions, operations)
        service = PluginActivationService(events=events, transactions=transactions)

        def read_lifecycle_records() -> tuple[PluginLifecycleRecord, ...]:
            self.assertTrue(transactions.active)
            operations.append("read_lifecycle")
            return (lifecycle,)

        def read_existing_activation_events() -> tuple[Event, ...]:
            self.assertTrue(transactions.active)
            operations.append("read_activation_events")
            return ()

        self.assertIn("read_lifecycle_records", signature(service.activate).parameters)
        self.assertIn("source_conflicts", signature(service.activate).parameters)
        self.assertIn("read_existing_activation_events", signature(service.activate).parameters)
        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=read_lifecycle_records,
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=read_existing_activation_events,
            actor_id="user",
        )

        self.assertTrue(result.activated)
        self.assertEqual(
            operations,
            ["begin", "read_lifecycle", "read_activation_events", "append", "commit"],
        )

    def test_activate_rejects_disabled_lifecycle_record_read_inside_transaction(
        self,
    ) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.DISABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        operations: list[str] = []
        transactions = RecordingTransactionManager(operations)
        events = TransactionObservingEventAppender(transactions, operations)
        service = PluginActivationService(events=events, transactions=transactions)

        def read_lifecycle_records() -> tuple[PluginLifecycleRecord, ...]:
            self.assertTrue(transactions.active)
            operations.append("read_lifecycle")
            return (lifecycle,)

        self.assertIn("read_lifecycle_records", signature(service.activate).parameters)
        with self.assertRaisesRegex(ValueError, "plugin must be enabled before activation"):
            service.activate(
                plugin_id="ai.branespace.fixture",
                read_lifecycle_records=read_lifecycle_records,
                activation_candidates=(candidate,),
                source_conflicts=(),
                read_existing_activation_events=lambda: (),
                actor_id="user",
            )

        self.assertEqual(events.events, [])
        self.assertEqual(operations, ["begin", "read_lifecycle", "rollback"])

    def test_activate_blocked_enabled_plugin_appends_failed_event(self) -> None:
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            validation_error="entrypoints must not be empty.",
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (),
            actor_id="user",
        )

        self.assertFalse(result.activated)
        self.assertTrue(result.event_appended)
        self.assertEqual(result.failure_code, "activation_manifest_invalid")
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
        self.assertEqual(
            events.events[0].payload["failure_detail"],
            "entrypoints must not be empty.",
        )

    def test_activate_plugin_with_declared_migrations_fails_until_migration_phase_exists(
        self,
    ) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture",
            migrations=("migrations/001_init.sql",),
        )
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (),
            actor_id="user",
        )

        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, ACTIVATION_MIGRATION_PHASE_REQUIRED)
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

    def test_activate_plugin_with_current_migration_phase_appends_success_event(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture",
            migrations=("migrations/001_init.sql",),
        )
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (),
            migration_phase_result=PluginMigrationPhaseResult.succeeded(
                plugin_id="ai.branespace.fixture",
                manifest_digest=manifest_contract_digest(manifest),
            ),
            actor_id="user",
        )

        self.assertTrue(result.activated)
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE)

    def test_activate_plugin_with_failed_migration_phase_appends_failed_event(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture",
            migrations=("migrations/001_init.sql",),
        )
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            read_lifecycle_records=lambda: (lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
            read_existing_activation_events=lambda: (),
            migration_phase_result=PluginMigrationPhaseResult.failed(
                plugin_id="ai.branespace.fixture",
                manifest_digest=manifest_contract_digest(manifest),
                failure_detail="Plugin migration failed: no such table.",
            ),
            actor_id="user",
        )

        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, ACTIVATION_MIGRATION_PHASE_FAILED)
        self.assertEqual(result.failure_detail, "Plugin migration failed: no such table.")
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)


class RecordingEventAppender:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: dict[str, Any],
    ) -> Event:
        event_record = event(
            sequence=len(self.events) + 1,
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
        )
        self.events.append(event_record)
        return event_record


class NullTransactionManager:
    def transaction(self):
        return nullcontext()


class RecordingTransactionManager:
    def __init__(self, operations: list[str]) -> None:
        self.active = False
        self._operations = operations

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._operations.append("begin")
        self.active = True
        try:
            yield
        except Exception:
            self.active = False
            self._operations.append("rollback")
            raise
        else:
            self.active = False
            self._operations.append("commit")


class TransactionObservingEventAppender:
    def __init__(
        self,
        transactions: RecordingTransactionManager,
        operations: list[str],
    ) -> None:
        self._transactions = transactions
        self._operations = operations
        self.events: list[Event] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: dict[str, Any],
    ) -> Event:
        if not self._transactions.active:
            raise AssertionError("event append must happen inside transaction")
        self._operations.append("append")
        event_record = event(
            sequence=len(self.events) + 1,
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
        )
        self.events.append(event_record)
        return event_record


def lifecycle_record(
    plugin_id: str,
    *,
    state: PluginLifecycleState,
    version: str = "0.1.0",
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version=version,
        state=state,
        source_root="/fixture/plugins",
        manifest_path=f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/plugin.json",
        installed_at="2026-06-18T00:00:00.000Z",
        updated_at="2026-06-18T00:00:00.000Z",
    )


def plugin_manifest(
    plugin_id: str,
    *,
    version: str = "0.1.0",
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    migrations: tuple[str, ...] = (),
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
    connection_types: tuple[dict[str, object], ...] = (),
    settings_actions: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    data: dict[str, object] = {
        "id": plugin_id,
        "name": plugin_id,
        "version": version,
        "type": "feature",
        "entrypoints": {"python": "fixture_runtime:Plugin"},
        "capabilities": {
            "provides": [
                {"name": capability_name, "risk_class": "low"} for capability_name in provides
            ],
            "requires": list(requires),
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": list(migrations),
        "settings_schema": {},
    }
    if metadata_facet_schemas:
        data["metadata_facet_schemas"] = list(metadata_facet_schemas)
    if connection_types:
        data["connection_types"] = list(connection_types)
    if settings_actions:
        data["settings_actions"] = list(settings_actions)
    return PluginManifest.from_mapping(data)


def plugin_domain_record_manifest(
    plugin_id: str,
    *,
    version: str,
    schema_max_length: int,
) -> PluginManifest:
    return plugin_domain_record_catalog_manifest(
        plugin_id,
        version=version,
        identity_stem="example.item",
        record_type_count=1,
        schema_max_length=schema_max_length,
    )


def plugin_domain_record_catalog_manifest(
    plugin_id: str,
    *,
    version: str,
    identity_stem: str,
    record_type_count: int,
    schema_max_length: int = 100,
    schema_padding: str | None = None,
) -> PluginManifest:
    declarations: list[dict[str, object]] = []
    brane_types: list[str] = []
    relation_types: list[str] = []
    event_types: list[str] = []
    for index in range(record_type_count):
        record_stem = identity_stem if record_type_count == 1 else f"{identity_stem}{index}"
        stable_brane_type = record_stem
        version_brane_type = f"{record_stem}.version"
        has_version_relation_type = f"{record_stem}.has_version"
        version_content_relation_type = f"{record_stem}.content"
        created_event_type = f"{record_stem}.created"
        replaced_event_type = f"{record_stem}.replaced"
        tombstoned_event_type = f"{record_stem}.tombstoned"
        properties: dict[str, object] = {
            "title": {
                "type": "string",
                "minLength": 1,
                "maxLength": schema_max_length,
            }
        }
        if schema_padding is not None:
            properties["padding"] = {"type": "string", "const": schema_padding}
        record_schema: dict[str, object] = {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": ["title"],
        }
        declarations.append(
            {
                "record_type_id": f"{record_stem}.v1",
                "stable_brane_type": stable_brane_type,
                "version_brane_type": version_brane_type,
                "has_version_relation_type": has_version_relation_type,
                "version_content_relation_type": version_content_relation_type,
                "created_event_type": created_event_type,
                "replaced_event_type": replaced_event_type,
                "tombstoned_event_type": tombstoned_event_type,
                "record_schema_id": f"{record_stem}.schema.v1",
                "record_schema": record_schema,
                "display": {"label_field": "/title", "summary_fields": []},
                "semantic_fields": ["/title"],
            }
        )
        brane_types.extend((stable_brane_type, version_brane_type))
        relation_types.extend((has_version_relation_type, version_content_relation_type))
        event_types.extend((created_event_type, replaced_event_type, tombstoned_event_type))

    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": brane_types,
            "relation_types": relation_types,
            "event_types": event_types,
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "domain_record_types": declarations,
        }
    )


def activate_domain_record_manifest(
    manifest: PluginManifest,
    *,
    existing_events: tuple[Event, ...] = (),
) -> tuple[PluginActivationResult, RecordingEventAppender]:
    lifecycle = lifecycle_record(
        manifest.id,
        state=PluginLifecycleState.ENABLED,
        version=manifest.version,
    )
    candidate = ActivationManifestCandidate(
        plugin_id=manifest.id,
        manifest_path=lifecycle.manifest_path,
        manifest=manifest,
    )
    appended = RecordingEventAppender()
    result = PluginActivationService(
        events=appended,
        transactions=NullTransactionManager(),
    ).activate(
        plugin_id=manifest.id,
        read_lifecycle_records=lambda: (lifecycle,),
        activation_candidates=(candidate,),
        source_conflicts=(),
        read_existing_activation_events=lambda: existing_events,
        actor_id="user",
    )
    return result, appended


def declaration_catalog_capacity_exceeded_for_candidate(manifest: PluginManifest) -> bool:
    return activation_declaration_catalog_capacity_exceeded(
        lifecycle_records=(),
        activation_candidates=(),
        activation_statuses={},
        candidate_plugin_id=manifest.id,
        candidate_manifest=manifest,
    )


def plugin_view_manifest(*, version: str, operations: tuple[str, ...]) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": "ai.branespace.fixture",
            "name": "Fixture",
            "version": version,
            "type": "feature",
            "entrypoints": {},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": ["example.item", "example.item.version"],
            "relation_types": ["example.item.has_version", "example.item.content"],
            "event_types": [
                "example.item.created",
                "example.item.replaced",
                "example.item.tombstoned",
            ],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "runtime_artifacts": ["view.js"],
            "domain_record_types": [
                {
                    "record_type_id": "example.item.v1",
                    "stable_brane_type": "example.item",
                    "version_brane_type": "example.item.version",
                    "has_version_relation_type": "example.item.has_version",
                    "version_content_relation_type": "example.item.content",
                    "created_event_type": "example.item.created",
                    "replaced_event_type": "example.item.replaced",
                    "tombstoned_event_type": "example.item.tombstoned",
                    "record_schema_id": "example.item.schema.v1",
                    "record_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "title": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 100,
                            }
                        },
                        "required": ["title"],
                    },
                    "display": {"label_field": "/title", "summary_fields": []},
                    "semantic_fields": ["/title"],
                }
            ],
            "domain_record_presentations": [],
            "view_types": [
                {
                    "view_type_id": "example.manager.v1",
                    "title": "Manager",
                    "description": "Manage example items.",
                    "script_path": "view.js",
                    "record_access": [
                        {
                            "record_type_id": "example.item.v1",
                            "operations": list(operations),
                        }
                    ],
                }
            ],
        }
    )


def runtime_artifact_phase(manifest: PluginManifest) -> PluginRuntimeArtifactPhaseResult:
    return PluginRuntimeArtifactPhaseResult.completed(
        plugin_id=manifest.id,
        manifest_digest=manifest_contract_digest(manifest),
        artifact_paths=manifest.runtime_artifacts,
        runtime_artifact_revision="sha256:" + ("a" * 64),
    )


def valid_settings_action() -> dict[str, object]:
    return {
        "id": "revectorize",
        "label": "Revectorize memories",
        "description": "Rebuild memories using the configured embedding target.",
        "placement": "plugin.settings",
        "operation_contract_reference": {
            "steward_plugin_id": "ai.branespace.core.memory",
            "contract_id": "memory.revectorize.v1",
            "contract_digest": "sha256:" + ("a" * 64),
        },
    }


def valid_metadata_facet_schema() -> dict[str, object]:
    return {
        "name": "model.infer.provider_metadata",
        "schema_id": "model.infer.provider_metadata.v1",
        "subject_type": "provider",
        "schema": {
            "type": "object",
            "additionalProperties": False,
        },
    }


def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"organization_id": {"type": "string"}},
            "required": [],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }


def event(
    *,
    sequence: int,
    event_type: str,
    payload: dict[str, Any],
    actor_id: str | None = "system",
    source: str = "kernel.plugins",
) -> Event:
    return Event(
        sequence=sequence,
        id=f"event-{sequence}",
        event_type=event_type,
        actor_id=actor_id,
        source=source,
        payload=payload,
        created_at="2026-06-18T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
