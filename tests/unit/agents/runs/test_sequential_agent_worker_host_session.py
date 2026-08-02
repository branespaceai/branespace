from __future__ import annotations

import copy
import pickle
import threading
import unittest

from branespace.app.services.agent_runs.sequential.host_session import (
    SequentialAgentWorkerHostSessionUnavailable,
)
from branespace.app.services.agent_runs.sequential.host_session_contracts import (
    SequentialAgentHostCallbacksFreezeProof,
    _create_host_callbacks_freeze_proof,
)
from branespace.app.services.agent_runs.sequential.lifecycle_types import SequentialMoveRole
from tests.unit.agents.runs import _sequential_agent_worker_host_fixtures as fixtures


class SequentialAgentWorkerHostSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collaborators = fixtures._ConcreteCollaboratorHarness(self)

    def test_rejects_impostors_and_one_at_a_time_same_type_substitution(self) -> None:
        substitutions = (
            "predicate_type",
            "lifecycle_type",
            "model_type",
            "computer_type",
            "memory_type",
            "worker_type",
            "predicate_run",
            "lifecycle_run",
            "lifecycle_session",
            "model_lifecycle",
            "model_invocation",
            "model_run",
            "binding_digest",
            "authority_digest",
            "host_generation",
            "worker_generation",
            "worker_session_generation",
            "memory_mode",
            "memory_lifecycle",
            "memory_original_input",
        )
        for substitution in substitutions:
            memory_mode = "bound" if substitution.startswith("memory_") else "disabled"
            with self.subTest(substitution=substitution), self.assertRaises(TypeError):
                self.collaborators.host(
                    memory_mode=memory_mode,
                    substitution=substitution,
                )

    def test_semantic_and_durable_ordinals_are_independent(self) -> None:
        host, predicate, _, model, _ = self.collaborators.host(memory_mode="disabled")

        self.assertEqual(
            host.seal_base_blocks(
                operation_ordinal=1,
                payload=fixtures._seal_payload(("goal",), start=0),
            ),
            {},
        )
        fixtures._deliver(host, operation="seal_base", ordinal=1)
        host.seal_transient_blocks(
            operation_ordinal=2,
            payload=fixtures._seal_payload(("first transient",), start=0),
        )
        fixtures._deliver(host, operation="seal_transient", ordinal=2)
        first = host.invoke_bound_model_inference(
            operation_ordinal=3,
            payload=fixtures._model_payload(("base", 0), ("transient", 0)),
        )
        self.assertEqual(first["output"][0]["text"], "model output 1")
        fixtures._deliver(host, operation="model_inference", ordinal=3)

        host.seal_transient_blocks(
            operation_ordinal=4,
            payload=fixtures._seal_payload(("second transient",), start=1),
        )
        fixtures._deliver(host, operation="seal_transient", ordinal=4)
        second = host.invoke_bound_model_inference(
            operation_ordinal=5,
            payload=fixtures._model_payload(("transient", 1)),
        )
        self.assertEqual(second["output"][0]["text"], "model output 2")
        fixtures._deliver(host, operation="model_inference", ordinal=5)

        self.assertEqual(
            predicate.frame_checks,
            [
                (SequentialMoveRole.MODEL_INFERENCE, 1),
                (SequentialMoveRole.MODEL_INFERENCE, 2),
            ],
        )
        self.assertEqual(
            tuple(layout.text_inputs for layout in model.layouts),
            (("goal", "first transient"), ("second transient",)),
        )
        state = host.state_snapshot()
        self.assertEqual(state.semantic_operation_count, 5)
        self.assertEqual(state.durable_callback_attempt_count, 2)
        self.assertEqual(state.delivered_frame_count, 5)

    def test_bound_memory_handles_resolve_with_completed_recall_move(self) -> None:
        host, predicate, _, model, memory = self.collaborators.host(memory_mode="bound")
        assert memory is not None
        host.seal_base_blocks(
            operation_ordinal=1,
            payload=fixtures._seal_payload(("goal",), start=0),
        )
        fixtures._deliver(host, operation="seal_base", ordinal=1)
        recalled = host.recall_bound_memory(operation_ordinal=2, payload={})
        self.assertEqual(
            recalled,
            {
                "schema_id": "agent.run.sequential.memory_recall_size_shadow.v1",
                "schema_version": 1,
                "state": "contributed",
                "items": (
                    {
                        "item_ordinal": 0,
                        "text": "recalled text",
                        "handle_ordinal": 0,
                    },
                ),
            },
        )
        fixtures._deliver(host, operation="memory_recall", ordinal=2)
        host.seal_transient_blocks(
            operation_ordinal=3,
            payload=fixtures._seal_payload(("transient text",), start=0),
        )
        fixtures._deliver(host, operation="seal_transient", ordinal=3)
        host.invoke_bound_model_inference(
            operation_ordinal=4,
            payload=fixtures._model_payload(
                ("memory", 0),
                ("base", 0),
                ("transient", 0),
            ),
        )
        fixtures._deliver(host, operation="model_inference", ordinal=4)

        layout = model.layouts[0]
        self.assertEqual(layout.text_inputs, ("recalled text", "goal", "transient text"))
        self.assertIs(layout.memory_recall_move, memory.completed_move)
        self.assertEqual(
            predicate.frame_checks,
            [
                (SequentialMoveRole.MEMORY_RECALL, 1),
                (SequentialMoveRole.MODEL_INFERENCE, 2),
            ],
        )

    def test_known_model_failure_emits_fixed_error_then_poisoning_is_terminal(self) -> None:
        host, predicate, _, model, _ = self.collaborators.host(memory_mode="disabled")
        host.seal_base_blocks(
            operation_ordinal=1,
            payload=fixtures._seal_payload(("goal",), start=0),
        )
        fixtures._deliver(host, operation="seal_base", ordinal=1)
        model.failure_reason = "provider_failed"

        result = host.invoke_bound_model_inference(
            operation_ordinal=2,
            payload=fixtures._model_payload(("base", 0)),
        )
        self.assertEqual(
            dict(result),
            {
                "schema_id": "agent.run.sequential.callback_error.v1",
                "schema_version": 1,
                "role": "model_inference",
                "reason": "provider_failed",
            },
        )
        fixtures._deliver(host, operation="model_inference", ordinal=2)
        self.assertEqual(predicate.frame_checks, [(SequentialMoveRole.MODEL_INFERENCE, 1)])
        self.assertEqual(host.last_fatal_callback, ("model_inference", "provider_failed"))
        with self.assertRaises(SequentialAgentWorkerHostSessionUnavailable):
            host.seal_transient_blocks(
                operation_ordinal=3,
                payload=fixtures._seal_payload(("forbidden",), start=0),
            )
        state = host.state_snapshot()
        self.assertTrue(state.poisoned)
        self.assertTrue(state.frozen)

    def test_disabled_memory_is_protocol_invalid_without_a_durable_callback(self) -> None:
        host, predicate, _, _, _ = self.collaborators.host(memory_mode="disabled")

        result = host.recall_bound_memory(operation_ordinal=1, payload={})
        self.assertEqual(result["role"], "memory_recall")
        self.assertEqual(result["reason"], "protocol_invalid")
        fixtures._deliver(host, operation="memory_recall", ordinal=1)

        state = host.state_snapshot()
        self.assertEqual(state.durable_callback_attempt_count, 0)
        self.assertEqual(predicate.frame_checks, [])
        self.assertTrue(state.frozen)

    def test_cancellation_first_suppresses_pending_frame(self) -> None:
        host, _, lifecycle, _, _ = self.collaborators.host(memory_mode="disabled")
        host.seal_base_blocks(
            operation_ordinal=1,
            payload=fixtures._seal_payload(("goal",), start=0),
        )

        with host.cancellation_delivery_window():
            host.revoke_callbacks_for_cancellation()
            proof = host.cancellation_freeze_proof()
            self.assertIsNotNone(proof)
        with host.callback_delivery_window(
            operation="seal_base",
            operation_ordinal=1,
        ) as current:
            self.assertFalse(current)

        self.assertEqual(lifecycle.revoke_count, 1)
        state = host.state_snapshot()
        self.assertTrue(state.cancellation_revoked)
        self.assertEqual(state.delivered_frame_count, 0)
        self.assertFalse(host.prior_effect_or_commit_uncertainty_recorded())

    def test_delivery_first_holds_same_lock_through_fake_enqueue(self) -> None:
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        host.seal_base_blocks(
            operation_ordinal=1,
            payload=fixtures._seal_payload(("goal",), start=0),
        )
        enqueue_entered = threading.Event()
        release_enqueue = threading.Event()
        cancellation_entered = threading.Event()

        def send_frame() -> None:
            with host.callback_delivery_window(
                operation="seal_base",
                operation_ordinal=1,
            ) as current:
                self.assertTrue(current)
                enqueue_entered.set()
                release_enqueue.wait(timeout=2)

        def cancel() -> None:
            enqueue_entered.wait(timeout=2)
            with host.cancellation_delivery_window():
                cancellation_entered.set()
                host.revoke_callbacks_for_cancellation()

        sender = threading.Thread(target=send_frame)
        canceller = threading.Thread(target=cancel)
        sender.start()
        canceller.start()
        self.assertTrue(enqueue_entered.wait(timeout=2))
        self.assertFalse(cancellation_entered.wait(timeout=0.05))
        release_enqueue.set()
        sender.join(timeout=2)
        canceller.join(timeout=2)

        self.assertFalse(sender.is_alive())
        self.assertFalse(canceller.is_alive())
        self.assertTrue(cancellation_entered.is_set())
        self.assertEqual(host.state_snapshot().delivered_frame_count, 1)

        failed_host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        failed_host.seal_base_blocks(
            operation_ordinal=1,
            payload=fixtures._seal_payload(("goal",), start=0),
        )
        with (
            self.assertRaises(RuntimeError),
            failed_host.callback_delivery_window(
                operation="seal_base",
                operation_ordinal=1,
            ) as current,
        ):
            self.assertTrue(current)
            raise RuntimeError("fixture enqueue or materialization failed")
        failed_state = failed_host.state_snapshot()
        self.assertEqual(failed_state.delivered_frame_count, 0)
        self.assertFalse(failed_state.frame_pending)
        self.assertTrue(failed_state.poisoned)
        self.assertTrue(failed_state.outcome_unknown)
        self.assertTrue(failed_host.prior_effect_or_commit_uncertainty_recorded())
        self.assertFalse(failed_host.relevant_effect_outcomes_are_known())

    def test_freeze_proof_is_guarded_content_free_and_nonserializable(self) -> None:
        host, predicate, lifecycle, model, _ = self.collaborators.host(
            memory_mode="disabled",
            original_input=("private goal sentinel",),
        )
        host.seal_base_blocks(
            operation_ordinal=1,
            payload=fixtures._seal_payload(("private goal sentinel",), start=0),
        )
        fixtures._deliver(host, operation="seal_base", ordinal=1)

        proof = host.freeze_callbacks()
        self.assertEqual(proof.run_id, fixtures._RUN_ID)
        self.assertEqual(proof.session_id, fixtures._SESSION_ID)
        self.assertEqual(proof.worker_generation_id, fixtures._WORKER_GENERATION_ID)
        self.assertTrue(proof.callbacks_frozen)
        self.assertTrue(proof.no_active_callback)
        self.assertNotIn("private goal sentinel", repr(proof))
        self.assertTrue(predicate.frozen)
        self.assertTrue(model.frozen)
        self.assertEqual(lifecycle.freeze_count, 1)
        self.assertIs(host.freeze(), lifecycle.snapshot)
        for operation in (
            lambda: copy.copy(proof),
            lambda: copy.deepcopy(proof),
            lambda: pickle.dumps(proof),
        ):
            with self.assertRaises(TypeError):
                operation()

    def test_freeze_proof_cannot_be_minted_from_raw_affinity(self) -> None:
        with self.assertRaises(TypeError):
            SequentialAgentHostCallbacksFreezeProof(
                run_id=fixtures._RUN_ID,
                session_id=fixtures._SESSION_ID,
                worker_generation_id=fixtures._WORKER_GENERATION_ID,
                binding_digest=fixtures._BINDING_DIGEST,
                authority_scope_digest=fixtures._AUTHORITY_DIGEST,
                callbacks_frozen=True,
                no_active_callback=True,
                _seal=object(),
            )
        with self.assertRaises(TypeError):
            _create_host_callbacks_freeze_proof(host_session=object())
        host, _, _, _, _ = self.collaborators.host(memory_mode="disabled")
        with self.assertRaises(TypeError):
            _create_host_callbacks_freeze_proof(host_session=host)


if __name__ == "__main__":
    unittest.main()
