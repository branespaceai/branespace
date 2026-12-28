"""Closed selected Run facts retain canonical guards and release native custody."""

import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.ports.tools.currentness import FunctionToolCurrentnessRequest
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.authority_contracts.invocation_rows import (
    InvocationRowsContract,
)
from tests.integration.agents.function_tools.authority_contracts.retained_facts import (
    RetainedCurrentnessChecks,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class CurrentnessFactsContract(
    RetainedCurrentnessChecks, InvocationRowsContract, SelectedWorkerFixture
):
    def request_facts(self):
        self.arrange()
        self.execute()
        with self.storage.read("fixture_currentness_request") as phase:
            session = phase.session
            turn = session.function_tool_turns.for_run(
                job_id=self.claim.job.id,
                run_id=self.claim.run.id,
            ).turn
            identity = session.local_identity.read()
            cursor = session.preparation_changes.read().cursor
            moves = session.runtime.list_moves_for_run(self.claim.run.id)
        model_scope = self.admission.model_scope
        grant = ScopedPermissionGrant(
            self.identity.agent_provider_plugin_id,
            "model.infer",
            RiskClass.HIGH,
            model_scope.schema_id,
            model_scope.digest,
        )
        return FunctionToolCurrentnessRequest(
            acquisition_id=str(uuid4()),
            history=self.history,
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            delegation_id=self.claim.delegation.delegation_id,
            expected_profile=self.profile.record,
            expected_turn=turn,
            expected_principal=PrincipalScope(identity.principal_id, identity.private_space_id),
            expected_moves=moves,
            model_policy=self.prepared.model_policy,
            model_round_ordinal=1,
            grants=(grant,),
            profile_cursor=cursor,
            profile_dependencies=frozenset({("profile", self.profile.record.preset_id)}),
            runtime_cursor=cursor,
        )

    def test_private_turn_join_reuses_only_its_original_native_acquisition(self):
        from branespace.data_layer.common.agent_custody.currentness.turns import acquire_turns
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        request = self.request_facts()
        with self.storage.read("fixture_private_turn_join") as phase:
            session, expected = phase.session, request.expected_turn
            personal = session.personal_turns
            original = personal.list_for_conversation(
                conversation_id=expected.conversation_id,
                after_sequence=expected.accepted_event_sequence - 1,
                limit=1,
                principal_scope=request.expected_principal,
                allowed_profiles=(expected.execution_profile,),
            )
            with patch.object(personal, "_read", side_effect=AssertionError("duplicate turn read")):
                turn, private = acquire_turns(session, request)
            self.assertEqual(private, original[0])
            self.assertEqual(private, turn.turn)
            self.assertIsNot(private, turn.turn)
            with (
                patch.object(personal, "_transactions", object()),
                self.assertRaises(TransactionScopeError),
            ):
                acquire_turns(session, request)
            foreign = str(uuid4())
            with (
                patch.object(personal, "_conversation_rows", return_value=({"turn_id": foreign},)),
                patch.object(personal, "_read", wraps=personal._read) as fallback,
                self.assertRaises(ValueError),
            ):
                acquire_turns(session, request)
            self.assertEqual(fallback.call_args.args[0], foreign)

    def test_foreign_principal_does_not_release_private_facts(self):
        request = self.request_facts()
        foreign = replace(request, expected_principal=PrincipalScope(str(uuid4()), str(uuid4())))
        with self.assertRaises(ValueError):
            self.provider.function_tool_currentness_facts(foreign)

    def invocation_request(self):
        from branespace.kernel.ports.tools.currentness import (
            FunctionToolInvocationCurrentnessRequest,
        )

        turn = self.outer._turn
        return FunctionToolInvocationCurrentnessRequest(
            self.history,
            self.claim.job.id,
            self.claim.run.id,
            self.claim.delegation.delegation_id,
            turn.turn_id,
            turn.conversation_id,
            turn.accepted_event_sequence,
            turn.execution_profile,
        )


class SQLiteCurrentnessFactsTests(CurrentnessFactsContract, unittest.TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCurrentnessFactsTests(CurrentnessFactsContract, unittest.TestCase):
    dialect = "postgresql"

    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_cold_clock_and_turn_creation_can_be_read_together(self):
        from branespace.data_layer.common.agent_custody.turns.graph import (
            MAXIMUM_GRAPH_ROWS,
            decode_turn_graph,
            turn_graph_parts,
        )
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.postgresql.transactions.change_tracking import (
            decode_revision,
            revision_query_parts,
        )

        turn_id = self.request_facts().expected_turn.turn_id
        parts = (turn_graph_parts(dialect=self.dialect, turn_id=turn_id), revision_query_parts())
        sql, params = statement(
            parts,
            dialect=self.dialect,
            maximum_rows=MAXIMUM_GRAPH_ROWS + 1,
            independent_owners=True,
        )
        with (
            self.storage.read("fixture_turn_and_clock") as phase,
            phase.session._connection.execute(sql, params) as cursor,
        ):
            rows = cursor.fetchall()
        clock_rows = [row for row in rows if row["record_role"] == "committed_change"]
        self.assertGreaterEqual(decode_revision(clock_rows), 0)
        graph = decode_turn_graph(rows, dialect=self.dialect)
        self.assertEqual(graph.brane.id, turn_id)
        self.assertEqual(graph.brane_event.id, graph.brane.source_event_id)


class _NativeFactsFixture:
    def setUp(self):
        self.setup_worker(type(self).setup_selected_fixture)

    def setup_selected_fixture(self):
        from tests.integration.agents.function_tool_preparation.storage.fixture import arrange

        self.native_facts = self.fixture_type()
        self.addCleanup(self.native_facts.doCleanups)
        self.native_facts.setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        self.provider = self.reopen()
        arrange(self)

    def reopen(self):
        return self.native_facts.provider()


class MySQLCurrentnessFactsTests(
    _NativeFactsFixture, CurrentnessFactsContract, MySQLRestoreFixture
):
    dialect = "mysql"
    fixture_type = MySQLRestoreFixture


class OracleCurrentnessFactsTests(
    _NativeFactsFixture, CurrentnessFactsContract, OracleRestoreFixture
):
    dialect = "oracle"
    fixture_type = OracleRestoreFixture

    def test_model_release_observes_revocation_with_separate_native_reads(self):
        from branespace.data_layer.common.agent_custody.currentness import read

        request = self.request_facts()
        with patch.object(
            read, "_closed_model_facts", side_effect=AssertionError("combined Oracle query")
        ):
            first = self.provider.function_tool_currentness_facts(request)
            self.revoke_model()
            current = self.provider.function_tool_currentness_facts(request)
        self.assertEqual(first.grants[0].record.status.value, "active")
        self.assertEqual(current.grants[0].record.status.value, "revoked")
        self.assertGreater(current.grants[0].event_revision, first.grants[0].event_revision)
        self.assertEqual((current.job, current.run), (first.job, first.run))


class SQLServerCurrentnessFactsTests(
    _NativeFactsFixture,
    CurrentnessFactsContract,
    SQLServerRestoreFixture,
):
    dialect = "sqlserver"
    fixture_type = SQLServerRestoreFixture
