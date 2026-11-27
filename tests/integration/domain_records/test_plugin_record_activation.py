from __future__ import annotations

import os
import unittest
from contextlib import closing
from dataclasses import replace

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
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
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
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
            record_schema_validator=lambda _request: True,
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
            record_schema_validator=lambda _request: True,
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
            record_schema_validator=lambda _request: True,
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
            record_schema_validator=lambda _request: True,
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


class SQLiteRecordSchemaPreparationTests(unittest.TestCase):
    """Real selected storage, exclusive host custody and activation receipt checks."""

    def setUp(self):
        import json
        import tempfile
        from pathlib import Path

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.extensions.management.lifecycle.commands import (
            enable_plugin,
            install_plugin,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.catalog import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.extensions.plugins import PluginManifest
        from branespace.kernel.services.extensions.plugins.activation import (
            manifest_contract_digest,
        )
        from tests.integration.domain_records import test_domain_record_commands as fixture
        from tests.support.plugins.lifecycle import initialized_home

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = initialized_home(root)
        self.sources = root / "catalog"
        fixture._write_plugin(self.sources)
        manifest = PluginManifest.from_mapping(
            json.loads((self.sources / "catalog_item" / "plugin.json").read_text())
        )
        self.plugin_id = manifest.id
        self.request = RecordSchemaRequest(
            manifest.id,
            manifest.version,
            manifest_contract_digest(manifest),
            None,
            manifest.domain_record_types,
        )
        self.plan = schema_plan(self.request)
        self.selected = self.enterContext(select_core_storage(self.home))
        self.storage = self.selected.conversation_storage()
        install_plugin(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin="local.cli",
        )
        enable_plugin(home=self.home, plugin_id=self.plugin_id, command_origin="local.cli")

    def prepare(self):
        from branespace.app.services.extensions.management.lifecycle.record_preparation import (
            prepare_record_schema_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        with personal_storage_maintenance(self.home) as custody:
            return prepare_record_schema_under_maintenance(
                home=self.home,
                plugin_id=self.plugin_id,
                plugin_source_roots=(self.sources,),
                custody=custody,
            )

    def activate(self):
        from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin

        return activate_plugin(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin="local.cli",
            storage_provider=self.storage,
        )

    def catalog_count(self):
        # Inspect the fixture even while incomplete schema work blocks runtime access.
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            names = tuple(obj.name for objects in self.plan.objects for obj in objects)
            return connection.execute(
                "SELECT COUNT(*) FROM sqlite_schema WHERE name IN ("
                + ",".join("?" for _ in names)
                + ")",
                names,
            ).fetchone()[0]

    def test_activation_requires_preparation_then_reuses_the_exact_receipt(self):
        from branespace.kernel.services.extensions.plugins.activation import (
            ACTIVATION_RECORD_SCHEMA_REQUIRED,
        )

        blocked = self.activate()
        self.assertFalse(blocked.activated)
        self.assertEqual(blocked.failure_code, ACTIVATION_RECORD_SCHEMA_REQUIRED)
        self.assertEqual(self.catalog_count(), 0)
        receipt = self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(self.request), receipt)
            before = len(session.events.list_events())
        self.assertEqual(self.prepare(), receipt)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events()), before)
        self.assertTrue(self.activate().activated)

    def test_runtime_and_expired_custody_cannot_prepare_schema(self):
        from branespace.app.services.extensions.management.lifecycle.record_preparation import (
            prepare_record_schema_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import (
            personal_storage_maintenance,
            personal_storage_runtime,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with personal_storage_runtime(self.home), self.assertRaises(CoreStorageUnavailable):
            self.prepare()
        self.assertEqual(self.catalog_count(), 0)
        with personal_storage_maintenance(self.home) as custody:
            pass
        with self.assertRaises(CoreStorageUnavailable):
            prepare_record_schema_under_maintenance(
                home=self.home,
                plugin_id=self.plugin_id,
                plugin_source_roots=(self.sources,),
                custody=custody,
            )
        self.assertEqual(self.catalog_count(), 0)

    def test_failure_after_ddl_rolls_back_objects_but_preserves_exact_intent(self):
        from unittest.mock import patch

        from branespace.app.services.backups.commands import create_node_snapshot
        from branespace.app.services.backups.queries import verify_node_snapshot
        from branespace.data_layer.sqlite.extensions.domain_records.preparation import SchemaJournal
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        with (
            patch.object(
                SchemaJournal, "settle", side_effect=RuntimeError("fixture-before-receipt")
            ),
            self.assertRaisesRegex(RuntimeError, "fixture-before-receipt"),
        ):
            self.prepare()
        self.assertEqual(self.catalog_count(), 0)
        with self.assertRaises(ConversationStorageError), self.storage.session(readonly=True):
            self.fail("Incomplete schema preparation admitted an ordinary session.")
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            pending = connection.execute(
                "SELECT completion_event_id FROM plugin_record_schema_preparations"
            ).fetchall()
            self.assertEqual(tuple(map(tuple, pending)), ((None,),))
        snapshot = self.home.parent / "interrupted-snapshot"
        create_node_snapshot(app_home=self.home, destination=snapshot, node_is_stopped=True)
        verify_node_snapshot(snapshot)
        self.assertEqual(self.catalog_count(), 0)
        self.prepare()
        self.assertTrue(self.activate().activated)

    def test_lost_acknowledgement_reconciles_without_replaying_ddl(self):
        from unittest.mock import patch

        from branespace.data_layer.sqlite.extensions.domain_records.preparation import (
            SQLiteRecordSchemaMaintenance,
        )

        original = SQLiteRecordSchemaMaintenance.prepare

        def lose_reply(port, request, *, expected_inputs):
            original(port, request, expected_inputs=expected_inputs)
            raise RuntimeError("fixture-lost-acknowledgement")

        with (
            patch.object(SQLiteRecordSchemaMaintenance, "prepare", lose_reply),
            self.assertRaisesRegex(RuntimeError, "fixture-lost-acknowledgement"),
        ):
            self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = len(session.events.list_events())
        self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events()), before)

    def test_missing_completed_object_is_never_silently_rebuilt(self):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            PluginActivationCommandError,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        self.prepare()
        trigger = next(obj for obj in self.plan.objects[0] if obj.kind == "trigger")
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute("DROP TRIGGER " + identifier(trigger.name))
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()
        with self.assertRaisesRegex(PluginActivationCommandError, "storage is unavailable"):
            self.activate()
        self.assertEqual(self.catalog_count(), sum(map(len, self.plan.objects)) - 1)

    def test_unowned_even_exact_object_is_not_adopted(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(self.plan.objects[0][0].sql)
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session._connection.execute(
                    "SELECT COUNT(*) FROM plugin_record_schema_preparations"
                ).fetchone()[0],
                0,
            )
        self.assertEqual(self.catalog_count(), 1)

    def test_altered_preparation_projection_cannot_authorize_activation(self):
        self.prepare()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE plugin_record_field_objects SET definition_digest=? WHERE ordinal=0",
                ("sha256:" + "f" * 64,),
            )
        self.assertFalse(self.activate().activated)

    def test_same_type_cannot_change_meaning_under_a_new_release(self):
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        self.prepare()
        declaration = self.request.declarations[0]
        schema = dict(declaration.record_schema)
        schema["properties"] = dict(schema["properties"])
        schema["properties"]["note"] = {"type": "string", "maxLength": 600}
        changed = replace(
            self.request,
            plugin_version="0.2.0",
            declarations=(replace(declaration, record_schema=schema),),
        )
        with personal_storage_maintenance(self.home), self.assertRaises(RecordSchemaUnavailable):
            self.selected.record_schema_maintenance().prepare(changed)

    def test_normal_cli_activation_prepares_fields_without_an_extra_command(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        from branespace.app.cli.main import main

        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            result = main(
                [
                    "plugins",
                    "activate",
                    self.plugin_id,
                    "--home",
                    str(self.home),
                    "--plugin-source-root",
                    str(self.sources),
                ]
            )
        self.assertEqual(result, 0, output.getvalue())
        self.assertNotIn("preparation is required", output.getvalue())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            session.record_fields.require_prepared(self.request)
        self.assertTrue(self.activate().activated)

    def test_restart_rejects_changed_native_schema_before_loading_plugin_code(self):
        from unittest.mock import patch

        from branespace.app.services.extensions.runtime.loading.runtime_loading import (
            load_plugin_runtime_providers,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError

        self.prepare()
        self.assertTrue(self.activate().activated)
        trigger = next(obj for obj in self.plan.objects[0] if obj.kind == "trigger")
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute("DROP TRIGGER " + identifier(trigger.name))
        with (
            patch(
                "branespace.app.services.extensions.runtime.loading.runtime_loading.load_runtime_contribution",
                side_effect=AssertionError("Plugin code must not load"),
            ),
            self.assertRaisesRegex(PluginConfigurationStorageError, "verified preparation"),
        ):
            load_plugin_runtime_providers(
                home=self.home, plugin_source_roots=(self.sources,), storage_provider=self.storage
            )


class PostgreSQLRecordPreparationTests(PostgreSQLRestoreFixture):
    def setUp(self):
        from branespace.data_layer.postgresql.extensions.record_schema import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        super().setUp()
        self.request = RecordSchemaRequest(
            PLUGIN,
            "1.0.0",
            "sha256:" + "a" * 64,
            None,
            (record_declaration(reference=True), record_declaration("target")),
        )
        self.plan = schema_plan(self.request)

    def prepare(self, *, repair=False):
        if not repair:
            self.namespace.drain()
        with self.namespace.maintenance(repair=repair) as custody:
            return custody.prepare_record_schema(self.request)

    def test_exact_receipt_is_reused_and_runtime_cannot_edit_schema_or_journal(self):
        from psycopg import errors

        from branespace.data_layer.postgresql.database.connection import open_connection

        first = self.prepare()
        self.assertEqual(self.prepare(), first)
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            custody.grant_runtime_access(self.runtime)
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(self.request), first)
        table = self.plan.layouts[0].root.name
        for statement in (
            "UPDATE plugin_record_field_layouts SET catalog_digest='changed'",
            "DELETE FROM plugin_record_schema_preparations",
            f'ALTER TABLE "{table}" ADD COLUMN forbidden TEXT',
            f'DELETE FROM "{table}"',
        ):
            with (
                self.subTest(statement=statement),
                open_connection(self.runtime) as connection,
                self.assertRaises(errors.InsufficientPrivilege),
            ):
                connection.execute(statement)

    def test_new_plugin_release_reuses_fields_but_cannot_reinterpret_the_record_type(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
        from tests.unit.extensions.test_native_record_fields import record_declaration

        first = self.prepare()
        self.request = replace(
            self.request, plugin_version="1.0.1", manifest_digest="sha256:" + "b" * 64
        )
        self.assertNotEqual(self.prepare(), first)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM plugin_record_field_layouts"
                ).fetchone()["n"],
                2,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM plugin_record_schema_preparations"
                ).fetchone()["n"],
                2,
            )
        self.request = replace(
            self.request, declarations=(record_declaration(), record_declaration("target"))
        )
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()

    def test_native_barrier_excludes_an_already_admitted_runtime_session(self):
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with (
            self.provider().session(readonly=True) as session,
            service.admission(session),
            session.read_snapshot(),
        ):
            self.namespace.drain()
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("record DDL overlapped an admitted runtime reader")

    def test_changed_native_trigger_cannot_pass_an_old_receipt(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.extensions.record_recovery import SchemaCatalog
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        self.prepare()
        table = self.plan.layouts[0].root.name
        with open_connection(self.operator) as connection, connection.transaction():
            connection.execute(f'ALTER TABLE "{table}" DISABLE TRIGGER "{table}_m"')
            with self.assertRaises(RecordSchemaUnavailable):
                SchemaCatalog(connection).require_prepared(self.request)

    def test_failed_transaction_leaves_only_intent_and_can_be_reconciled(self):
        from unittest.mock import patch

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.extensions import record_preparation as preparation

        original = preparation.read_catalog

        def fail_after_ddl(connection, **options):
            if options.get("verify_record_fields") is False:
                raise RuntimeError("synthetic lost preparation before commit")
            return original(connection, **options)

        with (
            patch.object(preparation, "read_catalog", side_effect=fail_after_ddl),
            self.assertRaisesRegex(RuntimeError, "synthetic lost preparation"),
        ):
            self.prepare()
        with open_connection(self.operator) as connection:
            rows = connection.execute(
                "SELECT completion_event_id FROM plugin_record_field_layouts"
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["completion_event_id"] is None for row in rows))
            for layout in self.plan.layouts:
                self.assertIsNone(
                    connection.execute(
                        "SELECT to_regclass(%s) AS name", (layout.root.name,)
                    ).fetchone()["name"]
                )
        receipt = self.prepare(repair=True)
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(self.request), receipt)

    def test_unowned_exact_table_is_never_adopted(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        with open_connection(self.operator) as connection:
            connection.execute(self.plan.objects[0][0].sql)
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM plugin_record_field_layouts"
                ).fetchone()["n"],
                0,
            )

    def test_deleted_receipt_projection_is_not_a_fresh_preparation(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.extensions.record_recovery import SchemaCatalog
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        self.prepare()
        with open_connection(self.operator) as connection, connection.transaction():
            connection.execute("DELETE FROM plugin_record_preparation_layouts")
            connection.execute("DELETE FROM plugin_record_schema_preparations")
            with self.assertRaises(RecordSchemaUnavailable):
                SchemaCatalog(connection).require_prepared(self.request)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL environment required."
)
class PostgreSQLPersonalRecordPreparationTests(NativePostgreSQLVectorFixture, unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
        from branespace.data_layer.postgresql.runtime.provider import compose_core_storage
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
        from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        super().setUp()
        runtime_ref, owner_ref = "env:TEST_RUNTIME", "env:TEST_OWNER"
        read = Mock(
            side_effect=lambda ref: SecretValue(
                self.runtime.password()
                if ref == SecretRef.parse(runtime_ref)
                else self.owner.password()
            )
        )
        destination = PostgreSQLCoreDestination(
            self.owner.host,
            self.owner.port,
            self.owner.database,
            self.owner.namespace,
            self.runtime.user,
            self.owner.user,
            runtime_ref,
            owner_ref,
            transport="local-tcp",
        )
        self.services = compose_core_storage(
            CoreStorageContext(
                self.revision, destination.to_bytes(), SimpleNamespace(read_secret=read)
            )
        )
        read.assert_not_called()
        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )

    def test_selected_factory_prepares_native_fields_and_reuses_receipt(self):
        receipt = self.services.record_schemas.prepare(self.request)
        self.assertEqual(self.services.record_schemas.prepare(self.request), receipt)
        with self.services.conversations.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.record_fields.require_prepared(self.request), receipt)

    def test_personal_native_lock_and_exact_selected_identity_are_required(self):
        from uuid import uuid4

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.schema import _initialization_lock
        from branespace.data_layer.postgresql.extensions.record_preparation import (
            PostgreSQLRecordSchemaMaintenance,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        with (
            open_connection(self.owner) as connection,
            _initialization_lock(connection, self.owner.namespace),
            self.assertRaises(ConversationStorageError),
        ):
            self.services.record_schemas.prepare(self.request)
        changed = replace(
            self.revision, identity=replace(self.initialization_identity, history_id=str(uuid4()))
        )
        port = PostgreSQLRecordSchemaMaintenance(self.owner, self.runtime, changed)
        with self.assertRaises(CoreStorageUnavailable):
            port.prepare(self.request)


if __name__ == "__main__":
    unittest.main()
