"""Selected immutable message focus and contextual feedback, with real Core facts."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.conversations.messages.content import PreparedMessageContent
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.feedback import LocalFeedbackCommands
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.relevance.query.focus import (
    RelevanceCompletedFocusUnavailable,
    read_completed_relevance_focus,
)
from branespace.app.services.relevance.sources.query_access import RelevanceQuerySourceAccess
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID as AUTHORITY,
)
from branespace.kernel.domain.substrate.feedback import FeedbackCommand, FeedbackReference
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.feedback import FeedbackUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.feedback import FeedbackConflict, FeedbackService
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.relevance.federation.test_http import _route_app
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


def clock():
    return datetime(2026, 10, 7, 12, tzinfo=UTC)


class SelectedSourcesContract:
    def arrange(self):
        (self.home / "objects").mkdir(parents=True, exist_ok=True)
        self.objects = LocalObjectStore(root=self.home / "objects")
        with self.storage.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            self.principal = PrincipalScope(identity.principal_id, identity.private_space_id)
            self.focus = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.principal,
                clock=clock,
                authority_scope="source-fixture",
                idempotency_key="focus",
            )[0].conversation_id

    def conversation(self, principal=None):
        with self.storage.session() as session, session.transaction() as scope:
            return create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=principal or self.principal,
                clock=clock,
                authority_scope="source-fixture",
                idempotency_key=str(uuid4()),
            )[0].conversation_id

    def mutate(self, conversation, action):
        with self.storage.session() as session, session.transaction() as scope:
            return mutate_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.principal,
                clock=clock,
                conversation_id=conversation,
                title=None,
                archived=action == "archive",
                command_name="kernel.conversations.agent_session." + action,
                event_type="kernel.conversation.session."
                + ("archived" if action == "archive" else "restored"),
                authority_scope="source-fixture",
                idempotency_key=str(uuid4()),
                actor_id=self.principal.principal_id,
                origin="managed.http",
            )

    def focus_value(self, conversation=None):
        return read_completed_relevance_focus(
            focus_session_id=conversation or self.focus,
            focus_turn_id=None,
            storage_provider=self.storage,
            expected_history=getattr(self, "history", None),
        )

    def access(self, *, require_authority=lambda: True):
        focus = self.focus_value()
        return RelevanceQuerySourceAccess(
            app_home=self.home,
            focus=focus.context_focus,
            query=focus.authority_query,
            require_authority=require_authority,
            target_authority_id=AUTHORITY,
            storage_provider=self.storage,
            expected_history=getattr(self, "history", None),
        )

    def commands(self):
        return LocalFeedbackCommands(
            self.home,
            storage_provider=self.storage,
            expected_history=getattr(self, "history", None),
        )

    def command(self, target):
        focus = self.focus_value()
        return FeedbackCommand(
            command_id=str(uuid4()),
            actor_id="local.node.operator",
            context=FeedbackReference(
                AUTHORITY,
                self.focus,
                focus.context_focus["conversation_version_brane_id"],
            ),
            target=FeedbackReference(AUTHORITY, target, target),
            kind="context_usefulness",
            direction=1,
            strength=2,
            expected_revision=0,
        )

    def test_selected_pages_cover_every_message_with_bounded_content(self):
        self.arrange()
        expected = {self.message(self.focus, text="語" * 1666)[0] for _ in range(32)}
        # Native metadata does not move object custody out of the owning service.
        access, cursor, seen = self.access(), "", []
        while True:
            page = access.read_focus_page(after=cursor, limit=16, include_text=True)
            self.assertEqual(page["message_count"], 32)
            self.assertLessEqual(sum(len(row["text"].encode()) for row in page["items"]), 65536)
            seen.extend(row["reference"]["brane_id"] for row in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(set(seen), expected)
        self.assertEqual(len(seen), len(expected))
        self.message(self.focus)
        with self.assertRaisesRegex(ValueError, "focus changed"):
            access.read_focus_page()

    def test_feedback_http_is_host_bound_atomic_replayable_and_invalidates_queries(self):
        self.arrange()
        self.message(self.focus)
        target, _ = self.message(self.conversation())
        access, command = self.access(), self.command(target)
        commands = self.commands()
        services = replace(_route_app(None).state.services, feedback_endpoint=commands)
        with TestClient(create_asgi_app(services=services)) as client:
            payload = command.payload()
            del payload["actor_id"]
            path, headers = (
                "/api/v1/feedback/assessments",
                {"Authorization": "Bearer relevance-test"},
            )
            self.assertNotEqual(client.post(path, json=payload).status_code, 200)
            response = client.post(path, json=payload, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(
                client.post(path, json=payload, headers=headers).json(), response.json()
            )
            self.assertEqual(
                client.post(
                    path, json={**payload, "actor_id": "foreign"}, headers=headers
                ).status_code,
                422,
            )
        self.assertEqual(commands.inspect(command), response.json())
        with self.assertRaisesRegex(ValueError, "focus changed"):
            access.read_feedback_page()
        current = self.access().read_feedback_page()
        self.assertEqual(current["items"], [response.json()["assessment"]])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            fact = session.feedback.get(command.assessment_id)
            self.assertEqual(
                session.events.get_event(fact.event_id).payload["command"], command.payload()
            )
            self.assertEqual(
                session.branes.get_brane(fact.assessment_id).source_event_id, fact.event_id
            )

    def test_feedback_rebuild_conflicts_clear_and_exact_retry_after_archive(self):
        self.arrange()
        self.message(self.focus)
        other = self.conversation()
        target, _ = self.message(other)
        commands, command = self.commands(), self.command(target)
        first = commands.record(command)
        changed = replace(command, command_id=str(uuid4()), expected_revision=1, direction=-1)
        second = commands.record(changed)
        with self.assertRaises(FeedbackConflict):
            commands.record(replace(command, command_id=str(uuid4())))
        with self.assertRaises(FeedbackConflict):
            commands.record(replace(command, direction=-1))
        with self.storage.session() as session, session.transaction():
            session.feedback.rebuild(session.events.list_events())
        self.assertEqual(self.commands().inspect(command), second)
        cleared = commands.record(
            replace(changed, command_id=str(uuid4()), expected_revision=2, direction=0, strength=0)
        )
        self.assertEqual(cleared["assessment"]["revision"], 3)
        self.mutate(other, "archive")
        self.assertEqual(commands.record(command), first)
        with self.assertRaises(FeedbackConflict):
            commands.record(replace(changed, command_id=str(uuid4()), expected_revision=3))

    def test_feedback_concurrent_updates_have_one_winner_and_rollback_leaves_no_fact(self):
        self.arrange()
        self.message(self.focus)
        target, _ = self.message(self.conversation())
        command = self.command(target)

        def record(value):
            try:
                return self.commands().record(value)
            except FeedbackConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(record, [command, replace(command, command_id=str(uuid4()), direction=-1)])
            )
        self.assertEqual(sum(result is not None for result in results), 1)
        rollback = replace(command, command_id=str(uuid4()), expected_revision=1)
        with self.storage.session() as session:
            before = session.events.list_events()
            with self.assertRaisesRegex(RuntimeError, "abort"), session.transaction() as scope:
                FeedbackService(
                    session.feedback, session.events, session.branes, session.transactions
                ).record(rollback, scope=scope)
                raise RuntimeError("abort")
            self.assertEqual(session.events.list_events(), before)
            self.assertIsNone(session.feedback.receipt(rollback.command_id))

    def test_archive_restore_changeback_invalidates_focus_and_append_only_growth(self):
        self.arrange()
        first, _ = self.message(self.focus)
        self.message(self.focus)
        access = self.access()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertTrue(
                session.relevance_messages.growth_preserves_messages(
                    after_revision=1, minimum_revision=2
                )
            )
        self.mutate(self.focus, "archive")
        with self.assertRaises(RelevanceCompletedFocusUnavailable):
            self.focus_value()
        self.mutate(self.focus, "restore")
        with self.assertRaisesRegex(ValueError, "focus changed"):
            access.read_focus_page()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            messages = session.relevance_messages
            self.assertEqual(messages.current_revision()[0], 6)
            changes = messages.list_changes(after_revision=0, through_revision=6, limit=256)
            self.assertEqual([item.corpus_revision for item in changes], list(range(1, 7)))
            self.assertFalse(
                messages.growth_preserves_messages(after_revision=1, minimum_revision=2)
            )
            self.assertTrue(messages.get(first).eligible)

    def test_foreign_conversation_and_feedback_target_are_never_private_source_authority(self):
        self.arrange()
        self.message(self.focus)
        foreign_scope = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        foreign = self.conversation(foreign_scope)
        target, _ = self.message(foreign)
        with self.assertRaises(RelevanceCompletedFocusUnavailable):
            self.focus_value(foreign)
        command = self.command(target)
        with self.assertRaises(FeedbackUnavailable):
            self.commands().record(command)
        with self.assertRaises(FeedbackUnavailable):
            self.commands().inspect(
                replace(command, context=replace(command.context, brane_id=foreign))
            )
        with self.assertRaises(ValueError):
            self.commands().inspect(replace(command, actor_id="another"))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.feedback.receipt(command.command_id))

    def test_authority_expiry_during_content_read_discards_page(self):
        self.arrange()
        self.message(self.focus)
        allowed = True
        access = self.access(require_authority=lambda: allowed)
        original = LocalObjectStore.get_bounded

        def revoke(store, *args, **kwargs):
            nonlocal allowed
            allowed = False
            return original(store, *args, **kwargs)

        with (
            patch.object(LocalObjectStore, "get_bounded", revoke),
            self.assertRaisesRegex(ValueError, "authority expired"),
        ):
            access.read_focus_page(include_text=True)

    def test_selected_participants_cannot_borrow_sources_from_another_connection(self):
        with self.storage.session() as first, self.storage.session() as second:
            for name in ("feedback", "relevance_messages"):
                original = getattr(first, name)
                setattr(first, name, getattr(second, name))
                with self.assertRaises(TransactionScopeError), first.transaction():
                    self.fail("mixed source writer admitted")
                with self.assertRaises(TransactionScopeError), first.read_snapshot():
                    self.fail("mixed source reader admitted")
                setattr(first, name, original)

    def test_concurrent_messages_and_rollback_preserve_contiguous_change_feed(self):
        self.arrange()
        with self.assertRaisesRegex(RuntimeError, "abort"):
            self.message(self.focus, rollback=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            messages = list(pool.map(lambda _: self.message(self.focus), range(2)))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            source = session.relevance_messages
            self.assertEqual(source.current_revision()[0], 2)
            changes = source.list_changes(after_revision=0, through_revision=2, limit=2)
            self.assertEqual([item.corpus_revision for item in changes], [1, 2])
            self.assertEqual(
                {item.source.message_id for item in changes}, {item[0] for item in messages}
            )
            self.assertEqual(
                len(source.list_changes(after_revision=1, through_revision=2, limit=1)), 1
            )
            for limit in (0, 257, True):
                with self.subTest(limit=limit), self.assertRaises(ValueError):
                    source.focus_page(self.focus, limit=limit)
            with self.assertRaises(ValueError):
                source.list_changes(after_revision=0, through_revision=3, limit=2)

    def test_foreign_feedback_context_is_content_free_unavailable_through_http(self):
        self.arrange()
        self.message(self.focus)
        target, _ = self.message(self.conversation())
        foreign_scope = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        foreign = self.conversation(foreign_scope)
        self.message(foreign)
        command = self.command(target)
        command = replace(command, context=replace(command.context, brane_id=foreign))
        payload = command.payload()
        del payload["actor_id"]
        services = replace(_route_app(None).state.services, feedback_endpoint=self.commands())
        with TestClient(create_asgi_app(services=services)) as client:
            for suffix in ("inspect", "assessments"):
                response = client.post(
                    "/api/v1/feedback/" + suffix,
                    json=payload,
                    headers={"Authorization": "Bearer relevance-test"},
                )
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"detail": "Feedback is unavailable."})

    def message(
        self, conversation, *, text="Private synthetic message", role="user", rollback=False
    ):
        message_id = str(uuid4())
        content = PreparedMessageContent(message_content_bytes_from_text(text))
        prefix, suffix = ("submitted", "accepted") if role == "user" else ("output", "completed")
        with self.storage.session() as session, session.transaction() as scope:
            event = session.events.append(
                event_type="kernel.conversation.turn." + suffix,
                source="kernel.conversation.runtime",
                actor_id=self.principal.principal_id,
                payload={
                    "conversation_id": conversation,
                    "turn_id": str(uuid4()),
                    prefix + "_message_id": message_id,
                    prefix + "_content_object_id": content.object_id.value,
                },
            )
            session.branes.create_brane(
                brane_id=message_id,
                brane_type="core.message",
                source_event_id=event.id,
            )
            session.structured_content.publish(
                brane_id=message_id,
                schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                content=content.content,
                scope=scope,
            )
            if rollback:
                raise RuntimeError("abort")
        return message_id, content.object_id.value

    def test_selected_source_receives_canonical_messages_and_feedback_reader(self):
        self.arrange()
        first, content = self.message(self.focus)
        second, _ = self.message(self.focus, role="assistant")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            messages = session.relevance_messages
            self.assertEqual(messages.focus_revision(self.focus)[0], 2)
            self.assertEqual(messages.current_revision()[0], 2)
            self.assertEqual(messages.count(), 2)
            self.assertEqual(messages.get(first).content_object_id, content)
            self.assertEqual(
                {row.message_id for row in messages.focus_page(self.focus)}, {first, second}
            )
            self.assertEqual(
                session.feedback.context_revision(
                    actor_id="local.node.operator",
                    authority_id="ai.branespace.core.conversations/local",
                    brane_id=self.focus,
                    kind="context_usefulness",
                ),
                0,
            )


class SQLiteSelectedSourcesTests(SelectedSourcesContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()

    def test_focus_requires_its_provider_and_reports_provider_unavailability(self):
        self.arrange()
        self.message(self.focus)
        with self.assertRaisesRegex(TypeError, "storage_provider"):
            read_completed_relevance_focus(focus_session_id=self.focus, focus_turn_id=None)
        self.assertEqual(
            read_completed_relevance_focus(
                focus_session_id=self.focus,
                focus_turn_id=None,
                storage_provider=self.storage,
            ),
            self.focus_value(),
        )
        with (
            patch.object(type(self.storage), "session", side_effect=CoreStorageUnavailable()),
            self.assertRaises(RelevanceCompletedFocusUnavailable),
        ):
            self.focus_value()


class PostgreSQLSelectedSourcesTests(SelectedSourcesContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = self.provider(history)

    def test_managed_namespace_without_local_identity_cannot_use_personal_readers(self):
        with self.assertRaises(FeedbackUnavailable):
            self.commands()
        with self.assertRaises(RelevanceCompletedFocusUnavailable):
            self.focus_value(str(uuid4()))

    def test_missing_tool_result_fails_before_writing_feedback(self):
        self.arrange()
        self.message(self.focus)
        command = self.command(str(uuid4()))
        command = replace(
            command, target=replace(command.target, authority_id="kernel.plugin_view_results")
        )
        with self.assertRaises(FeedbackConflict):
            self.commands().record(command)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.feedback.receipt(command.command_id))
            self.assertFalse(
                any(event.source == "kernel.feedback" for event in session.events.list_events())
            )

    def test_populated_message_projection_reconstruction_keeps_canonical_eligibility(self):
        from importlib import resources

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        self.arrange()
        other = self.conversation()
        identities = [
            self.message(self.focus)[0],
            self.message(other)[0],
            self.message(self.focus)[0],
        ]
        self.mutate(self.focus, "archive")
        self.mutate(self.focus, "restore")
        self.mutate(other, "archive")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            expected = [session.relevance_messages.get(identity) for identity in identities]
        # An isolated operator rehearsal removes only these derived projections,
        # then executes the actual migration's populated-event reconstruction.
        # This does not claim the full captain/upgrade workflow was exercised.
        sql = (
            resources.files("branespace.data_layer.postgresql.migrations.substrate")
            .joinpath("0034_message_relevance_and_feedback.sql")
            .read_text()
        )
        with (
            open_connection(self.operator) as connection,
            PostgreSQLUnitOfWork(connection).transaction(),
        ):
            connection.execute(
                "DROP TABLE conversation_relevance_changes, conversation_relevance_messages, "
                "feedback_assessments, feedback_command_receipts"
            )
            connection.execute("DROP FUNCTION project_message_relevance_event() CASCADE")
            connection.execute("DROP FUNCTION record_message_relevance_change()")
            connection.execute(sql)
        self.namespace.provision_runtime_access()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            source = session.relevance_messages
            self.assertEqual([source.get(identity) for identity in identities], expected)
            self.assertEqual(source.focus_revision(self.focus)[0], 2)
            self.assertEqual(source.focus_revision(other)[0], 0)
            self.assertEqual(source.current_revision()[0], 3)
        self.message(self.focus)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            changes = session.relevance_messages.list_changes(
                after_revision=0, through_revision=4, limit=4
            )
            self.assertEqual([item.corpus_revision for item in changes], [1, 2, 3, 4])
