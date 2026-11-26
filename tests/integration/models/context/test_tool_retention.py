"""Fixed tool-source persistence; host disclosure policy has separate E2E cases."""

import os
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.models.context.journal import _journal_transaction
from branespace.app.services.models.context.readback import _require_link
from branespace.data_layer.agent_custody.context_journal import publication_graph
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_TOOL_SOURCE_BRANE,
    CONTEXT_TOOL_SOURCE_RECORDED,
    CONVERSATION_TOOL_SOURCE,
    TOOL_SOURCE_CONTENT,
    TOOL_SOURCE_FACT,
    TOOL_SOURCE_SCHEMA,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.models.context_journal import (
    ContextToolSourceContent,
    ContextToolSourcesCommand,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.models.context import test_journal, test_native_journal


class ToolSourceContract:
    setUp = test_journal.ContextJournalTests.setUp
    begin = test_journal.ContextJournalTests.begin
    validate = test_journal.ContextJournalTests.validate

    def test_backup_keeps_private_context_and_recognizes_only_proven_deletion(self):
        from branespace.app.services.agents.sessions.lifecycle import (
            private_deletions,
            private_mutations,
            private_storage,
        )
        from branespace.data_layer.agent_custody.context_currentness.backup import (
            capture_context_content_relations,
        )
        from branespace.kernel.domain.model_context.persistence import CONTEXT_COVERAGE_RECORDED

        owner = dict(
            principal_scope=self.principal,
            clock=lambda: datetime.now(UTC),
            authority_scope="context-backup",
        )
        with self.provider.session() as session, session.transaction() as tx:
            created, _ = private_storage.create_private_conversation_in_transaction(
                session=session, transaction_scope=tx, idempotency_key="create", **owner
            )
        self.conversation = created.conversation_id
        journal, _ = test_journal.ContextJournalTests._publish_summary(self)
        with _journal_transaction(self.provider, admitted=True) as (session, tx):
            sources = session.apply_context_tool_sources(self.command(), scope=tx)

        def capture(session):
            return capture_context_content_relations(
                SimpleNamespace(
                    _connection=session._connection, require_active=session.require_coherent_read
                ),
                dialect=type(session.events).__module__.split(".")[2],
                ownership=session.ownership,
                relations=session.relations,
                events=session.events,
                content_store=session.structured_content,
                limit=100,
            )

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            live = capture(session)
            self.assertEqual(len(live), 3)
            (coverage,) = session.events.list_events_by_type(
                event_types=(CONTEXT_COVERAGE_RECORDED,), operation_id=journal.operation_id
            )
        for identity in (sources[0][0], coverage.payload["summary_id"]):
            with (
                self.subTest(identity=identity),
                self.assertRaisesRegex(RuntimeError, "rollback test edit"),
                self.provider.session() as session,
                session.transaction() as tx,
            ):
                session.structured_content.remove_references(brane_id=identity, scope=tx)
                with self.assertRaisesRegex(CoreStorageUnavailable, "missing"):
                    capture(session)
                raise RuntimeError("rollback test edit")
        action = dict(
            **owner,
            conversation_id=self.conversation,
            actor_id=self.principal.principal_id,
            origin="managed.http",
        )
        with self.provider.session() as session, session.transaction() as tx:
            private_mutations.mutate_owned_conversation_in_transaction(
                session=session,
                transaction_scope=tx,
                title=None,
                archived=True,
                idempotency_key="archive",
                command_name=private_mutations.AGENT_SESSION_ARCHIVE_COMMAND,
                event_type=private_mutations.AGENT_SESSION_ARCHIVED_EVENT_TYPE,
                **action,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(capture(session), live)
        with self.provider.session() as session, session.transaction() as tx:
            private_deletions.delete_owned_conversation_in_transaction(
                session=session, transaction_scope=tx, idempotency_key="delete", **action
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(capture(session), live)
            with self.assertRaises(FileNotFoundError):
                session.structured_content.inspect_reference(
                    brane_id=sources[0][0],
                    schema_id=TOOL_SOURCE_SCHEMA,
                    object_id=ObjectId(sources[0][1]),
                )

    def command(self, **changes):
        sources = tuple(
            ContextToolSourceContent(
                identity,
                1,
                native_request_bytes(
                    {
                        "tool_exchange": [
                            {
                                "model_call_id": identity,
                                "tool_alias": "tool_0001",
                                "kind": "failure",
                                "stage": "proposal",
                                "settlement": "failed",
                                "effect_certainty": "no_effect",
                            }
                        ],
                    }
                ),
            )
            for identity in ("call-one", "call-two")
        )
        return replace(
            ContextToolSourcesCommand(
                self.principal,
                self.conversation,
                "run",
                "turn",
                "move",
                "invocation",
                "started",
                sources,
            ),
            **changes,
        )

    def events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(
                event_types=(
                    BRANE_CREATED_EVENT_TYPE,
                    RELATION_CREATED_EVENT_TYPE,
                    CONTEXT_TOOL_SOURCE_RECORDED,
                    "test.tool_source.changed",
                )
            )

    def test_retention_preserves_canonical_order_content_and_owned_graph(self):
        before = self.events()
        command = self.command()
        with _journal_transaction(self.provider, admitted=True) as (session, scope):
            result = session.apply_context_tool_sources(command, scope=scope)
        added = self.events()[len(before) :]
        expected = (
            BRANE_CREATED_EVENT_TYPE,
            RELATION_CREATED_EVENT_TYPE,
            RELATION_CREATED_EVENT_TYPE,
            RELATION_CREATED_EVENT_TYPE,
            CONTEXT_TOOL_SOURCE_RECORDED,
            RELATION_CREATED_EVENT_TYPE,
        )
        self.assertEqual(tuple(event.event_type for event in added), expected * 2)
        self.assertEqual(
            tuple(event.sequence for event in added),
            tuple(range(added[0].sequence, added[0].sequence + 12)),
        )
        self.assertEqual(tuple(event.actor_id for event in added), (None,) * 12)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            for index, (source, (source_id, content_id)) in enumerate(
                zip(command.sources, result, strict=True)
            ):
                owned = session.ownership.get_owned(
                    source_id, self.principal, brane_type=CONTEXT_TOOL_SOURCE_BRANE
                )
                self.assertIsNotNone(owned)
                fact = added[index * 6 + 4]
                self.assertEqual(
                    fact.payload,
                    {
                        "source_id": source_id,
                        "source_revision": content_id,
                        "run_id": command.run_id,
                        "turn_id": command.turn_id,
                        "conversation_id": self.conversation,
                        "model_call_id": source.model_call_id,
                        "entry_count": source.entry_count,
                        "disclosure_move_id": command.disclosure_move_id,
                        "disclosure_invocation_id": command.disclosure_invocation_id,
                        "disclosure_started_event_id": command.disclosure_started_event_id,
                        "portable_schema": TOOL_SOURCE_SCHEMA,
                        "content_digest": sha256(source.content).hexdigest(),
                    },
                )
                for kind, participants in (
                    (
                        CONVERSATION_TOOL_SOURCE,
                        (
                            ("conversation", "brane", self.conversation),
                            ("source", "brane", source_id),
                        ),
                    ),
                    (
                        TOOL_SOURCE_CONTENT,
                        (("source", "brane", source_id), ("content", "object", content_id)),
                    ),
                    (
                        TOOL_SOURCE_FACT,
                        (("source", "brane", source_id), ("fact", "event", fact.id)),
                    ),
                ):
                    _require_link(session, kind, participants)
                self.assertEqual(
                    session.structured_content.read(
                        brane_id=source_id,
                        schema_id=TOOL_SOURCE_SCHEMA,
                        object_id=ObjectId(content_id),
                        max_bytes=len(source.content),
                    ),
                    source.content,
                )

    def test_retention_rejects_nonconversation_parent_without_writing(self):
        before = self.events()
        with (
            self.assertRaises(ResourceAuthorityError),
            _journal_transaction(self.provider, admitted=True) as (session, scope),
        ):
            session.apply_context_tool_sources(
                self.command(conversation_id=self.message), scope=scope
            )
        self.assertEqual(self.events(), before)

    def test_retention_refuses_intervening_mutation_and_poisons_writer(self):
        before = self.events()
        with (
            self.assertRaises(TransactionScopeError),
            _journal_transaction(self.provider, admitted=True) as (session, scope),
        ):
            session.events.append(
                event_type="test.tool_source.changed", actor_id=None, source="fixture", payload={}
            )
            with self.assertRaises(TransactionScopeError):
                session.apply_context_tool_sources(self.command(), scope=scope)
        self.assertEqual(self.events(), before)

    def test_caught_projection_failure_cannot_commit_partial_sources(self):
        before = self.events()
        insert = publication_graph.write_links

        def broken(phase, dialect, links):
            insert(phase, dialect, links)
            raise RuntimeError("synthetic projection failure")

        with (
            self.assertRaises(TransactionScopeError),  # noqa: SIM117 - separate command/close failures
            patch.object(publication_graph, "write_links", broken),
            _journal_transaction(self.provider, admitted=True) as (session, scope),
        ):
            with self.assertRaises(RuntimeError):
                session.apply_context_tool_sources(self.command(), scope=scope)
        self.assertEqual(self.events(), before)


class SQLiteToolSourceTests(ToolSourceContract, unittest.TestCase):
    prepare_provider = test_journal.ContextJournalTests.prepare_provider


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "explicit disposable PostgreSQL required",
)
class PostgreSQLToolSourceTests(ToolSourceContract, unittest.TestCase):
    prepare_provider = test_native_journal.PostgreSQLContextJournalTests.prepare_provider
    reopen = test_native_journal.PostgreSQLContextJournalTests.reopen


@unittest.skipUnless(test_native_journal.ORACLE_AVAILABLE, test_native_journal.ORACLE_REQUIRED)
class OracleToolSourceTests(ToolSourceContract, test_native_journal.OracleRestoreFixture):
    engine, fixture_type = "oracle", test_native_journal.OracleRestoreFixture
    prepare_provider = test_native_journal.OracleContextJournalTests.prepare_provider


@unittest.skipUnless(test_native_journal.MYSQL_AVAILABLE, test_native_journal.MYSQL_REQUIRED)
class MySQLToolSourceTests(ToolSourceContract, test_native_journal.MySQLRestoreFixture):
    engine, fixture_type = "mysql", test_native_journal.MySQLRestoreFixture
    prepare_provider = test_native_journal.MySQLContextJournalTests.prepare_provider


@unittest.skipUnless(
    test_native_journal.SQLSERVER_AVAILABLE, test_native_journal.SQLSERVER_REQUIRED
)
class SQLServerToolSourceTests(ToolSourceContract, test_native_journal.SQLServerRestoreFixture):
    engine, fixture_type = "sqlserver", test_native_journal.SQLServerRestoreFixture
    prepare_provider = test_native_journal.SQLServerContextJournalTests.prepare_provider
