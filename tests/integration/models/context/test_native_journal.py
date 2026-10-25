"""Run the same publication, rollback, deletion and Profile contract on each store.

Remote fixtures are explicitly supplied disposable databases. Tests never use a
configured user home, start a database or substitute SQLite for another engine.
"""

import os
import unittest
from importlib import import_module

from tests.integration.models.context import test_journal as contract
from tests.integration.substrate.persistence import test_conversation_storage as postgres
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class NativeCatalogContract:
    def test_compaction_schema_matches_the_native_recovery_fingerprint(self):
        provider = self.fixture_type.provider(self, operator=True)
        catalog = import_module(f"branespace.data_layer.{self.engine}.database.catalog")
        with provider.session(readonly=True) as session, session.read_snapshot():
            kwargs = {} if self.engine == "sqlserver" else {"transactions": session.transactions}
            if self.engine == "mysql":
                kwargs["runtime"] = self.runtime
            catalog.require_catalog(session._connection, **kwargs)

    def test_summary_usage_counts_child_calls_once(self):
        from uuid import uuid4

        from branespace.kernel.domain.substrate.native_stats import (
            INPUT_TOKENS,
            OUTPUT_TOKENS,
            AgentRunStatsScope,
            NativeStatsObservation,
        )
        from branespace.kernel.services.substrate.events.token_usage import agent_run_token_usage

        repository = self.statistics_repository()
        scope = AgentRunStatsScope(str(uuid4()), str(uuid4()), str(uuid4()))

        def event(kind, source, payload):
            with self.provider.session() as session, session.transaction():
                session.events.append(
                    event_type=kind, source=source, actor_id=None, payload=payload
                )

        def call(kind, source, metrics=None):
            child = str(uuid4())
            intent = {
                "invocation_id": scope.invocation_id,
                "job_id": scope.job_id,
                "run_id": scope.run_id,
                "child_model_invocation_id": child,
                "model_provider_id": "provider.model",
                "model_provider_plugin_id": "plugin.model",
            }
            event(kind, source, intent)
            event(
                "kernel.model.invocation.started",
                "kernel.model.invocation",
                {
                    "invocation_id": child,
                    "selected_provider_id": "provider.model",
                    "selected_provider_plugin_id": "plugin.model",
                },
            )
            if metrics is not None:
                repository.record(
                    NativeStatsObservation(
                        child,
                        "plugin.agent",
                        "model.infer",
                        "provider.model",
                        "plugin.model",
                        metrics,
                    )
                )
            return intent

        call(
            "kernel.agent.move.model_inference.intent_recorded",
            "kernel.agent.runtime",
            {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25},
        )
        intent = call(
            "kernel.context.summary.requested",
            "kernel.context",
            {INPUT_TOKENS: 200, OUTPUT_TOKENS: 50},
        )
        event("kernel.context.summary.requested", "kernel.context", intent)
        call("kernel.context.summary.requested", "kernel.context")
        call("kernel.context.summary.requested", "untrusted", {INPUT_TOKENS: 999})
        usage = agent_run_token_usage(repository, (scope,))[scope.invocation_id]
        self.assertIsNotNone(usage)
        self.assertEqual(
            (usage.input_tokens, usage.output_tokens, usage.total_tokens), (300, 75, 375)
        )
        self.assertEqual(
            (usage.model_calls, usage.reported_calls, usage.unreported_calls), (3, 2, 1)
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "explicit disposable PostgreSQL required",
)
class PostgreSQLContextJournalTests(contract.ContextJournalTests):
    def prepare_provider(self):
        postgres.PostgreSQLConversationStorageTests.setUp(self)

    reopen = postgres.PostgreSQLConversationStorageTests.reopen


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleContextJournalTests(
    NativeCatalogContract, contract.ContextJournalTests, OracleRestoreFixture
):
    engine, fixture_type = "oracle", OracleRestoreFixture

    def prepare_provider(self):
        OracleRestoreFixture.setUp(self)
        self.provider = OracleRestoreFixture.provider(self)


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLContextJournalTests(
    NativeCatalogContract, contract.ContextJournalTests, MySQLRestoreFixture
):
    engine, fixture_type = "mysql", MySQLRestoreFixture

    def prepare_provider(self):
        MySQLRestoreFixture.setUp(self)
        self.provider = MySQLRestoreFixture.provider(self)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerContextJournalTests(
    NativeCatalogContract, contract.ContextJournalTests, SQLServerRestoreFixture
):
    engine, fixture_type = "sqlserver", SQLServerRestoreFixture

    def prepare_provider(self):
        SQLServerRestoreFixture.setUp(self)
        self.provider = SQLServerRestoreFixture.provider(self)
