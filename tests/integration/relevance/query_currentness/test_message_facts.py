"""Exact message sets preserve original query and paged disclosure boundaries."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.server.features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from branespace.app.services.relevance.persistence.query_reads import RelevanceQueryGrantReads
from branespace.app.services.relevance.sources import canonical
from tests.integration.relevance.runtime import test_selected_message_pages as fixture


@contextmanager
def candidate_reads():
    with (
        patch.object(
            RelevanceQueryGrantReads, "revision", RelevanceQueryGrantReads.closed_revision
        ),
        patch.object(
            canonical, "_current_message_claims_match", canonical._message_claims_match_set
        ),
        patch.object(
            AppRelevanceMessageNeighborhoodEndpoint,
            "_message_facts",
            AppRelevanceMessageNeighborhoodEndpoint._message_facts_set,
        ),
    ):
        yield


class MessageFactsContract:
    def _cleanup_case(self):
        if self.case.doCleanups() is not True:
            self.fail("Nested selected fixture cleanup failed.")

    def setUp(self):
        self.case = self.fixture_type("runTest")
        self.addCleanup(self._cleanup_case)
        self.case.setUp()

    def test_actual_query_and_continuations_keep_canonical_scores_and_single_dispatch(self):
        with candidate_reads():
            self.case.test_actual_http_pages_preserve_scores_without_query_or_embedding_replay()

    def test_revocation_after_content_materialization_withholds_page(self):
        with candidate_reads():
            self.case.test_revocation_after_materialization_withholds_page()

    def test_set_reader_requires_original_snapshot_and_rejects_foreign_selectors(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.services.relevance.persistence.query_reads import query_message_facts
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryMessageRequest
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.case.prepare_pages()
        storage = self.case.composition.query_service._projection_storage
        with storage.open(readonly=True) as owner:
            source = owner.source
            request = RelevanceQueryMessageRequest(
                source.history, source.principal, self.case.focus, self.case.targets
            )
            with self.assertRaises(TransactionScopeError):
                source.session.relevance_query_message_facts(request)
            with source.snapshot():
                facts = query_message_facts(
                    source,
                    focus_conversation_id=self.case.focus,
                    message_ids=(*self.case.targets, self.case.targets[0]),
                )
                self.assertEqual(
                    {value.message_id for value in facts.messages}, set(self.case.targets)
                )
                self.assertEqual(
                    {value.resource_id for value in facts.conversations},
                    {self.case.focus, self.case.target_conversation},
                )
                with self.assertRaises(ValueError):
                    source.session.relevance_query_message_facts(
                        replace(request, principal=PrincipalScope(str(uuid4()), str(uuid4())))
                    )


class SQLiteQueryMessageFactsTests(MessageFactsContract, unittest.TestCase):
    fixture_type = fixture.SQLiteSelectedMessagePagesTests


class PostgreSQLQueryMessageFactsTests(MessageFactsContract, unittest.TestCase):
    fixture_type = fixture.PostgreSQLSelectedMessagePagesTests


def _native_pages_fixture(retrieval_fixture):
    return type(
        "SelectedMessagePagesFixture",
        (fixture.SelectedMessagePagesContract, unittest.TestCase),
        {"setUp": retrieval_fixture.setUp},
    )


@unittest.skipUnless(fixture.retrieval.MYSQL_AVAILABLE, fixture.retrieval.MYSQL_REQUIRED)
class MySQLQueryMessageFactsTests(MessageFactsContract, unittest.TestCase):
    fixture_type = _native_pages_fixture(fixture.retrieval.MySQLSelectedRetrievalTests)


@unittest.skipUnless(fixture.retrieval.ORACLE_AVAILABLE, fixture.retrieval.ORACLE_REQUIRED)
class OracleQueryMessageFactsTests(MessageFactsContract, unittest.TestCase):
    fixture_type = _native_pages_fixture(fixture.retrieval.OracleSelectedRetrievalTests)


@unittest.skipUnless(fixture.retrieval.SQLSERVER_AVAILABLE, fixture.retrieval.SQLSERVER_REQUIRED)
class SQLServerQueryMessageFactsTests(MessageFactsContract, unittest.TestCase):
    fixture_type = _native_pages_fixture(fixture.retrieval.SQLServerSelectedRetrievalTests)
