"""Actual selected OAuth worker intake, approval, model/tool callbacks and completion."""

import json
import os
import subprocess
import sys
import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
    _InvokeContext,
)
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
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
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.agents.performance.budgets import statement_executions
from tests.support.agents.performance.timer import StageTimer
from tests.support.extensions.mcp_gateway import reply
from tools.repository.repository_paths import REPOSITORY_ROOT


class OAuthLaunchContract(OAuthWorkerFixture):
    def assert_provider_idle(self, provider):
        dialect = getattr(self, "dialect", None)
        owner = (
            provider.resources._owner
            if dialect == "mysql"
            else provider.connections
            if dialect == "sqlserver"
            else provider.connection_owner
        )
        self.assertIsNotNone(owner)
        self.assertEqual(owner.state().active, 0)

    def revoke_during_vault_read(self, *, external=False):
        with self.ready_profile():
            read, revoked = self.vault.read_secret, []

            def revoke(reference):
                self.assert_provider_idle(self.provider)
                selected = self.profile.agent.generation._publication_metadata.storage_provider
                self.assert_provider_idle(selected)
                value = read(reference)
                authority = self.profile.remote_tools[0].authority_scope
                fields = dict(
                    caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                    capability_name="mcp.tool.invoke",
                    risk_class=RiskClass.CRITICAL.value,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id="fixture.operator",
                )
                if external:
                    script = """import json,sys
from pathlib import Path
from tests.support.substrate.home import sqlite_storage_provider
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
home,fields=json.loads(sys.stdin.read())
with sqlite_storage_provider(Path(home)).session() as writer:
 result=ScopedPermissionGrantService(grants=writer.scoped_permissions,
  events=writer.events,transactions=writer).revoke(**fields)
 assert result.grant_found and not result.already_revoked
"""
                    generation = self.provider.local_changes.prompt_generation
                    subprocess.run(
                        [sys.executable, "-c", script],
                        input=json.dumps([str(self.home), fields]),
                        text=True,
                        check=True,
                        capture_output=True,
                        timeout=10,
                    )
                    self.assertEqual(self.provider.local_changes.prompt_generation, generation)
                else:
                    with self.reopen().session() as writer:
                        result = ScopedPermissionGrantService(
                            grants=writer.scoped_permissions,
                            events=writer.events,
                            transactions=writer,
                        ).revoke(**fields)
                    self.assertTrue(result.grant_found)
                    self.assertFalse(result.already_revoked)
                revoked.append(True)
                return value

            timer = StageTimer()
            timer.watch(
                FunctionToolInvocationJournal._acquire_bearer_inputs,
                kind="count",
                label="composed_bearer",
            )
            with patch.object(self.vault, "read_secret", revoke), timer:
                result, seen = self.launch_oauth()
            self.assertEqual(
                sum(
                    row["calls"]
                    for row in timer.snapshot()["calls"]
                    if row["boundary"] == "composed_bearer"
                ),
                1,
            )
            self.assertEqual(revoked, [True])
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            self.assertEqual(seen, [])
            self.assertEqual(len(self.model_fixture.requests()), 1)
            _, _, (record,) = self.read_run(result)
            self.assertIsNotNone(record.dispatch)
            self.assertIsNone(record.settlement)
            self.assertIs(record.move.state, MoveState.RUNNING)
            before = self.read_run(result)
            with self.assertRaises(RuntimeError):
                execute_function_tool_cli_turn(self.launch_custody)
            self.assertEqual(self.read_run(result), before)

    def test_vault_callback_revocation_blocks_private_bearer_release(self):
        self.revoke_during_vault_read()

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

    def test_stored_cancellation_revokes_delegation_after_uncertain_remote_dispatch(self):
        def cancel_then_error(body, _headers):
            with closing(
                AgentSessionService(
                    app_home=self.home,
                    plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
                    storage_provider=self.reopen(),
                )
            ) as service:
                cancellation = service.cancel_turn(
                    session_id=self.turn.conversation_id,
                    turn_id=self.turn.turn_id,
                    command_origin="local.cli",
                    authority_scope=f"app_home:{self.home}",
                    idempotency_key=str(uuid4()),
                )
            self.assertFalse(cancellation.duplicate)
            return reply(body, {"isError": True, "content": []})

        with self.ready_profile():
            result, seen = self.launch_oauth(response=cancel_then_error)
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            self.assertIsNone(result.output_message_id)
            run, moves, (record,) = self.read_run(result)
            self.assertIs(run.state, RunState.RUNNING)
            self.assertEqual([m.state for m in moves], [MoveState.COMPLETED, MoveState.RUNNING])
            self.assertIsNone(record.settlement)
            inspection = inspect_function_tool_run(
                storage_provider=self.reopen(),
                home=self.home,
                job_id=result.job_id,
            )
            self.assertEqual(inspection["record"]["delegation_state"], "revoked")
            self.assertEqual(len(seen), 1)
            self.assertEqual(len(self.model_fixture.requests()), 1)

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

    def test_foreign_vault_callback_revocation_blocks_private_bearer_release(self):
        self.revoke_during_vault_read(external=True)

    def test_credential_request_has_two_full_authority_acquisitions(self):
        with self.ready_profile():
            timer = StageTimer(
                capture_statement_callsites=True, maximum_statement_callsite_frames=256
            )
            timer.watch(
                _InvokeContext.require_oauth_access_token,
                kind="stage",
                label="oauth_credential_request",
            )
            timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
            timer.watch(
                FunctionToolInvocationJournal._revalidate, kind="count", label="bearer_authority"
            )
            timer.watch(
                FunctionToolInvocationJournal._acquire_bearer_inputs,
                kind="count",
                label="composed_bearer",
            )
            with timer:
                result, seen = self.launch_oauth()
            snapshot = timer.snapshot()
            calls = sum(
                row["calls"]
                for row in snapshot["calls"]
                if row["stage"] == "oauth_credential_request"
                and row["boundary"] == "bearer_authority"
            )
            self.credential_statement_count = statement_executions(
                snapshot, stage="oauth_credential_request"
            )
            self.assertEqual(
                calls, 2, f"credential SQL executions: {self.credential_statement_count}"
            )
            self.assertEqual(
                sum(
                    row["calls"]
                    for row in snapshot["calls"]
                    if row["boundary"] == "composed_bearer"
                ),
                1,
            )
            self.assertGreater(self.credential_statement_count, 0)
            self.assertLessEqual(self.credential_statement_count, 53)
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(len(seen), 1)

    def test_supplied_vault_callback_keeps_all_independent_authority_checks(self):
        with self.ready_profile():
            original, before = OAuthCredentialVault.read_candidate, []

            def supplied(vault, **fields):
                before.append(fields.get("require_before_read"))
                self.assertIsNone(before[-1])
                return original(vault, **fields)

            timer = StageTimer()
            timer.watch(
                _InvokeContext.require_oauth_access_token,
                kind="stage",
                label="oauth_credential_request",
            )
            timer.watch(
                FunctionToolInvocationJournal._revalidate, kind="count", label="bearer_authority"
            )
            timer.watch(
                FunctionToolInvocationJournal._acquire_bearer_inputs,
                kind="count",
                label="composed_bearer",
            )
            with patch.object(OAuthCredentialVault, "read_candidate", supplied), timer:
                result, seen = self.launch_oauth()
            calls = timer.snapshot()["calls"]
            self.assertEqual(
                sum(row["calls"] for row in calls if row["boundary"] == "composed_bearer"), 0
            )
            self.assertEqual(
                sum(
                    row["calls"]
                    for row in calls
                    if row["stage"] == "oauth_credential_request"
                    and row["boundary"] == "bearer_authority"
                ),
                5,
            )
            self.assertEqual(before, [None])
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(len(seen), 1)

    def test_supplied_presenter_guard_cannot_revoke_after_read_and_release_bearer(self):
        with self.ready_profile():
            original, revoked = FunctionToolOperationApprovals._guard_admission, []

            def supplied(owner, approval, operation):
                result = original(owner, approval, operation)
                frame = sys._getframe(1)
                while (
                    frame is not None
                    and frame.f_code is not _InvokeContext.require_oauth_access_token.__code__
                ):
                    frame = frame.f_back
                if frame is not None and not revoked:
                    authority = self.profile.remote_tools[0].authority_scope
                    with self.reopen().session() as writer:
                        changed = ScopedPermissionGrantService(
                            grants=writer.scoped_permissions,
                            events=writer.events,
                            transactions=writer,
                        ).revoke(
                            caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                            capability_name="mcp.tool.invoke",
                            risk_class=RiskClass.CRITICAL,
                            authority_scope_schema_id=authority.schema_id,
                            authority_scope_digest=authority.digest,
                            actor_id="fixture.operator",
                        )
                    self.assertTrue(changed.grant_found)
                    revoked.append(True)
                return result

            timer = StageTimer()
            timer.watch(
                FunctionToolInvocationJournal._acquire_bearer_inputs,
                kind="count",
                label="composed_bearer",
            )
            with (
                patch.object(FunctionToolOperationApprovals, "_guard_admission", supplied),
                patch.object(self.vault, "read_secret") as secret,
                timer,
            ):
                result, seen = self.launch_oauth()
            self.assertEqual(
                sum(
                    row["calls"]
                    for row in timer.snapshot()["calls"]
                    if row["boundary"] == "composed_bearer"
                ),
                0,
            )
            self.assertEqual(revoked, [True])
            secret.assert_not_called()
            self.assertEqual(seen, [])
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            _, _, (record,) = self.read_run(result)
            self.assertIsNotNone(record.dispatch)
            self.assertIsNone(record.settlement)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOAuthLaunchTests(OAuthLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(SelectionFixture.postgres_setup)

    reopen = storage.PostgreSQLConversationStorageTests.reopen


class NativeBearerLaunchContract(OAuthWorkerFixture):
    """Actual worker credential acquisition, disclosure and cancellation on native storage."""

    assert_provider_idle = OAuthLaunchContract.assert_provider_idle
    revoke_during_vault_read = OAuthLaunchContract.revoke_during_vault_read
    test_vault_callback_revocation_blocks_private_bearer_release = (
        OAuthLaunchContract.test_vault_callback_revocation_blocks_private_bearer_release
    )
    test_public_oauth_turn_completes_worker_and_selected_durable_run = (
        OAuthLaunchContract.test_public_oauth_turn_completes_worker_and_selected_durable_run
    )

    def test_stored_cancellation_revokes_delegation_after_uncertain_remote_dispatch(self):
        OAuthLaunchContract.test_stored_cancellation_revokes_delegation_after_uncertain_remote_dispatch(
            self
        )

    def setUp(self):
        self.setup_launch(SelectionFixture.native_setup)


class MySQLOAuthLaunchTests(NativeBearerLaunchContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture
    dialect = "mysql"


class OracleOAuthLaunchTests(NativeBearerLaunchContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture
    dialect = "oracle"


class SQLServerOAuthLaunchTests(NativeBearerLaunchContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture
    dialect = "sqlserver"
