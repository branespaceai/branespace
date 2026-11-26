"""One native model-start rowset keeps every policy/root/prefix witness."""

import os
import unittest
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.extensions.runtime import RUN_CREATED_EVENT_TYPE, RUNTIME_EVENT_SOURCE
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicy
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyCaptureError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_model import SelectedModelFixture
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ModelStartRowsContract(SelectedModelFixture):
    setup_worker = SelectedModelFixture.setup_model

    def parents(self, session):
        return (
            session.runtime.get_job(self.claim.job.id),
            session.runtime.get_run(self.claim.run.id),
            session.sequential_delegations.get(self.claim.delegation.delegation_id),
        )

    def adapter(self, session):
        return import_module(type(session).__module__)._MODEL_CLAIM_INPUTS.model_start_rows

    def mutate(self, session, statement, parameters):
        if self.dialect in ("sqlite", "postgresql"):
            cursor = session._connection.execute(statement, parameters)
            try:
                return cursor.rowcount
            finally:
                cursor.close()
        return import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
            session._connection,
            statement,
            parameters,
        )

    def bind(self, name):
        return ":" + name if self.dialect in ("sqlite", "oracle") else "%(" + name + ")s"

    def table(self, name):
        return "[__core__].[" + name + "]" if self.dialect == "sqlserver" else name

    def test_empty_and_completed_prefix_match_original_readers_in_one_data_statement(self):
        self.arrange(maximum=50)
        for expected_count in (0, 1):
            if expected_count:
                self.invoke()
            with self.storage.write("fixture_model_start_rows") as phase:
                session, meter = (
                    phase.session,
                    PortableDriverCalls(root=Path(__file__).resolve().parents[5]),
                )
                parents, adapter = self.parents(session), self.adapter(session)
                expected = (
                    session.runtime.list_moves_for_run(self.claim.run.id),
                    session.agent_run_policy.read_captured(
                        run_id=self.claim.run.id, require_capture=True
                    ),
                    session.agent_run_policy.inspect(),
                )
                self.assertTrue(adapter.eligible(session))
                with meter.enabled(), meter.measure("model_start_rows"):
                    actual = adapter.read(session, parents)
                self.assertEqual(actual, expected)
                self.assertEqual(len(actual[0]), expected_count)
            report = meter.report()
            self.assertTrue(report["valid"])
            data = [
                call
                for call in report["calls"]
                if call["method"] == "execute"
                and not call["driver_internal"]
                and any(
                    "currentness/parents.py:" in site and ":_read" in site for site in call["sites"]
                )
            ]
            self.assertEqual(len(data), 1)

    def test_new_policy_is_current_while_capture_stays_bound_to_original_roots(self):
        self.arrange(maximum=50)
        self.policy(4)
        with self.storage.write("fixture_policy_after_change") as phase:
            moves, captured, current = self.adapter(phase.session).read(
                phase.session,
                self.parents(phase.session),
            )
            self.assertEqual(moves, ())
            self.assertEqual(captured.policy, AgentRunPolicy(50))
            self.assertEqual(current.policy, AgentRunPolicy(4))
            self.assertNotEqual(current.revision, captured.revision)

    def test_duplicate_run_root_is_rejected_and_rollback_restores_original(self):
        self.arrange(maximum=50)
        with (
            self.assertRaisesRegex(RuntimeError, "discard duplicate root"),
            self.storage.write("fixture_duplicate_root") as phase,
        ):
            session, parents = phase.session, self.parents(phase.session)
            session.events.append_in_current_transaction(
                scope=phase.scope,
                event_type=RUN_CREATED_EVENT_TYPE,
                source=RUNTIME_EVENT_SOURCE,
                actor_id="fixture",
                payload={
                    "run_id": self.claim.run.id,
                    "job_id": self.claim.job.id,
                    "state": "queued",
                },
            )
            with self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_not_unique"):
                self.adapter(session).read(session, parents)
            raise RuntimeError("discard duplicate root")
        with self.storage.write("fixture_root_rollback") as phase:
            self.assertEqual(
                self.adapter(phase.session)
                .read(
                    phase.session,
                    self.parents(phase.session),
                )[1]
                .policy,
                AgentRunPolicy(50),
            )

    def test_prefix_overflow_keeps_distant_extra_move_and_foreign_parent_rejects(self):
        self.arrange(maximum=50)
        with (
            self.assertRaisesRegex(RuntimeError, "discard prefix overflow"),
            self.storage.write("fixture_prefix_overflow") as phase,
        ):
            session, parents = phase.session, self.parents(phase.session)
            adapter = self.adapter(session)
            with self.assertRaises(TransactionScopeError):
                adapter.read(
                    session, (parents[0], replace(parents[1], job_id=str(uuid4())), parents[2])
                )
            prefix = session.sequential_delegations.get_move_prefix(self.claim.run.id)
            self.assertEqual(prefix.move_count, 0)
            move = session.runtime.create_move(
                run_id=self.claim.run.id, move_type="fixture.extra", payload={}
            )
            # Corrupt derived ownership only within this rollback-only fixture.
            # The native immutable-Move trigger must stay enabled; remove the
            # prefix owner before changing identity, then restore its stale head.
            self.mutate(
                session,
                "DELETE FROM "
                + self.table("agent_run_sequential_move_prefixes")
                + " WHERE run_id="
                + self.bind("run"),
                {"run": self.claim.run.id},
            )
            self.mutate(
                session,
                "UPDATE "
                + self.table("moves")
                + " SET sequence=9000 WHERE id="
                + self.bind("move"),
                {"move": move.id},
            )
            self.mutate(
                session,
                "INSERT INTO "
                + self.table("agent_run_sequential_move_prefixes")
                + " (delegation_id,run_id,move_count,last_move_id,last_move_state) VALUES ("
                + self.bind("delegation")
                + ","
                + self.bind("run")
                + ",0,NULL,NULL)",
                {"delegation": prefix.delegation_id, "run": prefix.run_id},
            )
            with self.assertRaisesRegex(TransactionScopeError, "prefix contradicts"):
                adapter.read(session, parents)
            raise RuntimeError("discard prefix overflow")
        with self.storage.write("fixture_prefix_rollback") as phase:
            self.assertEqual(
                self.adapter(phase.session).read(
                    phase.session,
                    self.parents(phase.session),
                )[0],
                (),
            )

    def test_missing_current_policy_projection_is_rejected(self):
        self.arrange(maximum=50)
        with (
            self.assertRaisesRegex(RuntimeError, "discard policy projection"),
            self.storage.write("fixture_policy_projection") as phase,
        ):
            session, parents = phase.session, self.parents(phase.session)
            adapter = self.adapter(session)
            original = session.agent_run_policy.inspect()
            self.assertEqual(original.policy, AgentRunPolicy(50))
            coordinate = {
                "scope_type": "capability_policy",
                "scope_id": "agent.run",
                "key": "execution.v1",
            }
            if self.dialect in ("sqlite", "postgresql"):
                predicate = " AND ".join(name + "=" + self.bind(name) for name in coordinate)
                parameters = coordinate
            else:
                predicate = "coordinate_key=" + self.bind("coordinate")
                parameters = {"coordinate": adapter.settings._key(tuple(coordinate.values()))}
            self.assertEqual(
                self.mutate(
                    session,
                    "DELETE FROM " + self.table("settings") + " WHERE " + predicate,
                    parameters,
                ),
                1,
            )
            with self.assertRaisesRegex(ValueError, "canonical_setting_projection_unavailable"):
                session.agent_run_policy.inspect()
            with self.assertRaisesRegex(ValueError, "canonical_setting_projection_unavailable"):
                adapter.read(session, parents)
            raise RuntimeError("discard policy projection")
        with self.storage.write("fixture_policy_projection_rollback") as phase:
            session = phase.session
            self.assertEqual(session.agent_run_policy.inspect(), original)
            self.assertEqual(
                self.adapter(session).read(session, self.parents(session))[2], original
            )

    def test_substituted_policy_reader_or_nested_settings_keeps_ordinary_dispatch(self):
        self.arrange(maximum=50)
        with self.storage.write("fixture_policy_dispatch") as phase:
            session, adapter = phase.session, self.adapter(phase.session)
            self.assertTrue(adapter.eligible(session))
            for name in ("inspect", "read_captured"):
                with patch.object(
                    session.agent_run_policy, name, wraps=getattr(session.agent_run_policy, name)
                ):
                    self.assertFalse(adapter.eligible(session))
            with patch.object(
                adapter.settings,
                "setting_from_row" if self.dialect == "sqlite" else "_setting",
                wraps=adapter.decode_setting,
            ):
                self.assertFalse(adapter.eligible(session))
            self.assertTrue(adapter.eligible(session))


class SQLiteModelStartRowsTests(ModelStartRowsContract, unittest.TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.setup_model(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLModelStartRowsTests(ModelStartRowsContract, unittest.TestCase):
    dialect = "postgresql"

    def setUp(self):
        self.setup_model(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class MySQLModelStartRowsTests(_NativeFactsFixture, ModelStartRowsContract, MySQLRestoreFixture):
    dialect = "mysql"
    fixture_type = MySQLRestoreFixture


class OracleModelStartRowsTests(_NativeFactsFixture, ModelStartRowsContract, OracleRestoreFixture):
    dialect = "oracle"
    fixture_type = OracleRestoreFixture


class SQLServerModelStartRowsTests(
    _NativeFactsFixture, ModelStartRowsContract, SQLServerRestoreFixture
):
    dialect = "sqlserver"
    fixture_type = SQLServerRestoreFixture
