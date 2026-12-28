"""Public/static MCP dispatch, currentness and uncertainty on each selected store."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.execution.custody import ToolCustodyError
from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolExecutionUnavailable,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage import fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class SelectedRemoteContract(fixture.RemoteExecutionFixture):
    def recipient(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.recipient_acceptance.get(static_mcp_recipient_acceptance_id(**self.query))

    def assert_unknown(self):
        (record,) = self.records()
        self.assertIsNotNone(record.dispatch)
        self.assertIsNone(record.settlement)
        self.assertEqual(record.move.state, MoveState.RUNNING)
        with self.assertRaises(ToolCustodyError):
            self.custody.transcript_handle()
        with self.assertRaises(RemoteToolExecutionUnavailable):
            self.invoke()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            failure = reader.operational_failures.get_active(
                "mcp:" + record.reservation.payload["invocation_id"]
            )
            self.assertIsNotNone(failure)
            self.assertEqual(failure.observation.outcome, "outcome_unknown")
        return record

    def revoke_leaf(self):
        capability, risk, scope = self.grant_rows()[1]
        with self.reopen().session() as writer:
            ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            ).revoke(
                caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                capability_name=capability,
                risk_class=risk,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id="fixture.operator",
            )

    def test_real_gateway_commits_marker_before_bytes_and_reopens_settlement(self):
        self.arrange()
        self.prepare_execution()

        def behavior(body, _):
            self.assertEqual(body["method"], "tools/call")
            (record,) = self.records()
            self.assertIsNotNone(record.dispatch)
            self.assertIsNone(record.settlement)
            return reply(body, {"content": [{"type": "text", "text": "private-result-marker"}]})

        with fault_server(self.http, behavior) as seen:
            result = self.invoke()
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        (record,) = self.records()
        self.assertEqual(record.move.state, MoveState.COMPLETED)
        self.assertEqual(record.settlement["effect_certainty"], "confirmed")
        with self.run_storage.write("fixture_model_release") as phase:
            self.gate.require_model_release(
                phase=phase,
                scope=phase.scope,
                source_binding_digests=self.custody.result_source_binding_digests(),
            )
        exchange = self.custody.release_for_model(
            self.custody.transcript_handle(),
            model_scope=self.gate.model_scope,
            source_scopes=self.gate.agent_use_scopes,
            model_call_ordinal=1,
            deadline=self.deadline,
            now=self.issued,
        )
        self.assertEqual(exchange[-1]["text_content"], "private-result-marker")
        self.revoke_leaf()
        with (
            self.run_storage.write("fixture_model_release_revoked") as phase,
            self.assertRaises(FunctionToolAdmissionError),
        ):
            self.gate.require_model_release(
                phase=phase,
                scope=phase.scope,
                source_binding_digests=self.custody.result_source_binding_digests(),
            )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            facts = repr(reader.events.list_events())
            self.assertNotIn("private-request-marker", facts)
            self.assertNotIn("private-result-marker", facts)
            self.assertEqual(
                reader.tool_invocations.get(record.reservation.payload["invocation_id"]), record
            )

    def test_reflected_static_credential_invalidates_recipient_without_fabricating_settlement(self):
        self.arrange(static=True)
        self.prepare_execution()
        with (
            fault_server(
                self.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": fixture.TOKEN}]}),
            ) as seen,
            self.assertRaisesRegex(ToolInvocationOutcomeUnknown, "credential_reflection_blocked"),
        ):
            self.invoke()
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.assert_unknown()
        with self.reopen().session(readonly=True) as reader:
            self.assertNotIn(fixture.TOKEN, repr(reader.events.list_events()))

    def test_lost_invalidation_readback_retains_the_fence_and_unknown_dispatch(self):
        self.arrange(static=True)
        self.prepare_execution()
        read, lost = type(self.run_storage).read, []

        @contextmanager
        def reader(storage, operation):
            with read(storage, operation) as phase:
                if (
                    storage is not self.run_storage
                    or operation != "remote_tool_recipient_rejection_readback"
                ):
                    yield phase
                    return
                get = phase.session.recipient_acceptance.get

                def lose_readback(identity):
                    result = get(identity)
                    if not lost and result is not None and result.payload["state"] == "invalidated":
                        lost.append(True)
                        raise ValueError("synthetic lost invalidation readback")
                    return result

                with patch.object(phase.session.recipient_acceptance, "get", lose_readback):
                    yield phase

        with (
            patch.object(type(self.run_storage), "read", reader),
            fault_server(
                self.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": fixture.TOKEN}]}),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(lost, [True])
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.assertTrue(self.discovery._closed.is_set())
        self.assert_unknown()

    def test_revocation_after_marker_prevents_credential_and_network_release(self):
        self.arrange(static=True)
        self.prepare_execution()
        mark = self.executor._mark

        def revoke(context):
            cutoff = mark(context)
            self.revoke_leaf()
            return cutoff

        with (
            patch.object(self.executor, "_mark", revoke),
            fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(seen, [])
        self.assertEqual(self.vault.read_refs, [fixture.REFERENCE])
        self.assert_unknown()


class SQLiteRemoteExecutionTests(SelectedRemoteContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRemoteExecutionTests(SelectedRemoteContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen
