"""One native model-start rowset keeps every policy/root/prefix witness."""

import os
import unittest
from contextlib import closing
from importlib import import_module

from branespace.kernel.domain.extensions.runtime import RUN_CREATED_EVENT_TYPE, RUNTIME_EVENT_SOURCE
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicy
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyCaptureError
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_model import SelectedModelFixture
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

    def _read_rows(self, session):
        return self.adapter(session).read(session, self.parents(session))

    def mutate(self, session, statement, parameters):
        if self.dialect in ("sqlite", "postgresql"):
            with closing(session._connection.execute(statement, parameters)) as cursor:
                return cursor.rowcount
        return import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
            session._connection,
            statement,
            parameters,
        )

    def bind(self, name):
        return ":" + name if self.dialect in ("sqlite", "oracle") else "%(" + name + ")s"

    def table(self, name):
        return "[__core__].[" + name + "]" if self.dialect == "sqlserver" else name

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
            self.assertEqual(self._read_rows(phase.session)[1].policy, AgentRunPolicy(50))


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
