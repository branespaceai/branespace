"""Authenticated model/tool/model custody through the staged MCP gateway.

The saved Profile, exact grants, vault, dispatch journal and gateway are real.
The deterministic model, outer Run and operation consent use the established
fixture seams; this is not an installed-browser or OAuth rehearsal.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.services.agents.tools.execution.local import (
    ToolInvocationOutcomeUnknown,
)
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolSettlementUnavailable,
    _InvokeContext,
)
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as preparation,
)
from tests.integration.agents.function_tools.execution import test_remote as fixture
from tests.support.agents.performance.timer import StageTimer
from tests.support.extensions.mcp_gateway import fault_server, reply


class StaticRemoteToolExecutionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RemoteFunctionToolExecutionTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp(remote_only=True, static_bearer=True)
        self.h = self.f.harness
        self.vault = self.f.base.vault
        self.assertEqual(self.vault.read_refs, [preparation.STATIC_REFERENCE])

    def recipient(self):
        observation = self.f.base.catalog._observations[self.f.base.observation.operation_id]
        expected = observation.requirement.recipient.record
        return SQLiteRecipientAcceptanceStore(
            self.h.connection, transactions=self.h.transactions
        ).get(expected.payload["acceptance_id"])

    def test_failed_reflection_invalidation_preserves_the_unknown_dispatch_and_closes_custody(self):
        command = self.f.proposal(index=0)
        with (
            patch.object(
                SQLiteRecipientAcceptanceStore,
                "invalidate",
                side_effect=ValueError("synthetic failure"),
            ),
            fault_server(
                self.f.base.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": preparation.STATIC_TOKEN}]}
                ),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.f.assert_unknown_prefix(command)
        self.assertEqual(self.recipient().payload["state"], "accepted")
        self.assertTrue(self.f.base.catalog._closed.is_set())
        self.assertEqual(len(self.h.requests()), 1)

    def test_revocation_after_the_marker_prevents_credential_release_and_request_bytes(self):
        command = self.f.proposal(index=0)
        mark = self.f.executor._mark

        def revoke(context):
            cutoff = mark(context)
            self.f.revoke(authority=self.f.leaves[0])
            return cutoff

        with (
            patch.object(self.f.executor, "_mark", revoke),
            fault_server(self.f.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(seen, [])
        self.assertEqual(self.vault.read_refs, [preparation.STATIC_REFERENCE])
        self.f.assert_unknown_prefix(command)

    def test_lost_marker_acknowledgement_never_reads_the_static_credential(self):
        self.f.test_lost_marker_ack_keeps_dispatched_prefix_even_when_no_request_was_sent()
        self.assertEqual(self.vault.read_refs, [preparation.STATIC_REFERENCE])

    def test_recipient_invalidation_after_result_staging_blocks_the_settlement_transaction(self):
        command = self.f.proposal(index=0)
        prepare = self.h.custody.prepare_known_result

        def invalidate(*args, **kwargs):
            staged = prepare(*args, **kwargs)
            store = SQLiteRecipientAcceptanceStore(
                self.h.connection, transactions=self.h.transactions
            )
            expected = self.recipient()
            with self.h.transactions.transaction() as scope:
                store.invalidate(scope=scope, expected=expected)
            return staged

        with (
            patch.object(self.h.custody, "prepare_known_result", invalidate),
            fault_server(self.f.base.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(RemoteToolSettlementUnavailable),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertIsNone(self.f.invocation().settlement)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.f.assert_unknown_prefix(command)


class StaticHostedToolConversationTests(unittest.TestCase):
    def test_actual_web_conversation_worker_reaches_static_mcp_and_publishes_a_known_receipt(self):
        from tests.integration.agents.function_tool_preparation.submissions import (
            test_submission as web,
        )

        case = web.FunctionToolHostedWebEndpointTests()
        self.addCleanup(case.doCleanups)
        setup = preparation.RemoteFunctionToolPreparationTests.setUp

        def static_setup(instance, **kwargs):
            return setup(instance, **(kwargs | {"static_bearer": True}))

        with patch.object(preparation.RemoteFunctionToolPreparationTests, "setUp", static_setup):
            case.setUp()
        timer = StageTimer()
        timer.watch(_InvokeContext.require_secret, kind="stage", label="static_credential_request")
        timer.watch(
            FunctionToolInvocationJournal._acquire_bearer_inputs,
            kind="count",
            label="composed_bearer",
        )
        with timer:
            case.test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow()
        self.assertEqual(
            sum(
                row["calls"]
                for row in timer.snapshot()["calls"]
                if row["stage"] == "static_credential_request"
                and row["boundary"] == "composed_bearer"
            ),
            1,
        )
        self.assertEqual(case.f.f.f.vault.read_refs, [preparation.STATIC_REFERENCE] * 2)
        self.assertNotIn(preparation.STATIC_TOKEN, repr(case.h.requests()))
