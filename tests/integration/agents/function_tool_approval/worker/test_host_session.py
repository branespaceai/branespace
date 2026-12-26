"""Real function-tool host input custody, IPC delivery and local revocation.

Initial outer consent and model/browser responses are fixtures. Revocation here
tests the local membrane, not a completed durable cancellation ceremony.
"""

from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.agent_worker import session as worker_runtime
from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentWorkerHostSessionUnavailable,
    _create_host_callbacks_freeze_proof,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_approval.worker import (
    test_live_currentness as live_fixture,
)
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tools.execution import test_model_moves as model_fixture
from tests.support.extensions.mcp_gateway import reply


class HostedWorkerFixture:
    maximum_calls = 32

    def setUp(self):
        self.h = FunctionToolWorkerHostSessionTests()
        self.h.addCleanup = self.enterContext(ExitStack()).callback
        self.h.setUp(maximum_calls=self.maximum_calls)
        self.f, self.host = self.h.f, self.h.host

    def run_worker(self):
        self.host.mark_worker_execution_started()
        try:
            return self.f.worker.execute(semantic_input=self.f.semantic, host_callbacks=self.host)
        finally:
            self.host.mark_worker_execution_returned()


class FunctionToolWorkerHostSessionTests(unittest.TestCase):
    def setUp(self, *, maximum_calls=32):
        live = live_fixture.FunctionToolLiveCurrentnessTests()
        live.addCleanup = self.enterContext(ExitStack()).callback
        live.setUp(maximum_calls=maximum_calls)
        self.f, self.live = live.f, live.live
        self.host = FunctionToolWorkerHostSession(
            currentness=self.live,
            callbacks=self.f.callbacks,
            original_input=(model_fixture.PRIVATE_INPUT,),
        )
        self.f.envelope = self.host
        self.frames, self.deliveries = [], []
        self.addCleanup(self.cleanup_host)
        model = self.host.invoke_bound_tool_model_inference
        materialize = self.host._materialize_model_frame
        tool = self.host.invoke_bound_tool
        window = self.host.callback_delivery_window

        def select_response(**values):
            self.f.h.set_response(self.f.responses.pop(0))
            return model(**values)

        def record_model(*values):
            frame = materialize(*values)
            self.frames.append(frame)
            return frame

        def record_tool(**values):
            frame = tool(**values)
            self.frames.append(frame)
            return frame

        @contextmanager
        def record_delivery(**values):
            with window(**values) as current:
                yield current
                if current:
                    self.deliveries.append(values["operation"])

        for name, replacement in (
            ("invoke_bound_tool_model_inference", select_response),
            ("_materialize_model_frame", record_model),
            ("invoke_bound_tool", record_tool),
            ("callback_delivery_window", record_delivery),
        ):
            self.enterContext(patch.object(self.host, name, side_effect=replacement))

    def cleanup_host(self):
        with suppress(SequentialAgentWorkerHostSessionUnavailable):
            self.host.freeze_callbacks()

    def execute(self, **values):
        self.host.mark_worker_execution_started()
        try:
            return self.f.execute(**values)
        finally:
            self.host.mark_worker_execution_returned()

    def test_live_host_delivers_round_trip_and_retires_private_custody_on_freeze(self):
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            FunctionToolWorkerHostSession(
                currentness=self.live,
                callbacks=self.f.callbacks,
                original_input=(model_fixture.PRIVATE_INPUT,),
            )
        with self.assertRaises(TypeError):
            _create_host_callbacks_freeze_proof(host_session=self.host)
        result, receipt, seen = self.execute()
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            self.deliveries,
            ["seal_base", "tool_model_inference", "tool_use", "tool_model_inference"],
        )
        self.assertEqual(self.host._delivered_frames, 4)
        self.assertNotIn("private worker result", repr(self.frames))
        self.assertEqual(
            self.f.h.requests()[-1]["tool_exchange"][-1]["text_content"], "private worker result"
        )
        self.assertTrue(self.host.relevant_effect_outcomes_are_known())
        self.f.worker.close()
        proof = self.host.freeze_callbacks()
        self.assertIs(proof, self.host.freeze_callbacks())
        self.assertEqual(
            (proof.run_id, proof.worker_generation_id), (self.f.h.run.id, self.f.h.worker)
        )
        self.assertIsNone(self.host._original_input)
        self.assertFalse(self.f.h.custody._results or self.f.h.custody._transcript)
        self.assertNotIn(model_fixture.PRIVATE_INPUT, repr(self.host))
        for value in (self.host, proof):
            for operation in (copy.copy, pickle.dumps):
                with self.assertRaises(TypeError):
                    operation(value)
        self.host.finish_execution_ownership()

    def test_known_denial_continues_through_live_host(self):
        self.f.responses = [self.f.proposal(), self.f.proposal(), worker_fixture.FINAL]
        result, receipt, seen = self.execute(decision="deny")
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(receipt.state, "denied")
        self.assertEqual(seen, [])
        self.assertEqual(self.frames[1]["observation"]["diagnostic_code"], "approval_denied")
        self.assertEqual(self.frames[2]["response_kind"], "rejected")
        moves = self.f.h.store.list_moves_for_run(self.f.h.run.id)
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        self.f.worker.close()

    def test_local_revocation_before_proposal_enqueue_blocks_delivery(self):
        original = self.host.callback_delivery_window

        @contextmanager
        def window(**values):
            if values["operation"] == "tool_model_inference":
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(self.host.revoke_callbacks_for_cancellation).result(timeout=5)
            with original(**values) as current:
                yield current

        with (
            patch.object(self.host, "callback_delivery_window", side_effect=window),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(self.deliveries, ["seal_base"])
        self.assertEqual(len(self.f.h.store.list_moves_for_run(self.f.h.run.id)), 1)
        self.assertEqual(len(self.f.h.requests()), 1)
        self.assertIsNotNone(self.host.cancellation_freeze_proof())
        self.assertFalse(self.f.h.custody._pending or self.f.h.custody._results)

    def test_enqueue_first_excludes_local_revocation_until_frame_is_sent(self):
        original = self.host.callback_delivery_window
        attempted, revoked = Event(), Event()
        with ThreadPoolExecutor(max_workers=1) as pool:

            def revoke():
                attempted.set()
                self.host.revoke_callbacks_for_cancellation()
                revoked.set()

            @contextmanager
            def window(**values):
                with original(**values) as current:
                    if values["operation"] == "tool_model_inference":
                        future = pool.submit(revoke)
                        self.assertTrue(attempted.wait(timeout=2))
                        self.assertFalse(revoked.is_set())
                        yield current
                    else:
                        yield current
                        return
                future.result(timeout=5)

            with (
                patch.object(self.host, "callback_delivery_window", side_effect=window),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                self.execute()
        self.assertTrue(revoked.is_set())
        self.assertEqual(self.deliveries, ["seal_base", "tool_model_inference"])
        self.assertEqual(len(self.f.h.store.list_moves_for_run(self.f.h.run.id)), 1)
        self.assertIsNotNone(self.f.worker.termination_evidence)

    def test_uncertain_remote_effect_never_becomes_a_worker_observation(self):
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute(
                behavior=lambda body, _: reply(
                    body, {"isError": True, "content": [{"type": "text", "text": "partial"}]}
                )
            )
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertTrue(self.host.prior_effect_or_commit_uncertainty_recorded())
        self.assertEqual(self.deliveries, ["seal_base", "tool_model_inference"])
        h = self.f.h
        moves = h.store.list_moves_for_run(h.run.id)
        self.assertEqual(len(moves), 2)
        self.assertIs(moves[-1].state, MoveState.RUNNING)
        self.assertIs(h.store.get_job(h.job.id).state, JobState.RUNNING)
        self.assertIs(h.store.get_run(h.run.id).state, RunState.RUNNING)
        record = h.storage.tool_invocations.get(moves[-1].payload["invocation_id"])
        self.assertIsNotNone(record.dispatch)
        self.assertIsNone(record.settlement)
        self.assertTrue(self.host.freeze_callbacks().no_active_callback)

    def test_grant_revoked_after_callback_is_checked_at_actual_enqueue(self):
        h = self.f.h
        original = self.host.callback_delivery_window
        service = ScopedPermissionGrantService(
            grants=h.grants, events=h.events, transactions=h.transactions
        )
        authority = h.admission.context_egress_scope

        @contextmanager
        def window(**values):
            if values["operation"] == "tool_model_inference":
                with h.transactions.transaction() as scope:
                    service.revoke_in_current_transaction(
                        scope=scope,
                        caller_plugin_id=h.identity.agent_provider_plugin_id,
                        capability_name="model.infer",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id=authority.schema_id,
                        authority_scope_digest=authority.digest,
                        actor_id="local.node.operator",
                    )
            with original(**values) as current:
                yield current

        with (
            patch.object(self.host, "callback_delivery_window", side_effect=window),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(self.deliveries, ["seal_base"])
        self.assertEqual(len(self.frames), 0)
        self.assertEqual(len(h.store.list_moves_for_run(h.run.id)), 1)
        self.assertTrue(self.host.relevant_effect_outcomes_are_known())
        self.assertFalse(h.custody._pending or h.custody._results)

    def test_original_input_substitution_after_parent_validation_never_reaches_model(self):
        original = self.host.seal_base_blocks

        def substitute(**values):
            return original(
                **values
                | {
                    "payload": {
                        "blocks": [{"type": "text", "text": "changed"}],
                        "handle_ordinals": [0],
                    }
                }
            )

        with (
            patch.object(self.host, "seal_base_blocks", side_effect=substitute),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(self.deliveries, [])
        self.assertEqual(self.f.h.requests(), [])
        self.assertEqual(self.f.h.store.list_moves_for_run(self.f.h.run.id), ())
        self.assertTrue(self.host.freeze_callbacks().no_active_callback)

    def test_worker_loss_before_tool_frame_delivery_can_freeze_known_settlement(self):
        original = worker_runtime._send_callback_result_in_delivery_window

        def disconnect(**values):
            if values["request"].operation == "tool_use":
                with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
                    self.host.freeze_callbacks()
                self.assertIsNotNone(self.host._pending_frame)
                raise OSError("synthetic transport loss before delivery window")
            return original(**values)

        with (
            patch.object(
                worker_runtime, "_send_callback_result_in_delivery_window", side_effect=disconnect
            ),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertIsNotNone(self.f.worker.termination_evidence)
        self.assertEqual(self.deliveries, ["seal_base", "tool_model_inference"])
        h = self.f.h
        moves = h.store.list_moves_for_run(h.run.id)
        self.assertEqual(len(moves), 2)
        self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        record = h.storage.tool_invocations.get(moves[-1].payload["invocation_id"])
        self.assertIsNotNone(record.dispatch)
        self.assertIsNotNone(record.settlement)
        self.assertTrue(self.host.freeze_callbacks().no_active_callback)
        self.assertTrue(self.host.relevant_effect_outcomes_are_known())
        self.assertFalse(h.custody._pending or h.custody._results)
