from __future__ import annotations

import unittest
from inspect import signature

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
    manifest_contract_digest,
    manifest_contract_payload,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED,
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

_PLUGIN_ID = "ai.branespace.fixture"
_MANIFEST_PATH = "/fixture/plugins/fixture/plugin.json"


def _success_event(manifest_digest: str) -> Event:
    return event(
        sequence=1,
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        payload={
            "plugin_id": _PLUGIN_ID,
            "version": "0.1.0",
            "manifest_path": _MANIFEST_PATH,
            "manifest_digest": manifest_digest,
        },
    )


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
    def test_manifest_contract_digest_is_stable_for_equivalent_manifest_data(self) -> None:
        first = plugin_manifest(_PLUGIN_ID, provides=("fixture.echo",))
        second = plugin_manifest(_PLUGIN_ID, provides=("fixture.echo",))

        digest = manifest_contract_digest(first)

        self.assertEqual(digest, manifest_contract_digest(second))
        self.assertTrue(digest.startswith("sha256:"))

    def test_manifest_contract_digest_includes_non_empty_metadata_facet_schemas(
        self,
    ) -> None:
        without_schema = plugin_manifest(_PLUGIN_ID)
        with_schema = plugin_manifest(
            _PLUGIN_ID, metadata_facet_schemas=(valid_metadata_facet_schema(),)
        )
        equivalent_with_schema = plugin_manifest(
            _PLUGIN_ID, metadata_facet_schemas=(valid_metadata_facet_schema(),)
        )
        changed_with_schema = plugin_manifest(
            _PLUGIN_ID,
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
        without_connection_type = plugin_manifest(_PLUGIN_ID)
        with_connection_type = plugin_manifest(
            _PLUGIN_ID, connection_types=(valid_connection_type(),)
        )
        equivalent_with_connection_type = plugin_manifest(
            _PLUGIN_ID, connection_types=(valid_connection_type(),)
        )
        changed_with_connection_type = plugin_manifest(
            _PLUGIN_ID,
            connection_types=({**valid_connection_type(), "display_name": "OpenAI Account"},),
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
        success = _success_event("sha256:old")
        failure = event(
            sequence=2,
            event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            payload={
                "plugin_id": _PLUGIN_ID,
                "version": "0.1.0",
                "manifest_path": _MANIFEST_PATH,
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
        manifest = plugin_manifest(_PLUGIN_ID)
        lifecycle = lifecycle_record(_PLUGIN_ID, state=PluginLifecycleState.ENABLED)
        success = _success_event(manifest_contract_digest(manifest))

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
        manifest = plugin_manifest(_PLUGIN_ID)
        lifecycle, candidate = _activation_inputs(manifest)

        result, events = _activate(lifecycle, candidate)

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

    def test_activate_same_manifest_is_idempotent_without_duplicate_event(self) -> None:
        manifest = plugin_manifest(_PLUGIN_ID)
        lifecycle, candidate = _activation_inputs(manifest)
        existing = _success_event(manifest_contract_digest(manifest))

        result, events = _activate(lifecycle, candidate, existing=existing)

        self.assertTrue(result.activated)
        self.assertTrue(result.already_activated)
        self.assertFalse(result.event_appended)
        self.assertEqual(events.events, [])

    def test_private_sql_plugin_cannot_reuse_an_existing_activation(
        self,
    ) -> None:
        manifest = plugin_manifest(_PLUGIN_ID, migrations=("migrations/001_init.sql",))
        lifecycle, candidate = _activation_inputs(manifest)
        existing = _success_event(manifest_contract_digest(manifest))
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path=candidate.manifest_path,
                manifest=manifest,
                statuses=activation_statuses_from_events((existing,)),
            )
        )

        result, events = _activate(lifecycle, candidate, existing=existing)

        self.assertFalse(result.activated)
        self.assertFalse(result.already_activated)
        self.assertTrue(result.event_appended)
        self.assertEqual(result.failure_code, ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED)
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)

    def test_activate_reads_existing_success_events_inside_transaction_before_append(
        self,
    ) -> None:
        manifest = plugin_manifest(_PLUGIN_ID)
        lifecycle, candidate = _activation_inputs(manifest)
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
            plugin_id=_PLUGIN_ID,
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
        manifest = plugin_manifest(_PLUGIN_ID)
        lifecycle, candidate = _activation_inputs(manifest, state=PluginLifecycleState.DISABLED)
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
                plugin_id=_PLUGIN_ID,
                read_lifecycle_records=read_lifecycle_records,
                activation_candidates=(candidate,),
                source_conflicts=(),
                read_existing_activation_events=lambda: (),
                actor_id="user",
            )

        self.assertEqual(events.events, [])
        self.assertEqual(operations, ["begin", "read_lifecycle", "rollback"])

    def test_activate_blocked_enabled_plugin_appends_failed_event(self) -> None:
        lifecycle = lifecycle_record(_PLUGIN_ID, state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id=_PLUGIN_ID,
            manifest_path=_MANIFEST_PATH,
            validation_error="entrypoints must not be empty.",
        )

        result, events = _activate(lifecycle, candidate)

        self.assertFalse(result.activated)
        self.assertTrue(result.event_appended)
        self.assertEqual(result.failure_code, "activation_manifest_invalid")
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
        self.assertEqual(
            events.events[0].payload["failure_detail"],
            "entrypoints must not be empty.",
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
