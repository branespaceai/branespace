"""Fixed tool-source persistence; host disclosure policy has separate E2E cases."""

import os
import unittest
from dataclasses import replace
from hashlib import sha256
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
from branespace.kernel.ports.models.context_journal import (
    ContextToolSourceContent,
    ContextToolSourcesCommand,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.models.context import test_journal, test_native_journal


class ToolSourceContract:
    setUp = test_journal.ContextJournalTests.setUp

    def command(self, **changes):
        sources = tuple(ContextToolSourceContent(identity, 1, native_request_bytes({
            "tool_exchange": [{"model_call_id": identity, "tool_alias": "tool_0001",
                               "kind": "failure", "stage": "proposal", "settlement": "failed",
                               "effect_certainty": "no_effect"}],
        })) for identity in ("call-one", "call-two"))
        return replace(ContextToolSourcesCommand(
            self.principal, self.conversation, "run", "turn", "move", "invocation", "started", sources,
        ), **changes)

    def events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(
                BRANE_CREATED_EVENT_TYPE, RELATION_CREATED_EVENT_TYPE,
                CONTEXT_TOOL_SOURCE_RECORDED, "test.tool_source.changed",
            ))

    def test_retention_preserves_canonical_order_content_and_owned_graph(self):
        before = self.events()
        command = self.command()
        with _journal_transaction(self.provider, admitted=True) as (session, scope):
            result = session.apply_context_tool_sources(command, scope=scope)
        added = self.events()[len(before):]
        expected = (BRANE_CREATED_EVENT_TYPE, RELATION_CREATED_EVENT_TYPE,
                    RELATION_CREATED_EVENT_TYPE, RELATION_CREATED_EVENT_TYPE,
                    CONTEXT_TOOL_SOURCE_RECORDED, RELATION_CREATED_EVENT_TYPE)
        self.assertEqual(tuple(event.event_type for event in added), expected * 2)
        self.assertEqual(tuple(event.sequence for event in added),
                         tuple(range(added[0].sequence, added[0].sequence + 12)))
        self.assertEqual(tuple(event.actor_id for event in added), (None,) * 12)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            for index, (source, (source_id, content_id)) in enumerate(zip(command.sources, result, strict=True)):
                owned = session.ownership.get_owned(source_id, self.principal, brane_type=CONTEXT_TOOL_SOURCE_BRANE)
                self.assertIsNotNone(owned)
                fact = added[index * 6 + 4]
                self.assertEqual(fact.payload, {
                    "source_id": source_id, "source_revision": content_id,
                    "run_id": command.run_id, "turn_id": command.turn_id,
                    "conversation_id": self.conversation, "model_call_id": source.model_call_id,
                    "entry_count": source.entry_count, "disclosure_move_id": command.disclosure_move_id,
                    "disclosure_invocation_id": command.disclosure_invocation_id,
                    "disclosure_started_event_id": command.disclosure_started_event_id,
                    "portable_schema": TOOL_SOURCE_SCHEMA, "content_digest": sha256(source.content).hexdigest(),
                })
                for kind, participants in (
                    (CONVERSATION_TOOL_SOURCE, (("conversation", "brane", self.conversation),
                                               ("source", "brane", source_id))),
                    (TOOL_SOURCE_CONTENT, (("source", "brane", source_id), ("content", "object", content_id))),
                    (TOOL_SOURCE_FACT, (("source", "brane", source_id), ("fact", "event", fact.id))),
                ):
                    _require_link(session, kind, participants)
                self.assertEqual(session.structured_content.read(
                    brane_id=source_id, schema_id=TOOL_SOURCE_SCHEMA,
                    object_id=ObjectId(content_id), max_bytes=len(source.content),
                ), source.content)

    def test_retention_rejects_nonconversation_parent_without_writing(self):
        before = self.events()
        with (self.assertRaises(ResourceAuthorityError),
              _journal_transaction(self.provider, admitted=True) as (session, scope)):
            session.apply_context_tool_sources(self.command(conversation_id=self.message), scope=scope)
        self.assertEqual(self.events(), before)

    def test_retention_refuses_intervening_mutation_and_poisons_writer(self):
        before = self.events()
        with (self.assertRaises(TransactionScopeError),
              _journal_transaction(self.provider, admitted=True) as (session, scope)):
            session.events.append(event_type="test.tool_source.changed", actor_id=None,
                                  source="fixture", payload={})
            with self.assertRaises(TransactionScopeError):
                session.apply_context_tool_sources(self.command(), scope=scope)
        self.assertEqual(self.events(), before)

    def test_caught_projection_failure_cannot_commit_partial_sources(self):
        before = self.events()
        insert = publication_graph._insert

        def broken(phase, dialect, table, columns, values):
            insert(phase, dialect, table, columns, values)
            if table == "relation_participants":
                raise RuntimeError("synthetic projection failure")

        with (self.assertRaises(TransactionScopeError),  # noqa: SIM117 - separate command/close failures
              patch.object(publication_graph, "_insert", broken),
              _journal_transaction(self.provider, admitted=True) as (session, scope)):
            with self.assertRaises(RuntimeError):
                session.apply_context_tool_sources(self.command(), scope=scope)
        self.assertEqual(self.events(), before)


class SQLiteToolSourceTests(ToolSourceContract, unittest.TestCase):
    prepare_provider = test_journal.ContextJournalTests.prepare_provider


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
                     and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"), "explicit disposable PostgreSQL required")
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


@unittest.skipUnless(test_native_journal.SQLSERVER_AVAILABLE, test_native_journal.SQLSERVER_REQUIRED)
class SQLServerToolSourceTests(ToolSourceContract, test_native_journal.SQLServerRestoreFixture):
    engine, fixture_type = "sqlserver", test_native_journal.SQLServerRestoreFixture
    prepare_provider = test_native_journal.SQLServerContextJournalTests.prepare_provider
