"""Run the same publication, rollback, deletion and Profile contract on each store.

Remote fixtures are explicitly supplied disposable databases. Tests never use a
configured user home, start a database or substitute SQLite for another engine.
"""

import json
import os
import unittest
from contextlib import nullcontext
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch

from branespace.app.services.models.context.journal import _append, _brane, _link
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_OPERATION_BRANE,
    CONTEXT_OPERATION_STARTED,
    CONVERSATION_CONTEXT_OPERATION,
)
from tests.integration.models.context import test_journal as contract
from tests.integration.substrate.persistence import test_conversation_storage as postgres
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class NativeContextWorkContract:
    def test_native_candidate_work(self):
        selected, summary = self._publish_summary()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            initial = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,), operation_id=selected.operation_id
            )[0]
            metadata_type = type(session.conversations)
        original = metadata_type.read_context_operation_candidates
        engine = self.engine if hasattr(self, "engine") else "postgresql"
        reads = []
        plans = []
        stage = ""
        warmup = False
        sqlserver_queries = []
        admin = self.native.admin() if engine == "oracle" else nullcontext()
        with admin as observer:
            cursor = observer.cursor() if engine == "oracle" else None
            try:

                def counter(connection):
                    if engine == "oracle":
                        from branespace.data_layer.oracle.database.statements import row

                        sid = int(
                            row(connection, "SELECT SYS_CONTEXT('USERENV','SID') AS sid FROM dual")[
                                "sid"
                            ]
                        )
                        cursor.execute(
                            "SELECT s.value FROM v$sesstat s JOIN v$statname n "
                            "ON n.statistic#=s.statistic# WHERE s.sid=:sid "
                            "AND n.name='session logical reads'",
                            {"sid": sid},
                        )
                        return int(cursor.fetchone()[0])
                    if engine == "sqlserver":
                        from branespace.data_layer.sqlserver.database.statements import row

                        return int(
                            row(
                                connection,
                                "SELECT logical_reads FROM sys.dm_exec_sessions WHERE session_id=@@SPID",
                            )["logical_reads"]
                        )
                    if engine == "mysql":
                        with connection.cursor() as current:
                            current.execute(
                                "SHOW SESSION STATUS WHERE Variable_name LIKE 'Handler_read_%'"
                            )
                            return sum(int(value) for _, value in current.fetchall())

                def measured(store, **values):
                    if engine == "postgresql":
                        import psycopg

                        native = psycopg.Cursor.execute
                        captured = []

                        def execute(current, statement, parameters=None, *args, **kwargs):
                            if (
                                isinstance(statement, str)
                                and "kernel.context.operation.started" in statement
                                and "context_limit" in statement
                            ):
                                captured.append((statement, parameters))
                            return native(current, statement, parameters, *args, **kwargs)

                        with patch.object(psycopg.Cursor, "execute", execute):
                            result = original(store, **values)
                        self.assertEqual(len(captured), 1)
                        record = store._connection.execute(
                            "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + captured[0][0],
                            captured[0][1],
                        ).fetchone()
                        plan = next(iter(record.values()))[0]["Plan"]
                        value = sum(
                            plan.get(name, 0)
                            for name in (
                                "Shared Hit Blocks",
                                "Shared Read Blocks",
                                "Local Hit Blocks",
                                "Local Read Blocks",
                            )
                        )

                        def selected_nodes(node):
                            out = [
                                {
                                    name: node[name]
                                    for name in (
                                        "Node Type",
                                        "Relation Name",
                                        "Index Name",
                                        "Actual Rows",
                                        "Rows Removed by Filter",
                                    )
                                    if name in node
                                }
                            ]
                            for child in node.get("Plans", []):
                                out.extend(selected_nodes(child))
                            return out

                        plans.append({"stage": stage, "nodes": selected_nodes(plan)})
                    elif engine == "sqlserver":
                        globals_ = original.__globals__
                        native_rows = globals_["rows"]

                        def capture(connection, statement, parameters):
                            sqlserver_queries.append((statement, dict(parameters)))
                            return native_rows(connection, statement, parameters)

                        before = counter(store._connection)
                        start = len(sqlserver_queries)
                        with patch.dict(globals_, {"rows": capture}):
                            result = original(store, **values)
                        value = counter(store._connection) - before
                        self.assertEqual(len(sqlserver_queries) - start, 1)
                    else:
                        before = counter(store._connection)
                        result = original(store, **values)
                        value = counter(store._connection) - before
                    reads.append(
                        {
                            "stage": stage,
                            "work": value,
                            "candidate_rows": len(result),
                            "warmup": warmup,
                        }
                    )
                    return result

                def sample(label):
                    nonlocal stage, warmup
                    stage = label
                    for index in range(5 if engine == "sqlserver" else 2):
                        warmup = engine == "sqlserver" and index < 2
                        self.assertEqual(self._reusable_summary()[0], (summary,))

                with patch.object(metadata_type, "read_context_operation_candidates", measured):
                    sample("operations_0")
                    for start, stop in ((0, 32), (32, 512)):
                        with self.provider.session() as session, session.transaction() as scope:
                            for index in range(start, stop):
                                operation = _brane(
                                    session,
                                    scope,
                                    self.principal,
                                    CONTEXT_OPERATION_BRANE,
                                    "fixture",
                                )
                                _link(
                                    session,
                                    scope,
                                    CONVERSATION_CONTEXT_OPERATION,
                                    "fixture",
                                    ("conversation", "brane", self.conversation),
                                    ("operation", "brane", operation),
                                )
                                _append(
                                    session,
                                    scope,
                                    CONTEXT_OPERATION_STARTED,
                                    "fixture",
                                    dict(initial.payload)
                                    | {
                                        "operation_id": operation,
                                        "turn_id": "other-" + str(index),
                                        "parent_operation_id": "other-" + str(index),
                                        "compaction_provider_id": "other.compactor",
                                        "profile_revision": "other-profile",
                                    },
                                )
                        sample("operations_" + str(stop))
            finally:
                if cursor is not None:
                    cursor.close()
        if engine == "sqlserver":
            plans.append(self._sqlserver_candidate_plan(sqlserver_queries[-1]))
        print(
            "NATIVE_CONTEXT_CANDIDATES "
            + json.dumps({"engine": engine, "measurements": reads, "plans": plans}, sort_keys=True),
            flush=True,
        )
        self.assertTrue(all(value["candidate_rows"] == 1 for value in reads))
        if engine != "sqlserver":
            small = max(value["work"] for value in reads if value["stage"] == "operations_32")
            large = max(value["work"] for value in reads if value["stage"] == "operations_512")
            self.assertLessEqual(large, small + (8 if engine == "mysql" else 16))

    def _sqlserver_candidate_plan(self, query):
        """Inspect one operator-owned plan without granting runtime SHOWPLAN authority."""
        from tests.integration.relevance.performance.native_meter import (
            sqlserver_statement_plan,
        )

        nodes = sqlserver_statement_plan(self.operator, query)
        self.assertTrue(
            any(
                node["operation"] == "Index Seek"
                and node.get("index") == "[events_context_operation_binding]"
                for node in nodes
            )
        )
        return {"stage": "operations_512", "observer": "operator", "nodes": nodes}


class NativeCatalogContract(NativeContextWorkContract):
    def test_writer_history_observation_recognizes_the_complete_installed_guard_inventory(self):
        from branespace.app.services.models.context.journal import _journal_transaction
        from branespace.kernel.ports.substrate.transactions import CoreWriterReadObservation

        with _journal_transaction(self.provider, admitted=True) as (session, scope):
            first = session.observe_core_writer_reads(scope=scope)
            self.assertIsInstance(first, CoreWriterReadObservation)
            self.assertEqual(first, session.observe_core_writer_reads(scope=scope))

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
class PostgreSQLContextJournalTests(NativeContextWorkContract, contract.ContextJournalTests):
    def prepare_provider(self):
        postgres.PostgreSQLConversationStorageTests.setUp(self)

    def reopen(self):
        provider = postgres.PostgreSQLConversationStorageTests.reopen(self)
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        return replace(provider, expected_history=history)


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
