"""Shared selected-database content behavior, independent of native SQL syntax."""

from uuid import uuid4

from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    ObjectValidationError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService


class StructuredContentContract:
    def test_personal_queue_publishes_and_reopens_commands_in_selected_database(self):
        from datetime import UTC, datetime
        from unittest.mock import patch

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
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.governance.identity import PrincipalScope

        with self.provider.session() as session, session.transaction() as scope:
            principal = initialize_local_identity_in_session(session, scope=scope)
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=PrincipalScope(principal.principal_id, principal.private_space_id),
                clock=lambda: datetime(2026, 10, 16, tzinfo=UTC),
                authority_scope="test:command-content",
                idempotency_key=str(uuid4()),
            )
        execution = PersonalExecutionStorage(self.provider)
        queue = PendingInputs(self.home, execution=execution)
        command = {
            "family": "ordinary",
            "submission": {
                "preset_id": "preset_" + "a" * 32,
                "preset_revision": "rev_" + "b" * 32,
                "goal": [{"type": "text", "text": "Original native command"}],
            },
        }
        with patch.object(LocalObjectStore, "put", side_effect=AssertionError("file write")):
            first = queue.enqueue(
                session_id=conversation.conversation_id,
                input_id=str(uuid4()),
                mode="queue",
                command=command,
            )
            edited = queue.edit(
                session_id=conversation.conversation_id,
                input_id=first.input_id,
                revision=first.revision,
                action="edit",
                text="Edited native command",
            )
            reopened = PendingInputs(self.home, execution=execution)
            self.assertEqual(
                reopened.command(edited)["submission"]["goal"][0]["text"], "Edited native command"
            )
        self.assertEqual(self.body_count(ObjectId(first.command_object_id)), 1)
        self.assertEqual(self.body_count(ObjectId(edited.command_object_id)), 1)
        self.assertFalse((self.home / "objects").exists())

    def test_scheduled_definition_uses_selected_database_without_files(self):
        from datetime import UTC, datetime
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.services.agents.scheduling.service import ScheduledTasks
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore

        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        tasks = ScheduledTasks(
            self.home,
            SimpleNamespace(next=lambda *_: "2030-01-01T00:00:00Z"),
            execution=PersonalExecutionStorage(self.provider),
            clock=lambda: datetime(2026, 10, 16, tzinfo=UTC),
        )
        definition = {
            "title": "Native database schedule",
            "provider_id": "test.calendar",
            "conversation_mode": "new",
            "family": "ordinary",
            "rule": {
                "frequency": "once",
                "timezone": "UTC",
                "hour": 0,
                "minute": 0,
                "weekday": 0,
                "monthday": 1,
                "once_at": "2030-01-01T00:00:00Z",
            },
            "submission": {
                "preset_id": "preset_" + "a" * 32,
                "preset_revision": "rev_" + "b" * 32,
                "goal": [{"type": "text", "text": "Scheduled native command"}],
            },
        }
        with patch.object(LocalObjectStore, "put", side_effect=AssertionError("file write")):
            first = tasks.save(
                schedule_id=str(uuid4()), expected_revision=0, definition=definition, active=True
            )[0]
            self.assertEqual(tasks.definition(first["definition_id"]), definition)
        self.assertFalse((self.home / "objects").exists())

    def test_database_enforces_schedule_parent_content_and_current_definition(self):
        from branespace.kernel.domain.agents.scheduling.records import Occurrence

        with self.provider.session() as session, session.transaction() as scope:
            first = session.schedules.save(
                str(uuid4()), b'{"title":"First"}', state="paused", next_at=None, scope=scope
            )
            other = session.schedules.save(
                str(uuid4()), b'{"title":"Other"}', state="paused", next_at=None, scope=scope
            )
            occurrence = session.schedules.put(
                Occurrence(str(uuid4()), first.definition_id, 1, "2030-01-01T00:00:00Z", "claimed"),
                scope=scope,
            )
        for table, column, value, key, selected in (
            (
                "scheduled_task_definitions",
                "schedule_id",
                str(uuid4()),
                "definition_id",
                first.definition_id,
            ),
            (
                "scheduled_task_definitions",
                "content_object_id",
                "a" * 64,
                "definition_id",
                first.definition_id,
            ),
            (
                "scheduled_tasks",
                "definition_id",
                other.definition_id,
                "schedule_id",
                first.schedule_id,
            ),
            (
                "scheduled_occurrences",
                "occurrence_id",
                str(uuid4()),
                "occurrence_id",
                occurrence.occurrence_id,
            ),
        ):
            with (
                self.subTest(table=table, column=column),
                self.provider.session() as session,
                self.assertRaises(self.constraint_error),
                session.transaction(),
            ):
                self.native_update(session, table, column, value, key, selected)
        with (
            self.provider.session() as session,
            self.assertRaises(self.constraint_error),
            session.transaction(),
        ):
            self.native_delete(
                session, "structured_content_references", "brane_id", first.schedule_id
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.schedules.get(first.schedule_id), first)
            self.assertEqual(session.schedules.occurrence(occurrence.occurrence_id), occurrence)
        # Native fixtures may share their disposable namespace between cases.
        # Retire the deliberately ownerless low-level records before an app test.
        with self.provider.session() as session, session.transaction() as scope:
            session.schedules.put(
                occurrence.advance(state="cancelled"), previous=occurrence, scope=scope
            )
            for value in (first, other):
                session.schedules.put(value.advance(state="deleted"), previous=value, scope=scope)

    def test_rejected_schedule_save_leaves_no_partial_parent(self):
        for content, state, due in (
            (b"[]", "paused", None),
            (b"{}", "active", None),
            (b"{}", "paused", "not-a-date"),
            (b"{}", "deleted", None),
        ):
            identity = str(uuid4())
            with self.provider.session() as session, session.transaction() as scope:
                with self.assertRaises(ValueError):
                    session.schedules.save(identity, content, state=state, next_at=due, scope=scope)
                self.assertIsNone(session.branes.get_brane(identity))
                self.assertIsNone(session.schedules.get(identity))

    def test_message_graph_publishes_body_in_same_database_without_files(self):
        from branespace.app.services.agents.conversations.messages.content import (
            MessageContentReader,
        )
        from branespace.app.services.agents.conversations.messages.message_graph import (
            prepare_text_blocks_content,
            record_message_graph_in_current_transaction,
        )
        from branespace.app.services.agents.conversations.messages.storage import registry_for

        prepared = prepare_text_blocks_content(("Ostrava 🌦️", "Synthetic second block"))
        with self.provider.session() as session, session.transaction() as scope:
            conversation = self.create_brane(session, scope, "core.conversation")
            record = record_message_graph_in_current_transaction(
                registry=registry_for(session),
                scope=scope,
                conversation_id=conversation,
                content=prepared,
                content_store=session.structured_content,
                actor_id=None,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            reader = MessageContentReader(session.structured_content, record.message_id)
            self.assertEqual(
                reader.inspect_metadata(prepared.object_id).size_bytes, prepared.size_bytes
            )
            self.assertEqual(reader.get(prepared.object_id), prepared.content)
            self.assertIsNotNone(session.relations.get_relation(record.message_content_relation_id))
            with self.assertRaises(ObjectNotFoundError):
                MessageContentReader(session.structured_content, conversation).get(
                    prepared.object_id
                )
        self.assertFalse((self.home / "objects").exists())

    def test_message_graph_abort_leaves_no_body_or_reference(self):
        from branespace.app.services.agents.conversations.messages.message_graph import (
            prepare_text_blocks_content,
            record_message_graph_in_current_transaction,
        )
        from branespace.app.services.agents.conversations.messages.storage import registry_for

        content = prepare_text_blocks_content(("Rollback " + str(uuid4()),))
        with (
            self.assertRaises(LookupError),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            conversation = self.create_brane(session, scope, "core.conversation")
            record = record_message_graph_in_current_transaction(
                registry=registry_for(session),
                scope=scope,
                conversation_id=conversation,
                content=content,
                content_store=session.structured_content,
                actor_id=None,
            )
            raise LookupError("synthetic after-publication abort")
        self.assertEqual(self.body_count(content.object_id), 0)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.branes.get_brane(record.message_id))
            self.assertIsNone(session.relations.get_relation(record.message_content_relation_id))

    def test_reference_metadata_requires_exact_parent_schema_and_snapshot(self):
        brane, stored = self.publish()
        with self.provider.session(readonly=True) as session:
            with self.assertRaises(TransactionScopeError):
                session.structured_content.inspect_reference(
                    brane_id=brane, schema_id="message.v1", object_id=stored.object_id
                )
            with session.read_snapshot():
                self.assertEqual(
                    session.structured_content.inspect_reference(
                        brane_id=brane, schema_id="message.v1", object_id=stored.object_id
                    ),
                    stored,
                )
                for parent, schema in ((str(uuid4()), "message.v1"), (brane, "other.v1")):
                    with self.assertRaises(ObjectNotFoundError):
                        session.structured_content.inspect_reference(
                            brane_id=parent, schema_id=schema, object_id=stored.object_id
                        )

    def create_brane(self, session, scope, kind="core.message"):
        return (
            BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            .create_brane_in_current_transaction(scope=scope, brane_type=kind, actor_id=None)
            .id
        )

    def publish(self, content=b'{"text":"hello"}', schema="message.v1"):
        with self.provider.session() as session, session.transaction() as scope:
            brane = self.create_brane(session, scope)
            stored = session.structured_content.publish(
                brane_id=brane, schema_id=schema, content=content, scope=scope
            )
        return brane, stored

    def read(self, brane, stored, schema="message.v1", limit=65536):
        missing = None
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            try:
                return session.structured_content.read(
                    brane_id=brane, schema_id=schema, object_id=stored.object_id, max_bytes=limit
                )
            except ObjectNotFoundError as error:
                missing = error
        raise missing

    def test_exact_unicode_and_whitespace_survive_reopen_without_file_store(self):
        content = '{ "text": "Ostrava 🌦️", "count": 2 }\n'.encode()
        brane, stored = self.publish(content)
        self.assertEqual(stored.object_id, ObjectId.from_bytes(content))
        self.assertEqual(stored.size_bytes, len(content))
        self.assertEqual(self.read(brane, stored), content)
        self.assertFalse((self.home / "objects").exists())

    def test_message_and_business_document_share_storage_but_not_references(self):
        message, message_body = self.publish()
        document, document_body = self.publish(b'{"value":{"invoice":7}}', "invoice.v1")
        self.assertEqual(
            self.read(document, document_body, "invoice.v1"), b'{"value":{"invoice":7}}'
        )
        for brane, body, schema in (
            (message, document_body, "invoice.v1"),
            (document, message_body, "message.v1"),
            (message, message_body, "invoice.v1"),
        ):
            with self.subTest(schema=schema), self.assertRaises(ObjectNotFoundError):
                self.read(brane, body, schema)

    def test_bounded_read_never_returns_a_partial_document(self):
        content = '{"text":"🌦️"}'.encode()
        brane, stored = self.publish(content)
        self.assertIsNone(self.read(brane, stored, limit=len(content) - 1))
        self.assertEqual(self.read(brane, stored, limit=len(content)), content)

    def test_rollback_removes_graph_and_body_together(self):
        with (
            self.assertRaises(LookupError),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            brane = self.create_brane(session, scope)
            stored = session.structured_content.publish(
                brane_id=brane, schema_id="message.v1", content=b"{}", scope=scope
            )
            raise LookupError("synthetic abort")
        with self.assertRaises(ObjectNotFoundError):
            self.read(brane, stored)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.branes.get_brane(brane))

    def test_identical_publication_is_idempotent_and_schema_rebinding_is_rejected(self):
        brane, stored = self.publish()
        with self.provider.session() as session, session.transaction() as scope:
            again = session.structured_content.publish(
                brane_id=brane, schema_id="message.v1", content=b'{"text":"hello"}', scope=scope
            )
            self.assertEqual(again, stored)
            with self.assertRaises(ObjectStoreIntegrityError):
                session.structured_content.publish(
                    brane_id=brane, schema_id="changed.v1", content=b'{"text":"hello"}', scope=scope
                )

    def test_raw_files_duplicate_json_keys_and_nonfinite_numbers_are_rejected(self):
        for content in (b"%PDF-content", b"\x89PNG\r\n", b"[]", b'{"a":1,"a":2}', b'{"n":NaN}'):
            with self.subTest(content_type=content[:4]), self.assertRaises(ObjectValidationError):
                self.publish(content)

    def test_foreign_or_ended_transaction_cannot_publish_and_reads_need_snapshot(self):
        brane, stored = self.publish()
        with self.provider.session() as session:
            with session.transaction() as scope:
                pass
            with self.assertRaises(TransactionScopeError):
                session.structured_content.publish(
                    brane_id=brane, schema_id="message.v1", content=b"{}", scope=scope
                )
            with self.assertRaises(TransactionScopeError):
                session.structured_content.read(
                    brane_id=brane,
                    schema_id="message.v1",
                    object_id=stored.object_id,
                    max_bytes=1024,
                )

    def test_removing_one_reference_keeps_shared_body_and_last_removal_prunes_it(self):
        content = ('{"shared":"' + str(uuid4()) + '"}').encode()
        first, stored = self.publish(content)
        second, duplicate = self.publish(content)
        self.assertEqual(stored, duplicate)
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(brane_id=first, scope=scope)
        with self.assertRaises(ObjectNotFoundError):
            self.read(first, stored)
        self.assertEqual(self.read(second, duplicate), content)
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(brane_id=second, scope=scope)
        with self.assertRaises(ObjectNotFoundError):
            self.read(second, duplicate)
        self.assertEqual(self.body_count(stored.object_id), 0)

    def test_deletion_rollback_retains_exact_body_and_reference(self):
        brane, stored = self.publish()
        with (
            self.assertRaises(LookupError),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.structured_content.remove_references(brane_id=brane, scope=scope)
            raise LookupError("synthetic abort")
        self.assertEqual(self.read(brane, stored), b'{"text":"hello"}')

    def test_missing_parent_cannot_leave_a_body_if_caller_handles_rejection(self):
        content = b'{"text":"missing parent"}'
        with (
            self.provider.session() as session,
            session.transaction() as scope,
            self.assertRaises(ObjectNotFoundError),
        ):
            session.structured_content.publish(
                brane_id=str(uuid4()), schema_id="message.v1", content=content, scope=scope
            )
        self.assertEqual(self.body_count(ObjectId.from_bytes(content)), 0)

    def test_body_larger_than_native_short_string_limit_roundtrips(self):
        content = ('{"text":"' + "🌦️" * 8000 + '"}').encode()
        brane, stored = self.publish(content)
        self.assertEqual(self.read(brane, stored, limit=len(content)), content)

    def test_database_rejects_dangling_parent_and_content_references(self):
        brane, stored = self.publish()
        for table, column, value in (
            ("branes", "id", brane),
            ("structured_content_objects", "object_id", stored.object_id.value),
        ):
            with (
                self.subTest(table=table),
                self.provider.session() as session,
                self.assertRaises(self.constraint_error),
                session.transaction(),
            ):
                self.native_delete(session, table, column, value)
        self.assertEqual(self.read(brane, stored), b'{"text":"hello"}')

    def managed_command_fixture(self, *, attachments=False):
        from branespace.kernel.domain.agents.presets.composition_presets import (
            AgentRunCompositionPresetDocument,
        )
        from branespace.kernel.domain.agents.sessions.managed_input_content import (
            ManagedInputCommand,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnAttachment,
        )
        from branespace.kernel.services.composition_presets.agent_run import (
            AgentRunCompositionPresetService,
        )

        with self.provider.session() as session:
            profile = (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id="preset_" + uuid4().hex,
                    document=AgentRunCompositionPresetDocument(
                        "Captured profile",
                        "test.agent",
                        "test.agent.plugin",
                        "test.model",
                        "test.model.plugin",
                        "test-model",
                    ),
                    timestamp="2026-10-16T12:00:00.000Z",
                    command_origin="local.cli",
                    actor_id=None,
                )
                .record
            )
        items = ()
        with self.provider.session() as session, session.transaction() as scope:
            parent = self.create_brane(session, scope, "core.conversation.input")
            if attachments:
                artifact = self.create_brane(session, scope, "core.artifact")
                version = self.create_brane(session, scope, "core.artifact.version")
                items = (
                    AgentSessionTurnAttachment(
                        1,
                        artifact,
                        version,
                        ObjectId.from_bytes(b"physical bytes").value,
                        "Forecast 🌦️.png",
                        "image/png",
                        len(b"physical bytes"),
                    ),
                )
        command = ManagedInputCommand(
            profile.preset_id,
            profile.revision,
            ("First 🌦️" * 1200, "Second\nblock"),
            items,
            bool(items),
            "sha256:" + "a" * 64 if items else None,
        )
        return parent, profile, command

    def publish_managed_command(self, parent, command):
        with self.provider.session() as session, session.transaction() as scope:
            return session.managed_input_content.publish(
                brane_id=parent, command=command, scope=scope
            )

    def read_managed_command(self, parent, stored):
        from unittest.mock import patch

        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.structured_content, "read", side_effect=AssertionError("JSON read")
            ),
        ):
            return session.managed_input_content.read(brane_id=parent, object_id=stored.object_id)

    def test_managed_commands_read_ordered_relations_without_json_or_files(self):
        parent, _, command = self.managed_command_fixture(attachments=True)
        stored = self.publish_managed_command(parent, command)
        self.assertEqual(self.read_managed_command(parent, stored), command)
        self.assertFalse((self.home / "objects").exists())
        # Intact canonical JSON must not mask a missing normalized projection.
        with self.provider.session() as session, session.transaction():
            self.native_delete(
                session, "managed_input_text_blocks", "object_id", stored.object_id.value
            )
        with self.assertRaises((ObjectStoreIntegrityError, ValueError)):
            self.read_managed_command(parent, stored)

    def test_managed_commands_retain_exact_profile_revision_after_profile_edit(self):
        from dataclasses import replace

        from branespace.kernel.services.composition_presets.agent_run import (
            AgentRunCompositionPresetService,
        )

        parent, profile, command = self.managed_command_fixture()
        stored = self.publish_managed_command(parent, command)
        with self.provider.session() as session:
            AgentRunCompositionPresetService(
                presets=session.presets, events=session.events, transactions=session.transactions
            ).replace(
                preset_id=profile.preset_id,
                expected_revision=profile.revision,
                document=replace(
                    profile.document, display_name="Revised profile", model_id="new-model"
                ),
                timestamp="2026-10-16T12:01:00.000Z",
                command_origin="local.cli",
                actor_id=None,
            )
        self.assertEqual(self.read_managed_command(parent, stored), command)
        edited = replace(command, text_blocks=("Edited text, original exact selection",))
        newer = self.publish_managed_command(parent, edited)
        self.assertEqual(self.read_managed_command(parent, newer), edited)
        foreign_parent, foreign_profile, _ = self.managed_command_fixture()
        with self.assertRaises(ObjectStoreIntegrityError):
            self.publish_managed_command(
                foreign_parent, replace(command, preset_id=foreign_profile.preset_id)
            )

    def test_managed_command_foreign_keys_protect_profile_and_attachment_identity(self):
        parent, _, command = self.managed_command_fixture(attachments=True)
        stored = self.publish_managed_command(parent, command)
        for table, column, value, key, selected in (
            (
                "managed_input_commands",
                "profile_revision",
                "rev_" + uuid4().hex,
                "object_id",
                stored.object_id.value,
            ),
            (
                "captured_model_profile_revisions",
                "source_event_id",
                str(uuid4()),
                "revision",
                command.preset_revision,
            ),
            (
                "captured_model_profile_revisions",
                "preset_id",
                "preset_" + uuid4().hex,
                "revision",
                command.preset_revision,
            ),
            (
                "captured_artifact_versions",
                "artifact_id",
                str(uuid4()),
                "artifact_version_id",
                command.attachments[0].artifact_version_id,
            ),
            (
                "captured_artifact_versions",
                "content_object_id",
                "f" * 64,
                "artifact_version_id",
                command.attachments[0].artifact_version_id,
            ),
            (
                "managed_input_attachments",
                "artifact_version_id",
                str(uuid4()),
                "object_id",
                stored.object_id.value,
            ),
        ):
            with (
                self.subTest(table=table, column=column),
                self.provider.session() as session,
                self.assertRaises(self.constraint_error),
                session.transaction(),
            ):
                self.native_update(session, table, column, value, key, selected)
        self.assertEqual(self.read_managed_command(parent, stored), command)

    def test_managed_command_rollback_and_last_reference_cleanup_are_atomic(self):
        parent, _, command = self.managed_command_fixture()
        with (
            self.assertRaises(LookupError),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            rolled_back = session.managed_input_content.publish(
                brane_id=parent, command=command, scope=scope
            )
            raise LookupError("synthetic abort")
        self.assertEqual(self.body_count(rolled_back.object_id), 0)
        first = self.publish_managed_command(parent, command)
        with self.provider.session() as session, session.transaction() as scope:
            second_parent = self.create_brane(session, scope, "core.conversation.input")
            second = session.managed_input_content.publish(
                brane_id=second_parent, command=command, scope=scope
            )
            session.structured_content.remove_references(brane_id=parent, scope=scope)
        self.assertEqual(self.read_managed_command(second_parent, second), command)
        with self.provider.session() as session, session.transaction() as scope:
            session.structured_content.remove_references(brane_id=second_parent, scope=scope)
        self.assertEqual(self.body_count(first.object_id), 0)
        # A fresh capture with the same content proves dependent rows were pruned.
        restored = self.publish_managed_command(parent, command)
        self.assertEqual(self.read_managed_command(parent, restored), command)
