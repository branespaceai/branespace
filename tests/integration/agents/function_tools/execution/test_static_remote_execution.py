"""Authenticated model/tool/model custody through the staged MCP gateway.

The saved Profile, exact grants, vault, dispatch journal and gateway are real.
The deterministic model, outer Run and operation consent use the established
fixture seams; this is not an installed-browser or OAuth rehearsal.
"""

from __future__ import annotations

import unittest
from dataclasses import asdict
from unittest.mock import patch

from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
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
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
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

    def test_exact_static_profile_dispatches_once_and_admits_result_before_the_next_model_call(
        self,
    ):
        command = self.f.proposal(index=0)
        checked = []
        read = self.vault.read_secret

        def checked_read(reference):
            context = self.f.executor._live
            self.assertTrue(context._acknowledged)
            self.assertIsNotNone(self.f.invocation().dispatch)
            checked.append(context)
            return read(reference)

        def behavior(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer " + preparation.STATIC_TOKEN)
            self.assertEqual(body["method"], "tools/call")
            self.assertEqual(body["params"]["name"], "second")
            return reply(body, {"content": [{"type": "text", "text": "approved private result"}]})

        self.f.base.catalog._vault = None
        with (
            patch(
                "branespace.app.services.governance.connections.execution.credentials.default_secret_vault_registry",
                return_value=self.vault,
            ) as factory,
            patch.object(self.vault, "read_secret", checked_read),
            fault_server(self.f.base.http, behavior) as seen,
        ):
            result = self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertRegex(
            self.f.invocation().settlement["response_admission_digest"], r"^sha256:[0-9a-f]{64}$"
        )
        self.assertEqual(self.vault.read_refs, [preparation.STATIC_REFERENCE] * 2)
        factory.assert_called_once_with()
        self.assertIsNone(checked[0]._bearer._private)
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Finished",
                "stop_reason": "complete",
            }
        )
        self.h.invoke()
        self.assertEqual(len(self.h.requests()), 2)
        self.assertEqual(
            self.h.requests()[-1]["tool_exchange"][-1]["text_content"], "approved private result"
        )
        self.assertNotIn(preparation.STATIC_TOKEN, repr(self.h.requests()))
        durable = repr(self.h.events.list_events())
        self.assertNotIn(preparation.STATIC_TOKEN, durable)
        self.assertNotIn("approved private result", durable)

    def test_raw_reflection_fences_the_exact_recipient_without_settlement_result_or_replay(self):
        command = self.f.proposal(index=0)
        with (
            fault_server(
                self.f.base.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": preparation.STATIC_TOKEN}]}
                ),
            ) as seen,
            self.assertRaisesRegex(ToolInvocationOutcomeUnknown, "credential_reflection_blocked"),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.f.assert_unknown_prefix(command)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.assertEqual(len(self.h.requests()), 1)
        self.assertNotIn(preparation.STATIC_TOKEN, repr(self.h.events.list_events()))

    def test_normalizer_reflection_is_blocked_after_an_independently_safe_raw_response(self):
        command = self.f.proposal(index=0)
        wire = self.f.base.gateway["wire"]
        parse = wire.invocation_result

        def reflected(result, request):
            return parse(result, request) | {"result_text": preparation.STATIC_TOKEN}

        with (
            patch.object(wire, "invocation_result", reflected),
            fault_server(
                self.f.base.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": "safe"}]}),
            ) as seen,
            self.assertRaisesRegex(ToolInvocationOutcomeUnknown, "credential_reflection_blocked"),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.f.assert_unknown_prefix(command)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.assertNotIn(preparation.STATIC_TOKEN, repr(self.h.events.list_events()))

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

    def test_lost_recipient_invalidation_readback_preserves_the_committed_fence_and_unknown_tool(
        self,
    ):
        command = self.f.proposal(index=0)
        get = SQLiteRecipientAcceptanceStore.get
        lost = []

        def lose_readback(store, identity):
            value = get(store, identity)
            phase = store._transactions._storage_phase
            if (
                value
                and value.payload["state"] == "invalidated"
                and phase is not None
                and phase.scope is None
            ):
                lost.append(True)
                raise ValueError("synthetic lost recipient readback")
            return value

        with (
            patch.object(SQLiteRecipientAcceptanceStore, "get", lose_readback),
            fault_server(
                self.f.base.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": preparation.STATIC_TOKEN}]}
                ),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.f.executor.invoke(**command)
        self.assertEqual(lost, [True])
        self.assertEqual(len(seen), 1)
        self.f.assert_unknown_prefix(command)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.assertTrue(self.f.base.catalog._closed.is_set())
        self.assertEqual(len(self.h.requests()), 1)

    def test_lost_settlement_acknowledgement_cannot_release_an_admitted_static_result(self):
        self.f.test_successful_response_with_lost_settlement_ack_is_not_released_or_replayed()
        self.assertEqual(self.vault.read_refs, [preparation.STATIC_REFERENCE] * 2)
        self.assertRegex(
            self.f.invocation().settlement["response_admission_digest"], r"^sha256:[0-9a-f]{64}$"
        )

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

    def test_host_operation_review_binds_static_recipient_and_discloses_credential_custody(self):
        grants = self.f.profile_grants.inspect()
        for requirement in grants.requirements:
            expected_auth = None if requirement.tool_binding_id is None else "static_bearer"
            self.assertEqual(requirement.authentication_class, expected_auth)
            body = asdict(requirement)
            body["grant"]["risk_class"] = requirement.grant.risk_class.value
            self.assertEqual(
                FunctionToolGrantRequirementResponse.model_validate(body).authentication_class,
                expected_auth,
            )
        command = self.f.proposal(index=0, prepare_approval=False)
        approvals = FunctionToolOperationApprovals.for_controlling_terminal(
            admission=self.h.admission, journal=self.f.journal, custody=self.h.custody
        )
        self.addCleanup(approvals.close)
        with patch("socket.getaddrinfo", side_effect=AssertionError("Review attempted DNS")):
            review = approvals.prepare(**command)
        self.assertEqual(review.approval.payload["authentication_class"], "static_bearer")
        self.assertEqual(
            review.approval.payload["recipient_confidentiality_acceptance_digest"],
            self.recipient().digest,
        )
        self.assertIn("receives the connection's bearer credential", review.rendering)
        self.assertIn("do not guarantee credential confidentiality", review.rendering)
        self.assertNotIn(preparation.STATIC_TOKEN, review.rendering)
        self.assertEqual(self.vault.read_refs, [preparation.STATIC_REFERENCE])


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
