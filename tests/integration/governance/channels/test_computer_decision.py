"""Phone control through the real worker, original computer CAS and T1 fence."""

import os
import re
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_remote_turn,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.governance.channels import test_run_start as startup


class RemoteComputerDecisionTests(unittest.TestCase):
    selected_fixture = startup.SQLiteSelectedRemoteTurnTests

    def exercise(self, decision, *, revoke=False, lose_decision_ack=False):
        setup = self.selected_fixture()
        self.addCleanup(setup.doCleanups)
        source = startup.worker_fixture.WORKER_SOURCE.replace(
            "    transcript = None",
            """    transcript = None
    computer = context.execute_bound_computer(request={
        "schema_version": 1, "executable": "/bin/printf", "arguments": ["%s", "fixture"],
        "cwd": context.computer_plan["approved_cwd"]})
    if computer["response"]["outcome"] != "cancelled":
        raise RuntimeError("unexpected synthetic computer result")""",
        )
        with patch.object(startup.worker_fixture, "WORKER_SOURCE", source):
            setup.setUp()
        remote, _, owner = setup.prepare_channel_run()
        f = SimpleNamespace(h=setup.source, transport=setup.transport)
        provider = setup.provider
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        f.h.set_response(startup.worker_fixture.FINAL)
        texts = []
        active_sessions, acknowledged_decisions = [], []
        open_session = type(provider).session
        with provider.session(readonly=True) as session:
            approval_store = type(session.sequential_computer_approvals)
        compare = approval_store.compare_and_set

        def decide(store, **values):
            result = compare(store, **values)
            if result.state.value == "approved":
                acknowledged_decisions.append(store)
            return result

        @contextmanager
        def tracked_session(owner, **values):
            with open_session(owner, **values) as session:
                active_sessions.append(session)
                try:
                    yield session
                finally:
                    active_sessions.remove(session)
            if (
                lose_decision_ack
                and session.sequential_computer_approvals in acknowledged_decisions
            ):
                raise TransactionCommitOutcomeUnknownError(
                    "fixture lost phone decision acknowledgement"
                )

        def send(*, source_event_id, purpose, text):
            self.assertEqual(active_sessions, [])
            texts.append(text)
            with (
                _channel_records(provider, readonly=False) as (
                    authority,
                    tx,
                ),
                tx.transaction() as scope,
            ):
                intent = authority.begin_delivery(
                    f.transport.binding.route_id,
                    expected_revision=f.transport.binding.revision,
                    source_event_id=source_event_id,
                    purpose=purpose,
                    chunk=0,
                    content=text,
                    scope=scope,
                )
            with (
                _channel_records(provider, readonly=False) as (
                    authority,
                    tx,
                ),
                tx.transaction() as scope,
            ):
                return authority.finish_delivery(
                    intent.delivery.delivery_id,
                    state="accepted",
                    scope=scope,
                )

        delivered = remote.controls.approvals.delivered

        def received(action):
            self.assertEqual(active_sessions, [])
            delivered(action)
            self.assertFalse(f.h.computer_calls.exists())
            code = re.search(r"/approve ([A-Z2-9]{8})", texts[-1]).group(1)
            message = ChannelIncomingText(
                str(uuid4()),
                "account-a",
                "chat-a",
                "participant-a",
                "incoming",
                datetime.now(UTC).isoformat(),
                f"/{decision} {code}",
            )
            self.assertTrue(remote.controls.receive_decision(message))
            if revoke:
                with (
                    _channel_records(provider, readonly=False) as (
                        authority,
                        tx,
                    ),
                    tx.transaction() as scope,
                ):
                    authority.transition_route(
                        f.transport.binding.route_id,
                        expected_revision=f.transport.binding.revision,
                        state="revoked",
                        actor_id="local.node.operator",
                        scope=scope,
                    )

        gates = ComputerExecutionProcessGates()
        with (
            patch.object(type(provider), "session", tracked_session),
            patch.object(approval_store, "compare_and_set", decide),
            patch.object(f.transport, "send", side_effect=send),
            patch.object(remote.controls.approvals, "delivered", side_effect=received),
        ):
            terminal = execute_function_tool_remote_turn(
                result.custody, computer_process_gates=gates
            )
        self.assertIn("/bin/printf", texts[0])
        self.assertEqual(active_sessions, [])
        if lose_decision_ack:
            self.assertEqual(len(acknowledged_decisions), 1)
        return f, terminal

    def test_phone_approval_consumes_original_computer_approval_once(self):
        f, terminal = self.exercise("approve")
        self.assertEqual(terminal.state.value, "completed")
        self.assertEqual(f.h.computer_calls.read_text(), "computer.execute called\n")

    def test_phone_denial_prevents_computer_effect(self):
        f, terminal = self.exercise("deny")
        self.assertNotEqual(terminal.state.value, "completed")
        self.assertFalse(f.h.computer_calls.exists())

    def test_route_revoked_after_phone_reply_prevents_computer_effect(self):
        f, terminal = self.exercise("approve", revoke=True)
        self.assertNotEqual(terminal.state.value, "completed")
        self.assertFalse(f.h.computer_calls.exists())

    def test_lost_phone_decision_acknowledgement_never_dispatches(self):
        f, terminal = self.exercise("approve", lose_decision_ack=True)
        self.assertEqual(terminal.state.value, "outcome_unknown")
        self.assertFalse(f.h.computer_calls.exists())


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRemoteComputerDecisionTests(RemoteComputerDecisionTests):
    selected_fixture = startup.PostgreSQLSelectedRemoteTurnTests


class _NativeRemoteFixture:
    def selected_fixture(self):
        from tests.integration.agents.function_tools.storage.test_currentness_facts import (
            _NativeFactsFixture,
        )
        from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
        from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
        from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture

        native = {
            "mysql": MySQLRestoreFixture,
            "oracle": OracleRestoreFixture,
            "sqlserver": SQLServerRestoreFixture,
        }[self.engine]

        class Fixture(_NativeFactsFixture, startup.SelectedRemoteTurnContract, unittest.TestCase):
            fixture_type = native

            def setUp(self):
                startup.setup_context_worker(
                    self, self.setup_selected_fixture.__func__, expand_tool_result=False
                )

        return Fixture()


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"), "disposable MySQL required")
class MySQLRemoteComputerDecisionTests(_NativeRemoteFixture, RemoteComputerDecisionTests):
    engine = "mysql"


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"), "disposable Oracle required")
class OracleRemoteComputerDecisionTests(_NativeRemoteFixture, RemoteComputerDecisionTests):
    engine = "oracle"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE"), "disposable SQL Server required"
)
class SQLServerRemoteComputerDecisionTests(_NativeRemoteFixture, RemoteComputerDecisionTests):
    engine = "sqlserver"
