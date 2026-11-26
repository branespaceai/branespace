"""Completed-focus reads retain private proof and real callback boundaries."""

import unittest
from contextlib import contextmanager
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.relevance.query import focus
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.query_currentness.test_message_facts import candidate_reads
from tests.integration.relevance.runtime import test_selected_retrieval as fixture


@contextmanager
def candidate_focus():
    with candidate_reads(), patch.object(focus, "_read_focus_values", focus._closed_focus_values):
        yield


class CompletedFocusContract:
    def _cleanup_case(self):
        if self.case.doCleanups() is not True:
            self.fail("Nested selected fixture cleanup failed.")

    def setUp(self):
        self.case = self.fixture_type("runTest")
        self.addCleanup(self._cleanup_case)
        self.case.setUp()

    def test_actual_query_preserves_focus_and_four_audit_boundaries(self):
        self.case.prepare_index()
        self.case.authorize_query()
        owner = self.case.composition.query_service
        before = focus._generic_focus_values(
            owner._storage_provider, owner._storage_history, self.case.focus
        )
        after = focus._closed_focus_values(
            owner._storage_provider, owner._storage_history, self.case.focus
        )
        self.assertEqual(after, before)
        with candidate_focus():
            response = self.case.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.case.target, response.text)
        self.assertEqual(
            [event.payload["record"]["state"] for event in self.case.query_facts()],
            ["prepared", "prepared", "in_flight", "succeeded"],
        )
        self.assertEqual(self.case.call_log.read_text().splitlines(), ["called"])

    def test_callback_committed_revocation_keeps_original_read_boundary(self):
        with candidate_focus():
            self.case.test_maintenance_revocation_between_transactions_blocks_further_reads()

    def test_foreign_conversation_denies_before_source_revision_reads(self):
        self.case.prepare_index()
        owner = self.case.composition.query_service
        with self.case.storage.session(readonly=True) as session:
            messages, feedback = type(session.relevance_messages), type(session.feedback)
        with (
            patch.object(messages, "focus_revision") as count,
            patch.object(feedback, "context_revision") as revisions,
            self.assertRaises(CoreStorageUnavailable),
        ):
            focus._closed_focus_values(
                owner._storage_provider, owner._storage_history, str(uuid4())
            )
        count.assert_not_called()
        revisions.assert_not_called()

    def test_corrupt_private_graph_denies_before_source_revision_reads(self):
        self.case.prepare_index()
        owner = self.case.composition.query_service
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            other = session.ownership.get_owned(
                self.case.target_conversation, owner._storage_principal
            )
            messages, feedback = type(session.relevance_messages), type(session.feedback)
        table = (
            "[__core__].[resource_ownerships]"
            if self.dialect == "sqlserver"
            else "resource_ownerships"
        )
        bind = (
            (lambda key: ":" + key)
            if self.dialect in ("sqlite", "oracle")
            else (lambda key: "%(" + key + ")s")
        )
        with self.case.storage.session() as session, session.transaction():
            commands = (
                (
                    f"DELETE FROM {table} WHERE resource_id={bind('resource')}",
                    {"resource": self.case.target_conversation},
                ),
                (
                    f"UPDATE {table} SET ownership_relation_id={bind('relation')},"
                    f"source_event_id={bind('event')} WHERE resource_id={bind('resource')}",
                    {
                        "relation": other.ownership_relation_id,
                        "event": other.source_event_id,
                        "resource": self.case.focus,
                    },
                ),
            )
            for sql, values in commands:
                if self.dialect in ("sqlite", "postgresql"):
                    session._connection.execute(sql, values).close()
                else:
                    import_module(
                        f"branespace.data_layer.{self.dialect}.database.statements"
                    ).execute(
                        session._connection,
                        sql,
                        values,
                    )
        with (
            patch.object(messages, "focus_revision") as count,
            patch.object(feedback, "context_revision") as revisions,
        ):
            for read in (focus._generic_focus_values, focus._closed_focus_values):
                with self.assertRaises(ResourceAuthorityError):
                    read(owner._storage_provider, owner._storage_history, self.case.focus)
        count.assert_not_called()
        revisions.assert_not_called()


class SQLiteCompletedFocusTests(CompletedFocusContract, unittest.TestCase):
    fixture_type = fixture.SQLiteSelectedRetrievalTests
    dialect = "sqlite"

    def test_unconfirmed_native_cleanup_withholds_completed_focus(self):
        from types import SimpleNamespace

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.case.prepare_index()
        owner = self.case.composition.query_service
        provider_type = type(owner._storage_provider)
        original = provider_type.phase_session

        @contextmanager
        def unconfirmed(provider, **values):
            with original(provider, **values) as native:
                yield native
            native._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(provider_type, "phase_session", unconfirmed),
            self.assertRaises(TransactionScopeError),
        ):
            focus._closed_focus_values(
                owner._storage_provider, owner._storage_history, self.case.focus
            )


class PostgreSQLCompletedFocusTests(CompletedFocusContract, unittest.TestCase):
    fixture_type = fixture.PostgreSQLSelectedRetrievalTests
    dialect = "postgresql"


@unittest.skipUnless(fixture.MYSQL_AVAILABLE, fixture.MYSQL_REQUIRED)
class MySQLCompletedFocusTests(CompletedFocusContract, unittest.TestCase):
    fixture_type = fixture.MySQLSelectedRetrievalTests
    dialect = "mysql"


@unittest.skipUnless(fixture.ORACLE_AVAILABLE, fixture.ORACLE_REQUIRED)
class OracleCompletedFocusTests(CompletedFocusContract, unittest.TestCase):
    fixture_type = fixture.OracleSelectedRetrievalTests
    dialect = "oracle"


@unittest.skipUnless(fixture.SQLSERVER_AVAILABLE, fixture.SQLSERVER_REQUIRED)
class SQLServerCompletedFocusTests(CompletedFocusContract, unittest.TestCase):
    fixture_type = fixture.SQLServerSelectedRetrievalTests
    dialect = "sqlserver"
