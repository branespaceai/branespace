"""Immutable captured model budgets through selected policy-store composition."""

import os
import unittest
from unittest.mock import patch

from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    RUN_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyCaptureError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.function_tools.storage import test_journal as storage_fixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.unit.agents.runs.test_sequential_job_metadata_single_binding_validation import _metadata


class SelectedCaptureContract:
    def arrange(self):
        self.storage = self.enterContext(self.provider.session())
        self.runtime_service = RuntimeService(
            runtime=self.storage.runtime, events=self.storage.events, transactions=self.storage
        )
        with self.storage.transaction() as scope:
            self.captured = self.storage.agent_run_policy.replace_policy(
                expected_revision=None, policy=AgentRunPolicy(50), scope=scope
            )
        self.job, self.run = self.create(self.captured.value())

    def create(self, capture, *, source=None):
        payload = _metadata(function_session_binding())
        if capture is not None:
            payload["agent_run_policy"] = capture
        original = self.storage.events.append

        def append(**arguments):
            return original(**(arguments if source is None else arguments | {"source": source}))

        with patch.object(self.storage.events, "append", side_effect=append):
            job = self.runtime_service.create_job(
                job_type=SEQUENTIAL_AGENT_RUN_JOB_TYPE, payload=payload, actor_id="fixture"
            )
            run = self.runtime_service.create_run(job_id=job.id, actor_id="fixture")
        return job, run

    def test_read_after_write_detects_duplicate_and_rollback_restores_capture(self):
        self.arrange()
        with self.assertRaisesRegex(RuntimeError, "fixture rollback"), self.storage.transaction():
            self.assertEqual(
                self.storage.agent_run_policy.read_captured(run_id=self.run.id),
                self.captured,
            )
            self.storage.events.append(
                event_type=RUN_CREATED_EVENT_TYPE,
                actor_id="fixture",
                source=RUNTIME_EVENT_SOURCE,
                payload={"run_id": self.run.id, "job_id": self.job.id, "state": "queued"},
            )
            with self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_not_unique"):
                self.storage.agent_run_policy.read_captured(run_id=self.run.id)
            raise RuntimeError("fixture rollback")
        with self.storage.read_snapshot():
            self.assertEqual(
                self.storage.agent_run_policy.read_captured(run_id=self.run.id),
                self.captured,
            )

    def test_canonical_capture_survives_current_policy_change_and_fresh_read(self):
        self.arrange()
        with self.storage.transaction() as scope:
            current = self.storage.agent_run_policy.replace_policy(
                expected_revision=self.captured.revision, policy=AgentRunPolicy(4), scope=scope
            )
            self.assertEqual(
                self.storage.agent_run_policy.read_captured(
                    run_id=self.run.id, require_capture=True
                ),
                self.captured,
            )
            self.assertNotEqual(current, self.captured)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.agent_run_policy.read_captured(run_id=self.run.id, require_capture=True),
                self.captured,
            )
            self.assertEqual(reader.agent_run_policy.inspect(), current)

    def test_uncaptured_history_cannot_supply_a_live_budget(self):
        self.arrange()
        _, run = self.create(None)
        with self.storage.read_snapshot():
            self.assertEqual(
                self.storage.agent_run_policy.read_captured(run_id=run.id),
                AgentRunPolicySnapshot(None, AgentRunPolicy(33)),
            )
            with self.assertRaisesRegex(AgentRunPolicyCaptureError, "capture_missing"):
                self.storage.agent_run_policy.read_captured(run_id=run.id, require_capture=True)

    def test_invalid_capture_cannot_fall_back_to_defaults(self):
        self.arrange()
        for capture in (
            {},
            {"revision": None, "policy": {"maximum_model_rounds": True}},
            {"revision": False, "policy": {"maximum_model_rounds": 50}},
            {"revision": None, "policy": {"maximum_model_rounds": 50}, "extra": 1},
        ):
            with self.subTest(capture=capture):
                _, run = self.create(capture)
                with self.storage.read_snapshot(), self.assertRaises(ValueError):
                    self.storage.agent_run_policy.read_captured(run_id=run.id)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleCaptureTests(SelectedCaptureContract, unittest.TestCase):
    dialect = "oracle"

    def setUp(self):
        from tests.support.substrate.oracle_identity import initialize_fixture
        from tests.support.substrate.oracle_policy import OraclePolicyFixtureProvider

        self.native = initialize_fixture(self)
        self.provider = OraclePolicyFixtureProvider(self.native)

    def reopen(self):
        from tests.support.substrate.oracle_policy import OraclePolicyFixtureProvider

        return OraclePolicyFixtureProvider(self.native)


class SQLiteCaptureTests(SelectedCaptureContract, unittest.TestCase):
    dialect = "sqlite"
    setUp = storage_fixture.SQLiteJournalTests.setUp
    reopen = storage_fixture.SQLiteJournalTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCaptureTests(SelectedCaptureContract, unittest.TestCase):
    dialect = "postgresql"
    setUp = storage_fixture.PostgreSQLJournalTests.setUp
    reopen = storage_fixture.PostgreSQLJournalTests.reopen

    def test_selected_canonical_capture_never_opens_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")):
            self.test_canonical_capture_survives_current_policy_change_and_fresh_read()

    def test_actual_root_queries_use_existing_identity_indexes(self):
        self.arrange()
        connection = self.storage._connection
        observed = []
        execute = connection.execute

        def record_query(statement, arguments=None):
            if statement.startswith("WITH captured_run AS"):
                observed.append((statement, arguments))
            return execute(statement, arguments)

        with self.storage.read_snapshot():
            owner = self.storage.agent_run_policy
            with patch.object(connection, "execute", side_effect=record_query):
                self.assertEqual(
                    owner.read_captured(run_id=self.run.id, require_capture=True), self.captured
                )
            connection.execute("SET LOCAL enable_seqscan=off")
            self.assertEqual(len(observed), 1)
            statement, arguments = observed[0]
            row = connection.execute("EXPLAIN (FORMAT JSON) " + statement, arguments).fetchone()
            nodes = [row["QUERY PLAN"][0]["Plan"]]
            conditions = {}
            while nodes:
                node = nodes.pop()
                nodes.extend(node.get("Plans", ()))
                if "Index Name" in node:
                    conditions[node["Index Name"]] = node.get("Index Cond", "")
            # Migration 0039 adds equivalent, string-only correlation indexes.
            for key, original in (
                ("run_id", "events_runtime_run_lineage"),
                ("job_id", "computer_quarantine_job_event"),
            ):
                with self.subTest(key=key):
                    self.assertTrue(
                        any(
                            f"'{key}'" in cond and "event_type" in cond
                            for name, cond in conditions.items()
                            if name in (original, f"events_correlation_{key}")
                        ),
                        sorted(conditions),
                    )


class NativeCaptureContract(SelectedCaptureContract):
    pass


class MySQLCaptureTests(NativeCaptureContract, MySQLRestoreFixture):
    dialect = "mysql"

    def setUp(self):
        super().setUp()
        self.provider = self.reopen()

    def reopen(self):
        return MySQLRestoreFixture.provider(self)


class SQLServerCaptureTests(NativeCaptureContract, SQLServerRestoreFixture):
    dialect = "sqlserver"

    def setUp(self):
        super().setUp()
        self.provider = self.reopen()

    def reopen(self):
        return SQLServerRestoreFixture.provider(self)
