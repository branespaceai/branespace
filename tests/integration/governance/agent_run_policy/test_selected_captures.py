"""Immutable captured model budgets through selected policy-store composition."""

import json
import os
import unittest
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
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
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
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

    def test_captured_policy_uses_one_bounded_data_query(self):
        self.arrange()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with self.storage.read_snapshot(), meter.enabled(), meter.measure("captured_policy"):
            self.assertEqual(
                self.storage.agent_run_policy.read_captured(
                    run_id=self.run.id, require_capture=True
                ),
                self.captured,
            )
        report = meter.report()
        self.assertTrue(report["valid"])
        calls = [
            call
            for call in report["calls"]
            if call["method"] == "execute" and not call["driver_internal"]
        ]
        data = [
            call
            for call in calls
            if any("graph_sets/run_policy.py:" in site for site in call["sites"])
        ]
        self.assertEqual(len(data), 1)
        # Ordinary snapshots retain their native lifetime checks. These are
        # counted separately; one data query is not one total driver call.
        guards = {"sqlite": 0, "postgresql": 2, "mysql": 0, "oracle": 1, "sqlserver": 1}[
            self.dialect
        ]
        self.assertEqual(len(calls) - len(data), guards)

    def test_exact_root_correlations_exclude_nearby_or_non_string_identities(self):
        self.arrange()
        with self.storage.transaction():
            for kind, field, identity in (
                (JOB_CREATED_EVENT_TYPE, "job_id", self.job.id),
                (RUN_CREATED_EVENT_TYPE, "run_id", self.run.id),
            ):
                for other in (
                    identity + " ",
                    identity.upper(),
                    [identity],
                    {"id": identity},
                    True,
                    7,
                ):
                    self.storage.events.append(
                        event_type=kind,
                        actor_id="fixture",
                        source=RUNTIME_EVENT_SOURCE,
                        payload={field: other},
                    )
            self.assertEqual(
                self.storage.agent_run_policy.read_captured(run_id=self.run.id),
                self.captured,
            )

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

    def test_missing_and_foreign_canonical_roots_cannot_supply_budget(self):
        self.arrange()
        with (
            self.storage.read_snapshot(),
            self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_missing"),
        ):
            self.storage.agent_run_policy.read_captured(run_id="missing", require_capture=True)
        _, run = self.create(self.captured.value(), source="fixture.foreign")
        with (
            self.storage.read_snapshot(),
            self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_source_invalid"),
        ):
            self.storage.agent_run_policy.read_captured(run_id=run.id, require_capture=True)

    def test_duplicate_canonical_root_is_ambiguous_even_when_bytes_match(self):
        self.arrange()
        event = next(
            item
            for item in self.storage.events.list_events()
            if item.event_type == JOB_CREATED_EVENT_TYPE
        )
        with self.storage.transaction():
            self.storage.events.append(
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
            )
        with (
            self.storage.read_snapshot(),
            self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_not_unique"),
        ):
            self.storage.agent_run_policy.read_captured(run_id=self.run.id, require_capture=True)

    def test_job_projection_cannot_rewrite_captured_canonical_budget(self):
        self.arrange()
        self.corrupt_job_projection()
        with (
            self.storage.read_snapshot(),
            self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_inconsistent"),
        ):
            self.storage.agent_run_policy.read_captured(run_id=self.run.id, require_capture=True)

    def test_boolean_projection_cannot_masquerade_as_numeric_capture(self):
        self.arrange()
        self.job, self.run = self.create(AgentRunPolicySnapshot(None, AgentRunPolicy(1)).value())
        self.corrupt_job_projection(maximum_model_rounds=True)
        with (
            self.storage.read_snapshot(),
            self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_inconsistent"),
        ):
            self.storage.agent_run_policy.read_captured(run_id=self.run.id, require_capture=True)

    def test_selected_store_requires_explicit_snapshot_or_writer(self):
        self.arrange()
        with self.assertRaisesRegex(ValueError, "snapshot_required"):
            self.storage.agent_run_policy.read_captured(run_id=self.run.id, require_capture=True)

    def test_invalid_capture_lookup_arguments_do_not_admit_truthy_flags(self):
        self.arrange()
        for run_id, required in (("", True), (1, True), (self.run.id, 1)):
            with (
                self.subTest(run_id=run_id, required=required),
                self.storage.read_snapshot(),
                self.assertRaises(AgentRunPolicyCaptureError),
            ):
                self.storage.agent_run_policy.read_captured(run_id=run_id, require_capture=required)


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

    def corrupt_job_projection(self, *, maximum_model_rounds=99):
        from branespace.kernel.domain.substrate.json_values import to_json_compatible

        value = to_json_compatible(self.job.payload)
        value["agent_run_policy"]["policy"]["maximum_model_rounds"] = maximum_model_rounds
        with self.storage.transaction(), self.storage._connection.cursor() as cursor:
            cursor.execute(
                "UPDATE jobs SET payload_json=:value WHERE id=:id",
                value=json.dumps(value),
                id=self.job.id,
            )


class SQLiteCaptureTests(SelectedCaptureContract, unittest.TestCase):
    dialect = "sqlite"
    setUp = storage_fixture.SQLiteJournalTests.setUp
    reopen = storage_fixture.SQLiteJournalTests.reopen

    def test_joined_root_query_uses_existing_identity_indexes(self):
        from branespace.data_layer.common.agent_custody.graph_sets import run_policy

        self.arrange()
        with self.storage.read_snapshot():
            with patch.object(run_policy, "_rows", wraps=run_policy._rows) as read:
                self.assertEqual(
                    self.storage.agent_run_policy.read_captured(run_id=self.run.id),
                    self.captured,
                )
            self.assertEqual(read.call_count, 1)
            _, statement, parameters, _ = read.call_args.args
            plan = self.storage._connection.execute(
                "EXPLAIN QUERY PLAN " + statement,
                parameters,
            ).fetchall()
            detail = "\n".join(row[3] for row in plan)
            for index in ("events_run_identity_idx", "events_job_identity_idx"):
                self.assertIn(index, detail)

    def corrupt_job_projection(self, *, maximum_model_rounds=99):
        with self.storage.transaction():
            self.storage._connection.execute(
                "UPDATE jobs SET payload_json=json_set(payload_json, "
                "'$.agent_run_policy.policy.maximum_model_rounds', json(?)) WHERE id=?",
                (json.dumps(maximum_model_rounds), self.job.id),
            )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCaptureTests(SelectedCaptureContract, unittest.TestCase):
    dialect = "postgresql"
    setUp = storage_fixture.PostgreSQLJournalTests.setUp
    reopen = storage_fixture.PostgreSQLJournalTests.reopen

    def corrupt_job_projection(self, *, maximum_model_rounds=99):
        with self.storage.transaction():
            self.storage._connection.execute(
                "UPDATE jobs SET payload_json=jsonb_set(payload_json::jsonb, "
                "'{agent_run_policy,policy,maximum_model_rounds}', %s::jsonb)::text WHERE id=%s",
                (json.dumps(maximum_model_rounds), self.job.id),
            )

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
            rows = connection.execute("EXPLAIN (FORMAT JSON) " + statement, arguments).fetchall()
            for expected in ("events_runtime_run_lineage", "computer_quarantine_job_event"):
                with self.subTest(index=expected):
                    self.assertIn(expected, json.dumps(rows))


class NativeCaptureContract(SelectedCaptureContract):
    def corrupt_job_projection(self, *, maximum_model_rounds=99):
        from branespace.kernel.domain.substrate.json_values import to_json_compatible

        payload = to_json_compatible(self.job.payload)
        payload["agent_run_policy"]["policy"]["maximum_model_rounds"] = maximum_model_rounds
        native = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
        with self.storage.transaction():
            native.execute(
                self.storage._connection,
                "UPDATE jobs SET payload_json=%(payload)s WHERE id=%(id)s",
                {"payload": json.dumps(payload), "id": self.job.id},
            )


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
