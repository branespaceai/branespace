"""Writer-local Context equality evidence keeps native custody and selection."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from tests.integration.models.context_storage.message_sources import MessageSourceContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native import test_history as history_fixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ContextSourceObservationContract(MessageSourceContract):
    def prompt_source_fixture(self):
        from hashlib import sha256

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.models.context.sources import conversation_units
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        owner, journal, sources = self.local_message_sources()
        provider = journal.provider
        if self.dialect == "sqlite":
            connection_owner = SQLiteConnectionOwner(provider.path)
            self.addCleanup(connection_owner.close)
            provider = replace(provider, connection_owner=connection_owner)
        observed = self.enterContext(
            PreparationObservations(
                provider=provider, history=provider.expected_history, require_local=lambda: None
            )
        )
        owner = replace(owner, storage_provider=provider, prompt_observations=observed)
        texts = ("first source", "second source")
        units = conversation_units(
            tuple(
                SimpleNamespace(
                    message_id=source.source_id,
                    content_object_id=source.source_revision,
                    text_blocks=(),
                    role="user",
                    text_metadata=(
                        len(text),
                        len(text.encode()),
                        sha256(text.encode()).hexdigest(),
                    ),
                )
                for source, text in zip(sources, texts, strict=True)
            ),
            owner=owner,
        )
        return owner, sources, units, observed

    def test_rolled_back_writer_discards_retained_source_graph(self):
        from branespace.app.services.models.context.agent_layout import history_text
        from branespace.data_layer.common.agent_custody.context_currentness import (
            sources as graph_read,
        )

        owner, _, units, _ = self.prompt_source_fixture()
        with patch.object(graph_read, "_read", wraps=graph_read._read) as graphs:
            first = history_text(units)
            with (
                self.assertRaisesRegex(ValueError, "discard writer"),
                owner.storage_provider.session() as session,
                session.transaction(),
            ):
                session.events.append(
                    event_type="fixture.source_rollback",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                raise ValueError("discard writer")
            self.assertEqual(history_text(units), first)
            self.assertEqual(graphs.call_count, 2)

    def selected_provider(self):
        history = self.enroll()
        provider = self.provider(history)
        if self.dialect != "sqlite":
            from tests.integration.relevance.storage.fixture import (
                select_initialized_native_provider,
            )

            provider = select_initialized_native_provider(
                self,
                provider,
                engine=self.dialect,
                identity=history.identity,
            )
        return provider


class SQLiteContextSourceObservationTests(ContextSourceObservationContract, unittest.TestCase):
    dialect = "sqlite"
    setUp = history_fixture.SQLiteStorageHistoryTests.setUp
    enroll = history_fixture.SQLiteStorageHistoryTests.enroll
    provider = history_fixture.SQLiteStorageHistoryTests.provider

    def test_message_graph_batch_keeps_exact_source_identity_and_content_validation(self):
        from branespace.app.services.models.context.sources import try_validate_message_sources
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        owner, journal, sources = self.local_message_sources()
        with journal.provider.session() as session, session.transaction() as scope:
            get_brane = session.branes.get_brane

            def wrong_message(identity):
                return get_brane(
                    sources[1].source_id if identity == sources[0].source_id else identity
                )

            with (
                patch.object(session.branes, "get_brane", wrong_message),
                patch.object(session.structured_content, "read", side_effect=AssertionError),
                self.assertRaises(ContextBudgetError),
            ):
                try_validate_message_sources(
                    journal, session, scope, sources, owner.validate_source
                )
            for changed in (
                replace(sources[0], source_revision=sources[1].source_revision),
                replace(sources[0], end=999),
            ):
                with self.assertRaises(ContextBudgetError):
                    try_validate_message_sources(
                        journal, session, scope, (changed, sources[1]), owner.validate_source
                    )
            with (
                patch.object(session.structured_content, "read", return_value=None),
                self.assertRaises(ContextBudgetError),
            ):
                try_validate_message_sources(
                    journal, session, scope, sources, owner.validate_source
                )


class PostgreSQLContextSourceObservationTests(
    ContextSourceObservationContract, PostgreSQLRestoreFixture
):
    dialect = "postgresql"


class MySQLContextSourceObservationTests(ContextSourceObservationContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleContextSourceObservationTests(ContextSourceObservationContract, OracleRestoreFixture):
    dialect = "oracle"

    def test_upgrade_guard_spelling_admits_a_fresh_writer_observation(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.migrations import load_migrations
        from branespace.data_layer.oracle.database.statements import execute

        provider = self.selected_provider()
        migration = next(
            item
            for item in load_migrations()
            if item.source.startswith("CREATE TRIGGER ORACLE_CHANGED_")
            and " ON worker_wake_state\n" in item.source
        )
        # Fresh provisioning regenerates guards; an upgraded home keeps the
        # original migration body. Exercise that installed form explicitly.
        with open_connection(self.operator) as operator:
            execute(
                operator,
                migration.source.replace(
                    "CREATE TRIGGER",
                    "CREATE OR REPLACE TRIGGER",
                    1,
                ),
            )
        with provider.session() as session, session.transaction() as scope:
            before = session.observe_core_writer_reads(scope=scope)
            self.assertEqual(before, session.observe_core_writer_reads(scope=scope))
            session.events.append_in_current_transaction(
                scope=scope,
                event_type="fixture.clock_probe",
                source="fixture",
                actor_id=None,
                payload={},
            )
            self.assertNotEqual(before, session.observe_core_writer_reads(scope=scope))


class SQLServerContextSourceObservationTests(
    ContextSourceObservationContract, SQLServerRestoreFixture
):
    dialect = "sqlserver"
