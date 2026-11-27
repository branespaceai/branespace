"""Real native record-object custody without activation or plugin-code dependency."""

import shutil
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.backup_objects import capture_objects, restore_objects
from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.agents.pending_inputs.test_scheduled_tasks import ScheduledDeletionContract
from tests.integration.domain_records import test_selected_records as records
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class PostgreSQLRecordObjectBackupTests(PostgreSQLRestoreFixture):
    arrange = records.SelectedRecordContract.arrange
    prepare_record_schema = records.PostgreSQLSelectedRecordTests.prepare_record_schema
    prepare = records.SelectedRecordContract.prepare
    create = records.SelectedRecordContract.create
    send = records.SelectedRecordContract.send
    edit_projection = records.SelectedRecordContract.edit_projection

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))
        self.prepare()

    def record_versions(self):
        created, _ = self.create("Original record")
        record_id = created["record_id"]
        first = self.current(record_id)
        response = self.send(
            "replace",
            action_id=str(uuid4()),
            record_id=record_id,
            expected_revision=1,
            document={"title": "Revised record", "note": "Synthetic"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return first, self.current(record_id)

    def current(self, record_id):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.domain_records.get(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                record_type_id=self.record_identity["record_type_id"],
                record_id=record_id,
            )

    def database_document(self, row, provider=None):
        with (provider or self.storage).session(readonly=True) as session, session.read_snapshot():
            return session.structured_content.read(
                brane_id=row.current_version_brane_id,
                schema_id=self.declaration.declaration.record_schema_id,
                object_id=ObjectId(row.content_object_id),
                max_bytes=65_536,
            )

    @contextmanager
    def snapshot(self):
        history = self.enroll()
        self.storage = self.provider(history)
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            yield snapshot

    def test_all_immutable_versions_survive_tombstone_and_missing_plugin_files(self):
        first, current = self.record_versions()
        response = self.send(
            "tombstone",
            action_id=str(uuid4()),
            record_id=current.record_id,
            expected_revision=2,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(self.root.is_relative_to(self.home))
        shutil.rmtree(self.root)
        with self.snapshot() as snapshot:
            roster = capture_object_roster(snapshot)
            self.assertEqual(roster, ())
        for row in (first, current):
            self.assertIsNotNone(self.database_document(row))

    def test_database_documents_do_not_enter_the_physical_file_archive(self):
        first, current = self.record_versions()
        expected = {row.content_object_id: self.database_document(row) for row in (first, current)}
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "archive"
        directory.mkdir(mode=0o700)
        with self.snapshot() as snapshot:
            manifest = capture_objects(self.home, directory, capture_object_roster(snapshot))
        self.assertEqual(manifest.object_count, 0)
        restore_objects(self.home, directory, manifest, excluded_resources=())
        for row in (first, current):
            self.assertEqual(self.database_document(row), expected[row.content_object_id])
            self.assertFalse(self.objects.exists(ObjectId(row.content_object_id)))

    def test_historical_relation_cannot_be_omitted_from_the_roster(self):
        first, _ = self.record_versions()
        self.edit_projection(
            "DELETE FROM relations WHERE id IN (SELECT relation_id FROM relation_participants "
            "WHERE role='content' AND target_type='object' AND target_id=?)",
            (first.content_object_id,),
        )
        with self.snapshot() as snapshot, self.assertRaises(CoreStorageUnavailable):
            capture_object_roster(snapshot)

    def test_projection_cannot_authorize_an_unattested_object(self):
        first, current = self.record_versions()
        # This retained pair satisfies the native content FK but contradicts
        # the current canonical revision. Backup must also reject stale facts.
        self.edit_projection(
            "UPDATE plugin_domain_record_current SET current_version_brane_id=?,content_object_id=? "
            "WHERE record_id=?",
            (first.current_version_brane_id, first.content_object_id, current.record_id),
        )
        with self.snapshot() as snapshot, self.assertRaises(CoreStorageUnavailable):
            capture_object_roster(snapshot)

    def test_foreign_key_protects_historical_private_owner(self):
        from psycopg.errors import ForeignKeyViolation

        from branespace.data_layer.postgresql.database.connection import open_connection

        first, _ = self.record_versions()
        with (
            open_connection(self.operator) as connection,
            self.assertRaises(ForeignKeyViolation),
            connection.transaction(),
        ):
            connection.execute(
                "DELETE FROM resource_ownerships WHERE resource_id=%s", (first.record_id,)
            )
        with self.snapshot() as snapshot:
            self.assertEqual(capture_object_roster(snapshot), ())

    def test_tampered_content_relation_is_not_canonical_provenance(self):
        first, _ = self.record_versions()
        self.edit_projection(
            "UPDATE relations SET weight=0.5 WHERE id IN (SELECT relation_id FROM relation_participants "
            "WHERE role='content' AND target_type='object' AND target_id=?)",
            (first.content_object_id,),
        )
        with (
            self.snapshot() as snapshot,
            self.assertRaises((CoreStorageUnavailable, ResourceAuthorityError, ValueError)),
        ):
            capture_object_roster(snapshot)

    def test_foreign_key_protects_historical_content_from_removal(self):
        from psycopg.errors import ForeignKeyViolation

        from branespace.data_layer.postgresql.database.connection import open_connection

        first, _ = self.record_versions()
        with (
            open_connection(self.operator) as connection,
            self.assertRaises(ForeignKeyViolation),
            connection.transaction(),
        ):
            connection.execute(
                "DELETE FROM structured_content_references WHERE brane_id=%s",
                (first.current_version_brane_id,),
            )
        self.assertIsNotNone(self.database_document(first))
        with self.snapshot() as snapshot:
            self.assertEqual(capture_object_roster(snapshot), ())

    def test_native_restore_preserves_private_records_and_rejects_the_old_history_reader(self):
        from branespace.app.services.extensions.domain_records.authority import (
            CoreLocalRecordStorage,
            DomainRecordAuthorityUnavailable,
        )
        from branespace.app.services.extensions.domain_records.queries import read_domain_record
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        first, current = self.record_versions()
        history = self.enroll()
        old_reader = CoreLocalRecordStorage(
            self.home, provider=self.provider(history), expected_history=history
        )
        args = dict(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            record_id=current.record_id,
            **self.record_identity,
        )
        self.assertEqual(
            read_domain_record(**args, storage=old_reader).document["title"], "Revised record"
        )
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "archive"
        directory.mkdir(mode=0o700)
        path = directory / "core.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, path)
            objects = capture_objects(self.home, directory, capture_object_roster(snapshot))
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with (
            self.provider(history, operator=True).session() as session,
            session.transactions.transaction(),
        ):
            session.events.append(
                event_type="test.after_backup",
                source="test",
                actor_id=None,
                payload={"synthetic": True},
            )
        with (
            self.provider(history, operator=True).session() as session,
            session.transaction() as scope,
        ):
            # Remove only the mutable projection. Native historical fields and
            # their encoding references remain protected by foreign keys.
            session._connection.execute(
                "DELETE FROM plugin_domain_record_current WHERE record_id=%s", (current.record_id,)
            )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            restore_objects(self.home, directory, objects, excluded_resources=())
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                restored_history = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, restored_history)
        with self.assertRaises(DomainRecordAuthorityUnavailable):
            read_domain_record(**args, storage=old_reader)
        new_reader = CoreLocalRecordStorage(
            self.home, provider=self.provider(restored_history), expected_history=restored_history
        )
        read = read_domain_record(**args, storage=new_reader)
        self.assertEqual(read.record.revision, 2)
        self.assertEqual(read.document["title"], "Revised record")
        self.assertIsNotNone(self.database_document(first, self.provider(restored_history)))
        self.assertFalse(self.objects.exists(ObjectId(first.content_object_id)))
        self.assertEqual(new_reader.principal, old_reader.principal)
        with (
            self.provider(restored_history).session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNone(
                session._connection.execute(
                    "SELECT id FROM events WHERE event_type='test.after_backup'"
                ).fetchone()
            )

    def test_canonical_versions_remain_recoverable_without_the_current_projection(self):
        first, current = self.record_versions()
        self.edit_projection(
            "DELETE FROM plugin_domain_record_current WHERE record_id=?", (first.record_id,)
        )
        with self.snapshot() as snapshot:
            self.assertEqual(
                capture_object_roster(snapshot),
                (),
            )

    def extra_content_relation(self, version_id, object_id):
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        with self.storage.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type="test.unsupported.record_content",
                participants=(
                    RelationParticipant("version", RelationTargetType.BRANE, version_id, 1),
                    RelationParticipant("content", RelationTargetType.OBJECT, object_id, 2),
                ),
                actor_id="local.node.operator",
            )

    def test_extra_content_link_is_not_authorized_by_its_version_alone(self):
        first, _ = self.record_versions()
        self.extra_content_relation(first.current_version_brane_id, "f" * 64)
        with (
            self.snapshot() as snapshot,
            self.assertRaisesRegex(CoreStorageUnavailable, "unsupported object-reference"),
        ):
            capture_object_roster(snapshot)

    def test_ambiguous_canonical_links_do_not_select_an_arbitrary_relation(self):
        first, _ = self.record_versions()
        self.extra_content_relation(first.current_version_brane_id, first.content_object_id)
        with (
            self.snapshot() as snapshot,
            self.assertRaisesRegex(CoreStorageUnavailable, "ambiguous"),
        ):
            capture_object_roster(snapshot)

    def test_unknown_lifecycle_contract_stays_closed(self):
        first, _ = self.record_versions()
        with self.storage.session() as session, session.transaction():
            fact = session.events.get_event(first.created_event_id)
            session.events.append(
                event_type=fact.event_type,
                source=fact.source,
                actor_id=fact.actor_id,
                payload={**fact.payload, "schema_version": 99},
            )
        with (
            self.snapshot() as snapshot,
            self.assertRaisesRegex(CoreStorageUnavailable, "unsupported contract"),
        ):
            capture_object_roster(snapshot)


class PostgreSQLScheduledHistoryRestoreTests(PostgreSQLRestoreFixture):
    prepare_deletion = ScheduledDeletionContract.prepare_deletion
    save = ScheduledDeletionContract.save
    due = ScheduledDeletionContract.due
    cancelled_occurrence = ScheduledDeletionContract.cancelled_occurrence
    command_scope = ScheduledDeletionContract.command_scope
    delete_conversation = ScheduledDeletionContract.delete_conversation

    def test_native_backup_restore_preserves_retired_targets_and_reuse_pause(self):
        from branespace.app.services.agents.scheduling.service import ScheduledTasks
        from branespace.app.services.agents.sessions import AgentSessionService
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.agents.pending_inputs.test_scheduled_tasks import Calendar
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )
        from tests.support.agents.runs.session_service import CORE_PLUGIN_SOURCE_ROOT

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        history = self.enroll()
        self.prepare_deletion(self.provider(history))
        occurrence = self.cancelled_occurrence("reuse")
        self.delete_conversation(occurrence)
        before = self.service.snapshot()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        path = directory / "schedules.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, path)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                restored = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, restored)
        sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            storage_provider=self.provider(restored),
        )
        reopened = ScheduledTasks(
            self.home, Calendar(), execution=sessions._execution, clock=lambda: self.now
        )
        from unittest.mock import patch

        from branespace.data_layer.postgresql.substrate.content import (
            PostgreSQLStructuredContentStore,
        )

        expected = [
            dict(
                task,
                requires_review=True,
                occurrences=[dict(run, historical=True) for run in task["occurrences"]],
            )
            for task in before
        ]
        with patch.object(
            PostgreSQLStructuredContentStore,
            "read",
            side_effect=AssertionError("Serialized restored schedule read"),
        ):
            self.assertEqual(reopened.snapshot(), expected)
        with reopened.transaction() as store:
            store.rebuild()
        with patch.object(
            PostgreSQLStructuredContentStore,
            "read",
            side_effect=AssertionError("Serialized rebuilt schedule read"),
        ):
            self.assertEqual(reopened.snapshot(), expected)
            self.assertEqual(reopened.claim_due(), [])


class PostgreSQLOrdinaryCommandRestoreTests(PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        from datetime import UTC, datetime

        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.lifecycle.private_storage import (
            create_private_conversation_in_transaction,
        )
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from tests.support.substrate.structured_content import create_managed_command

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        history = self.enroll()
        provider = self.provider(history)
        with provider.session() as session, session.transaction() as scope:
            profile = create_managed_command(session, scope)
            principal = initialize_local_identity_in_session(session, scope=scope)
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=PrincipalScope(principal.principal_id, principal.private_space_id),
                clock=lambda: datetime(2026, 10, 17, tzinfo=UTC),
                authority_scope="test:command-restore",
                idempotency_key=str(uuid4()),
            )
        queue = PendingInputs(home, execution=PersonalExecutionStorage(provider))
        original = {
            "family": "ordinary",
            "submission": {
                "preset_id": profile.preset_id,
                "preset_revision": profile.preset_revision,
                "goal": [{"type": "text", "text": "Original captured intent"}],
            },
        }
        first = queue.enqueue(
            session_id=conversation.conversation_id,
            input_id=str(uuid4()),
            mode="queue",
            command=original,
        )
        edited = queue.edit(
            session_id=conversation.conversation_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Edited before backup 🧠",
        )
        expected = queue.command(edited)
        self.home, self.history, self.queue = home, history, queue
        self.original, self.first, self.edited, self.expected = original, first, edited, expected

    def capture_commands(self):
        namespace = self.bound_namespace(self.history)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            return capture_object_roster(snapshot)

    def test_missing_local_binding_denies_capture(self):
        with self.provider(self.history).session() as session, session.transaction():
            session._connection.execute("DELETE FROM local_identity_bindings")
        with self.assertRaises(CoreStorageUnavailable):
            self.capture_commands()

    def test_managed_lineage_cannot_be_reinterpreted_as_local_input(self):
        from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CAPTURE_EVENT
        from branespace.kernel.domain.agents.sessions.pending_inputs import INPUT_SOURCE

        with self.provider(self.history).session() as session, session.transaction():
            session.events.append(
                event_type=CAPTURE_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload={"input_id": self.first.input_id},
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture_commands()

    def test_native_restore_keeps_commands_relational_without_reopening_old_queue(self):
        from unittest.mock import patch

        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        home, history, queue = self.home, self.history, self.queue
        original, first, edited, expected = self.original, self.first, self.edited, self.expected
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        path = directory / "commands.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            self.assertEqual(capture_object_roster(snapshot), ())
            artifact = export_core(snapshot, tools, self.operator, path)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                restored = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, restored)
        with self.assertRaises(CoreStorageUnavailable):
            queue.command(edited)
        reopened = PendingInputs(home, execution=PersonalExecutionStorage(self.provider(restored)))
        # Native restoration retains bytes but does not authorize personal
        # execution in a replacement history. The existing runtime fence stays.
        from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict

        with self.assertRaises(PendingInputConflict):
            reopened.command(edited)
        with self.provider(restored).session(readonly=True) as session, session.read_snapshot():
            with patch.object(
                session.structured_content, "read", side_effect=AssertionError("JSON read")
            ):
                for record, command in ((first, original), (edited, expected)):
                    self.assertEqual(
                        session.personal_inputs._commands.read(
                            brane_id=record.input_id, object_id=ObjectId(record.command_object_id)
                        ),
                        command,
                    )
            row = session._connection.execute(
                "SELECT revision,state FROM conversation_pending_inputs WHERE input_id=%s",
                (first.input_id,),
            ).fetchone()
            self.assertEqual((row["revision"], row["state"]), (edited.revision, "pending"))
        self.assertFalse(database_path(home).exists())


class PostgreSQLRouterProfileRestoreTests(PostgreSQLRestoreFixture):
    def test_native_restore_retains_router_history_and_destination_constraints(self):
        import psycopg

        from branespace.bootstrap.home.paths import ensure_home
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from branespace.kernel.domain.agents.presets.composition_presets import (
            AGENT_RUN_COMPOSITION_PRESET_FAMILY,
        )
        from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
        )
        from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )
        from tests.support.substrate.structured_content import StructuredContentContract

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        history = self.enroll()
        original_provider = self.provider(history)
        fixture = StructuredContentContract()
        fixture.home, fixture.provider = home, original_provider
        _, _, _, original = fixture.router_queue_fixture()
        _, _, command, agent = fixture.contextual_queue_fixture()
        basic = RoutingProfileCandidate(
            "basic",
            AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            command["submission"]["preset_id"],
            command["submission"]["preset_revision"],
            "",
        )
        workspace = RoutingProfileCandidate(
            "workspace",
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
            agent.preset_id,
            agent.revision,
            "Use the saved Agent 🌦️",
        )
        current = fixture.replace_router(
            original,
            replace(
                original.document,
                display_name="Restored router 🧠",
                candidates=(basic, *original.document.candidates, workspace),
                fallback_alias="workspace",
            ),
        )
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "routers.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            self.assertEqual(capture_object_roster(snapshot), ())
            artifact = export_core(snapshot, tools, self.operator, path)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                restored = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, restored)
        with self.assertRaises(CoreStorageUnavailable), original_provider.session() as session:
            session.routing_profiles.get(current.profile_id)

        restored_provider = self.provider(restored)
        with restored_provider.session(readonly=True) as session, session.read_snapshot():
            store = session.routing_profiles
            self.assertEqual(store.get(current.profile_id), current)
            event_id, _ = store.event_for_revision(original.profile_id, original.revision)
            self.assertEqual(store.record_at_event(event_id), original)
            self.assertNotIn("record_json", store._fields._root(current.profile_id))
        with (
            restored_provider.session() as session,
            self.assertRaises(psycopg.errors.ForeignKeyViolation),
            session.transaction(),
        ):
            session._connection.execute(
                "DELETE FROM captured_model_profile_revisions WHERE revision=%s",
                (basic.preset_revision,),
            )
        with restored_provider.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE routing_profile_candidates SET description='Corrupted after restore' "
                "WHERE profile_id=%s AND alias='workspace'",
                (current.profile_id,),
            )
        with (
            restored_provider.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(ObjectStoreIntegrityError),
        ):
            session.routing_profiles.get(current.profile_id)
        with restored_provider.session() as session, session.transaction():
            session.routing_profiles.save(current)
        with restored_provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_profiles.get(current.profile_id), current)
        self.assertFalse(database_path(home).exists())
        self.assertFalse(any(path.is_file() for path in (home / "objects").rglob("*")))


class PostgreSQLNativeFieldTests(PostgreSQLRestoreFixture):
    def setUp(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.postgresql.extensions.record_schema import schema_plan
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.governance.identity import PrincipalScope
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
        self.layout, self.target = self.plan.layouts
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            custody.prepare_record_schema(self.request)
        self.storage = self.provider()
        with self.storage.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            self.principal = PrincipalScope(identity.principal_id, identity.private_space_id)

    def publish(self, document, *, layout=None, principal=None, fail_child=False):
        from unittest.mock import patch

        from psycopg import IntegrityError

        from branespace.data_layer.common.domain_record_fields.rows import (
            content_identity,
            decompose_record,
        )
        from branespace.data_layer.postgresql.extensions import domain_records as native
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.domain_records.storage import RecordVersion
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService

        layout, principal = layout or self.layout, principal or self.principal
        with self.storage.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            record = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=layout.declaration.stable_brane_type,
                actor_id=principal.principal_id,
            )
            record_resource_ownership(
                registry=registry,
                ownership=session.ownership,
                transaction_scope=scope,
                principal_scope=principal,
                resource_id=record.id,
                actor_id=principal.principal_id,
            )
            version = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=layout.declaration.version_brane_type,
                actor_id=principal.principal_id,
            )
            session.structured_content.publish(
                brane_id=version.id,
                schema_id=layout.declaration.record_schema_id,
                scope=scope,
                content=canonical_json_bytes(
                    {"record_schema_id": layout.declaration.record_schema_id, "value": document}
                ),
            )
            event = session.events.append(
                event_type=layout.declaration.created_event_type,
                actor_id=principal.principal_id,
                source="fixture.native",
                payload={"record_id": record.id},
            )
            key = RecordVersion(
                record.id, 1, version.id, content_identity(layout, document), event.id
            )
            store = session.record_fields.for_private_scope(principal)
            kwargs = dict(
                request=self.request,
                record_type_id=layout.declaration.record_type_id,
                version=key,
                document=document,
                scope=scope,
            )
            try:
                if fail_child:
                    rows = decompose_record(layout, document)
                    corrupt = replace(
                        rows, rows=(*rows.rows[:-1], replace(rows.rows[-1], values=("x" * 90,)))
                    )
                    with patch.object(native, "decompose_record", return_value=corrupt):
                        store.publish(**kwargs)
                else:
                    store.publish(**kwargs)
            except IntegrityError:
                self.native_integrity_failure = True
                raise
        return key

    @contextmanager
    def native_failure(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.native_integrity_failure = False
        with self.assertRaises(ConversationStorageError):
            yield
        self.assertTrue(self.native_integrity_failure)

    def read(self, version, *, layout=None):
        from unittest.mock import patch

        from branespace.data_layer.postgresql.substrate.content import (
            PostgreSQLStructuredContentStore,
        )

        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                PostgreSQLStructuredContentStore,
                "read",
                side_effect=AssertionError("document fallback"),
            ),
        ):
            return session.record_fields.for_private_scope(self.principal).read(
                request=self.request,
                record_type_id=(layout or self.layout).declaration.record_type_id,
                version=version.key,
            )

    def test_native_fields_preserve_null_unicode_order_and_exact_integer_values(self):
        from tests.unit.extensions.test_native_record_fields import sample_document

        document = sample_document()
        version = self.publish(document)
        self.assertEqual(dict(self.read(version)), document)
        empty = {"label": "Empty", "text": "", "detail": {}, "tags": []}
        self.assertEqual(dict(self.read(self.publish(empty))), empty)

    def test_foreign_keys_reject_missing_wrong_type_and_foreign_owner(self):
        from types import SimpleNamespace

        from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
        from tests.integration.substrate.persistence.test_conversation_storage import (
            ConversationStorageContract,
        )

        target = self.publish({"label": "Correct"}, layout=self.target)
        wrong = self.publish({"label": "Wrong type"})
        self.assertEqual(
            self.read(self.publish({"label": "Linked", "target": target.record_id}))["target"],
            target.record_id,
        )
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        other = self.publish({"label": "Foreign"}, layout=self.target, principal=foreign)
        for record_id in (str(uuid4()), wrong.record_id, other.record_id):
            with self.native_failure():
                self.publish({"label": "Invalid", "target": record_id})
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(other, layout=self.target)

    def test_child_failure_rolls_back_graph_encoding_and_native_rows(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = len(session.events.list_events())
        with self.native_failure():
            self.publish({"label": "Rollback", "tags": ["ok"]}, fail_child=True)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events()), before)
            for table in self.layout.tables:
                self.assertEqual(
                    session._connection.execute(
                        f'SELECT count(*) AS n FROM "{table.name}"'
                    ).fetchone()["n"],
                    0,
                )

    def test_missing_child_is_an_integrity_failure_even_with_retained_encoding(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError

        version = self.publish({"label": "Child", "tags": ["a", "b"]})
        array = next(field.child for field in self.layout.root.fields if field.name == "tags")
        items = array.fields[0].child.name
        with open_connection(self.operator) as connection, connection.transaction():
            connection.execute(f'ALTER TABLE "{items}" DISABLE TRIGGER "{items}_m"')
            connection.execute(
                f'DELETE FROM "{items}" WHERE version_id=%s AND i0=1', (version.version_id,)
            )
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(version)


if __name__ == "__main__":
    unittest.main()
