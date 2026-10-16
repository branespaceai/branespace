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
