from __future__ import annotations

import unittest
from inspect import signature

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_MIGRATION_PHASE_FAILED,
    ACTIVATION_MIGRATION_PHASE_REQUIRED,
    PluginActivationService,
    PluginMigrationPhaseResult,
    activation_statuses_from_events,
    manifest_contract_digest,
    manifest_contract_payload,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from tests.support.extensions.plugin_activation import (
    NullTransactionManager,
    RecordingEventAppender,
    RecordingTransactionManager,
    TransactionObservingEventAppender,
    event,
    lifecycle_record,
    plugin_manifest,
    valid_connection_type,
    valid_metadata_facet_schema,
    valid_settings_action,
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


if __name__ == "__main__":
    unittest.main()
