"""Actual selected OAuth worker intake, approval, model/tool callbacks and completion."""

import json
import os
import unittest
from unittest.mock import patch

from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
)
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import TOKEN
from tests.integration.agents.function_tools.remote_storage.oauth_worker_fixture import (
    OAuthWorkerFixture,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.support.extensions.mcp_gateway import reply


class OAuthLaunchContract(OAuthWorkerFixture):
    def test_public_oauth_turn_completes_worker_and_selected_durable_run(self):
        with self.ready_profile():
            result, seen = self.launch_oauth()
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(len(seen), 1)
            requests = self.model_fixture.requests()
            self.assertEqual(len(requests), 2)
            self.assertEqual(
                requests[-1]["tool_exchange"][-1]["text_content"], "private OAuth worker result"
            )
            self.assertNotIn(TOKEN, repr(requests))
            run, moves, records = self.read_run(result)
            self.assertIs(run.state, RunState.COMPLETED)
            self.assertEqual([m.state for m in moves], [MoveState.COMPLETED] * 3)
            (record,) = records
            self.assertEqual(record.settlement["settlement"], "succeeded")
            self.check_use()
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                facts = repr(reader.events.list_events())
                self.assertNotIn(TOKEN, facts)
                self.assertNotIn("private OAuth worker result", facts)
            self.assertEqual(
                self.sessions.get_turn(
                    session_id=self.turn.conversation_id, turn_id=self.turn.turn_id
                ).state,
                "completed",
            )

    def assert_unreplayed(self, result, seen):
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.model_fixture.requests()), 1)
        before = self.read_run(result)
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(self.launch_custody)
        self.assertEqual(self.read_run(result), before)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.model_fixture.requests()), 1)

    def test_denial_completes_without_secret_release_or_tool_dispatch(self):
        with self.ready_profile(), patch.object(self.vault, "read_secret") as secret:
            result, seen = self.launch_oauth(approve=False)
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(seen, [])
            secret.assert_not_called()
            requests = self.model_fixture.requests()
            self.assertEqual(len(requests), 2)
            self.assertEqual(
                requests[-1]["tool_exchange"][-1]["diagnostic_code"], "approval_denied"
            )
            run, moves, records = self.read_run(result)
            self.assertIs(run.state, RunState.COMPLETED)
            self.assertEqual([m.move_type for m in moves], ["agent.run.model_inference.v1"] * 2)
            self.assertEqual(records, ())

    def test_remote_error_closes_host_use_but_keeps_turn_and_effect_unknown(self):
        with self.ready_profile():
            result, seen = self.launch_oauth(
                response=lambda body, _: reply(
                    body,
                    {
                        "isError": True,
                        "content": [{"type": "text", "text": "private remote uncertainty"}],
                    },
                )
            )
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            run, moves, records = self.read_run(result)
            self.assertIs(run.state, RunState.RUNNING)
            self.assertEqual([m.state for m in moves], [MoveState.COMPLETED, MoveState.RUNNING])
            (record,) = records
            self.assertIsNone(record.settlement)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                closed = session.tool_invocations.inspect_credential_custody_closure(
                    record.reservation.payload["invocation_id"]
                )
                self.assertEqual(closed["receipt_record"]["closure_method"], "provider_call_ended")
                self.assertNotIn("private remote uncertainty", repr(session.events.list_events()))
            self.check_use()
            self.assert_unreplayed(result, seen)

    def test_reflection_never_reaches_worker_model_or_conversation(self):
        with self.ready_profile():
            result, seen = self.launch_oauth(
                response=lambda body, _: reply(body, {"content": [{"type": "text", "text": TOKEN}]})
            )
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            _, _, (record,) = self.read_run(result)
            self.assertIsNone(record.settlement)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                invocation = record.reservation.payload["invocation_id"]
                rejected = session.tool_invocations.inspect_oauth_recipient_rejection(invocation)
                self.assertEqual(rejected["invocation_id"], invocation)
                self.assertIsNone(
                    session.tool_invocations.inspect_credential_custody_closure(
                        invocation, required=False
                    )
                )
                self.assertNotIn(TOKEN, repr(session.events.list_events()))
            self.assertNotIn(TOKEN, repr(result))
            self.assertNotIn(TOKEN, repr(self.model_fixture.requests()))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()
            self.assert_unreplayed(result, seen)

    def test_lost_tool_settlement_readback_withholds_output_without_replaying(self):
        with self.ready_profile():
            original, lost = FunctionToolInvocationJournal._read_record, []

            def read(journal, identity, **kwargs):
                current = original(journal, identity, **kwargs)
                if (
                    current is not None
                    and current.settlement is not None
                    and kwargs.get("scope") is None
                    and not lost
                ):
                    lost.append(True)
                    raise ValueError("synthetic lost settlement acknowledgement")
                return current

            with patch.object(FunctionToolInvocationJournal, "_read_record", read):
                result, seen = self.launch_oauth()
            self.assertEqual(lost, [True])
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            _, _, (record,) = self.read_run(result)
            self.assertEqual(record.settlement["settlement"], "succeeded")
            self.assert_unreplayed(result, seen)

    def test_revocation_after_settlement_prevents_next_model_disclosure(self):
        with self.ready_profile():
            invoke, revoked = RemoteFunctionToolExecutor.invoke, []

            def revoke_after(executor, **values):
                value = invoke(executor, **values)
                authority = self.profile.remote_tools[0].authority_scope
                with self.reopen().session() as session:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke(
                        caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                        capability_name="mcp.tool.invoke",
                        risk_class=RiskClass.CRITICAL,
                        authority_scope_schema_id=authority.schema_id,
                        authority_scope_digest=authority.digest,
                        actor_id="fixture.operator",
                    )
                revoked.append(True)
                return value

            with patch.object(RemoteFunctionToolExecutor, "invoke", revoke_after):
                result, seen = self.launch_oauth()
            self.assertEqual(revoked, [True])
            self.assertNotEqual(result.state.value, "completed")
            _, _, (record,) = self.read_run(result)
            self.assertEqual(record.settlement["settlement"], "succeeded")
            self.assertIs(record.move.state, MoveState.COMPLETED)
            self.assert_unreplayed(result, seen)

    def test_nested_decimal_result_reaches_next_model_without_lexeme_loss(self):
        structured = '{"results":[{"score":0.875,"precise":1.234567890123456789,"scaled":1.2500,"zero":-0.0}]}'
        with self.ready_profile():

            def response(body, _headers):
                raw = (
                    '{"jsonrpc":"2.0","id":'
                    + json.dumps(body["id"])
                    + ',"result":{"content":[{"type":"text","text":"Decimal evidence"}],"structuredContent":'
                    + structured
                    + "}}"
                ).encode()
                return 200, "application/json", raw, []

            result, seen = self.launch_oauth(response=response)
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(len(seen), 1)
            requests = self.model_fixture.requests()
            self.assertEqual(len(requests), 2)
            self.assertEqual(
                requests[-1]["tool_exchange"][-1]["text_content"],
                "Decimal evidence\n\nMCP structured content (JSON):\n" + structured,
            )
            self.assertNotIn(TOKEN, repr(requests))
            self.check_use()


class SQLiteOAuthLaunchTests(OAuthLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(SelectionFixture.sqlite_setup)

    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOAuthLaunchTests(OAuthLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(SelectionFixture.postgres_setup)

    reopen = storage.PostgreSQLConversationStorageTests.reopen
