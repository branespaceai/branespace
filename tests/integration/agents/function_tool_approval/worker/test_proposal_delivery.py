"""Actual worker proposal publication after last-moment tool drift."""

from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.runtime.agent_worker import session as worker_runtime
from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.function_tools.execution.callbacks import (
    FunctionToolWorkerCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentWorkerHostSessionUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    ToolInvocationPersistenceError,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_approval.worker import test_host_session as host_fixture
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)


class FunctionToolProposalDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.h = host_fixture.FunctionToolWorkerHostSessionTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp(maximum_calls=1)
        self.f, self.host = self.h.f, self.h.host

    def run_worker(self):
        self.host.mark_worker_execution_started()
        try:
            return self.f.worker.execute(semantic_input=self.f.semantic, host_callbacks=self.host)
        finally:
            self.host.mark_worker_execution_returned()

    def test_catalog_lost_before_proposal_delivery_disables_tool_and_allows_final(self):
        self.assert_quarantined_before_delivery(self.f.base.base.catalog.close)

    def test_leaf_grant_revoked_before_proposal_delivery_disables_only_tool_authority(self):
        h, binding, leaf = self.f.h, self.f.h.bindings.bindings[0], self.f.base.leaves[0]
        service = ScopedPermissionGrantService(
            grants=h.grants, events=h.events, transactions=h.transactions
        )

        def revoke():
            with h.transactions.transaction() as scope:
                service.revoke_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=h.identity.agent_provider_plugin_id,
                    capability_name=binding.payload["capability_name"],
                    risk_class=RiskClass.CRITICAL,
                    authority_scope_schema_id=leaf.schema_id,
                    authority_scope_digest=leaf.digest,
                    actor_id="local.node.operator",
                )

        self.assert_quarantined_before_delivery(revoke)

    def assert_quarantined_before_delivery(self, invalidate):
        self.f.responses = [self.f.proposal(), self.f.proposal(), worker_fixture.FINAL]
        window, send = self.host.callback_delivery_window, worker_runtime._send_operation_result
        frames = []

        @contextmanager
        def lose_tool(**values):
            if values["operation"] == "tool_model_inference" and not frames:
                invalidate()
            with window(**values) as current:
                yield current

        def observe_send(control, identity, affinity, result, **values):
            if result.operation == "tool_model_inference":
                frames.append(result.result)
                # Bound a failing reproduction before it parks for approval.
                if result.result["response_kind"] == "tool_proposal":
                    raise RuntimeError("synthetic stop after stale proposal publication")
            return send(control, identity, affinity, result, **values)

        result = failure = None
        with (
            patch.object(self.host, "callback_delivery_window", side_effect=lose_tool),
            patch.object(worker_runtime, "_send_operation_result", side_effect=observe_send),
            patch.object(self.f.presenter, "present", side_effect=AssertionError("no approval")),
        ):
            try:
                result = self.run_worker()
            except AgentRunSequentialWorkerUnavailableError as exc:
                failure = exc
        self.assertTrue(frames)
        self.assertEqual(frames[0]["response_kind"], "rejected")
        self.assertIsNone(failure)
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(
            [frame["response_kind"] for frame in frames], ["rejected"] * 2 + ["assistant"]
        )
        for frame in frames[:2]:
            self.assertEqual(frame["observation"]["diagnostic_code"], "tool_unavailable")
            self.assertEqual(frame["observation"]["recovery"], "tool_disabled_for_run")
        moves = self.f.h.store.list_moves_for_run(self.f.h.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        self.assertTrue(all(move.move_type == "agent.run.model_inference.v1" for move in moves))
        events = self.f.h.storage.tool_rejections.list_for_run(self.f.h.run.id)
        self.assertEqual(
            [event.payload["source_model_move_id"] for event in events],
            [move.id for move in moves[:2]],
        )
        self.assertFalse(self.f.h.custody._pending or self.f.h.custody._results)
        self.assertEqual(
            self.f.h.requests()[-1]["tool_exchange"][-1]["diagnostic_code"], "tool_unavailable"
        )
        self.f.worker.close()

    def test_exhausted_sealed_call_budget_rejects_next_proposal_without_an_approval(self):
        self.f.responses = [self.f.proposal(), self.f.proposal(), worker_fixture.FINAL]
        result, receipt, seen = self.h.execute()
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.h.frames[2]["response_kind"], "rejected")
        self.assertEqual(self.h.frames[2]["observation"]["diagnostic_code"], "budget_exhausted")
        moves = self.f.h.store.list_moves_for_run(self.f.h.run.id)
        self.assertEqual(len(moves), 4)
        self.assertEqual(sum(move.move_type == "agent.run.tool_invocation.v1" for move in moves), 1)
        record = self.f.h.storage.tool_invocations.get(moves[1].payload["invocation_id"])
        self.assertEqual(record.reservation.payload["limits"]["maximum_calls"], 1)
        self.assertIsNotNone(record.settlement)
        events = self.f.h.storage.tool_rejections.list_for_run(self.f.h.run.id)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].payload["source_model_move_id"], moves[2].id)
        self.assertEqual(events[0].payload["diagnostic_code"], "budget_exhausted")
        self.f.worker.close()

    def test_deferred_response_requires_exact_owner_window_and_can_materialize_only_once(self):
        self.f.responses = [worker_fixture.FINAL]
        invoke, window = (
            self.host.invoke_bound_tool_model_inference,
            self.host.callback_delivery_window,
        )
        held = []

        def retain(**values):
            custody = invoke(**values)
            held.append(custody)
            self.assertIsNotNone(self.f.callbacks._model_result)
            with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
                custody.materialize_for_callback_delivery()
            forged = type(custody)(self.host, values["operation_ordinal"], "tool_model_inference")
            with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
                forged.materialize_for_callback_delivery()
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    operation(custody)
            with (
                ThreadPoolExecutor(max_workers=1) as pool,
                self.assertRaises(SequentialAgentWorkerHostSessionUnavailable),
            ):
                pool.submit(custody.materialize_for_callback_delivery).result(timeout=5)
            with self.assertRaises(FunctionToolWorkerCallbackUnavailable):
                self.f.callbacks.invoke_model(**values, resolved_layout=None)
            self.assertNotIn(worker_fixture.FINAL["assistant_text"], repr(custody))
            return custody

        @contextmanager
        def check_consumption(**values):
            with window(**values) as current:
                yield current
                if values["operation"] == "tool_model_inference":
                    with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
                        held[0].materialize_for_callback_delivery()

        with (
            patch.object(self.host, "invoke_bound_tool_model_inference", side_effect=retain),
            patch.object(self.host, "callback_delivery_window", side_effect=check_consumption),
        ):
            result = self.run_worker()
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(self.f.h.moves._calls, 1)
        self.assertEqual(len(self.h.frames), 1)
        self.assertIsNone(self.f.callbacks._model_result)
        self.f.worker.close()
        self.host.freeze_callbacks()
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            held[0].materialize_for_callback_delivery()

    def test_lost_delivery_rejection_acknowledgement_preserves_uncertainty_and_sends_no_frame(self):
        window = self.host.callback_delivery_window

        @contextmanager
        def lose_catalog(**values):
            if values["operation"] == "tool_model_inference":
                self.f.base.base.catalog.close()
            with window(**values) as current:
                yield current

        with (
            patch.object(self.host, "callback_delivery_window", side_effect=lose_catalog),
            patch.object(
                self.f.callbacks._rejections,
                "_readback",
                side_effect=RuntimeError("synthetic acknowledgement loss"),
            ),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.run_worker()
        events = self.f.h.storage.tool_rejections.list_for_run(self.f.h.run.id)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].payload["diagnostic_code"], "tool_unavailable")
        self.assertEqual(self.h.deliveries, ["seal_base"])
        self.assertEqual(self.h.frames, [])
        self.assertEqual(self.f.callbacks.failure_kind, "transaction_outcome_unknown")
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertTrue(self.host.prior_effect_or_commit_uncertainty_recorded())
        self.assertFalse(self.f.h.custody._pending or self.f.h.custody._transcript)
        self.assertIsNone(self.f.callbacks._model_result)
        self.assertTrue(self.host.freeze_callbacks().no_active_callback)

    def test_unconfirmed_tool_history_cannot_be_downgraded_to_a_proposal_refusal(self):
        with (
            patch.object(
                type(self.f.h.storage.tool_invocations),
                "available_call_ordinal",
                side_effect=ToolInvocationPersistenceError("tool_run_move_prefix_unconfirmed"),
            ) as history,
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.run_worker()
        self.assertEqual(self.h.deliveries, ["seal_base"])
        self.assertEqual(self.h.frames, [])
        history.assert_called_once()
        self.assertFalse(self.f.h.storage.tool_rejections.list_for_run(self.f.h.run.id))
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertEqual(self.f.callbacks.failure_kind, "transaction_outcome_unknown")
        self.assertEqual(len(self.f.h.store.list_moves_for_run(self.f.h.run.id)), 1)
        self.assertTrue(self.host.freeze_callbacks().no_active_callback)
